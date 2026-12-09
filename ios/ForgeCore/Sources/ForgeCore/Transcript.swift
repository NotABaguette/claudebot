import Foundation

/// Renders a shared chat thread from one bot's point of view.
///
/// Each bot sees its own past turns exactly as they were sent and received (role `assistant`,
/// thinking blocks and tool calls included), and everything anyone else said as `user` text
/// labelled "[Name]: ...". Because every turn stores the context it was given, re-rendering
/// produces the same bytes every time: the prefix stays append-only, so the prompt cache hits
/// and preserved thinking stays valid.
public enum Transcript {
    /// The bot's own history: for each earlier turn, the context it got and the messages it produced.
    public static func history(for botId: String, in entries: [ThreadEntry]) -> [JSONValue] {
        entries.filter { $0.kind == .bot && $0.botId == botId && $0.turn != nil }
            .flatMap { $0.turn!.context + $0.turn!.messages }
    }

    /// Everything that happened since the bot last spoke, as the next context to send.
    public static func newContext(for bot: Bot, chat: ChatInfo, bots: [Bot], entries: [ThreadEntry], extraNote: String? = nil) -> (messages: [JSONValue], goalSeen: String?) {
        let lastOwn = entries.lastIndex { $0.kind == .bot && $0.botId == bot.id && $0.turn != nil }
        let fresh = lastOwn.map { Array(entries[(entries.index(after: $0))...]) } ?? entries
        let names = Dictionary(uniqueKeysWithValues: bots.map { ($0.id, $0.name) })
        let previousGoal = lastOwn.flatMap { entries[$0].turn?.goalSeen }

        var blocks: [JSONValue] = []
        func addText(_ s: String) {
            let t = s.trimmingCharacters(in: .whitespacesAndNewlines)
            if !t.isEmpty { blocks.append(["type": "text", "text": .string(t)]) }
        }

        for e in fresh {
            switch e.kind {
            case .user:
                addText(chat.isGroup ? "[You]: \(e.text)" : e.text)
                blocks.append(contentsOf: e.attachments.map(\.contentBlock))
            case .bot:
                let name = e.botId.flatMap { names[$0] } ?? "Bot"
                let text = e.turn?.displayText ?? e.text
                if text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty { continue }
                if e.botId == bot.id {
                    addText("[\(name) (you, earlier)]: \(text)")
                } else {
                    addText("[\(name)]: \(text)")
                }
            case .handoff:
                if e.botId == bot.id { continue } // the bot already has its own handoff call in its history
                let from = e.botId.flatMap { names[$0] } ?? "Bot"
                let to = e.toBotId == bot.id ? "you" : (e.toBotId.flatMap { names[$0] } ?? "Bot")
                addText("[\(from) → \(to)]: \(e.text)")
            case .goal:
                addText("[Goal locked]: \(e.text)")
            case .note:
                addText("[Note]: \(e.text)")
            }
        }
        if let extraNote { addText(extraNote) }
        if blocks.isEmpty { addText("[Note]: Continue.") }

        var messages: [JSONValue] = [["role": "user", "content": .array(blocks)]]
        var goalSeen = previousGoal
        if let goal = chat.goal?.trimmingCharacters(in: .whitespacesAndNewlines), !goal.isEmpty, goal != previousGoal {
            // operator-level note, placed right after the user message, kept in history from now on
            messages.append(["role": "system", "content": .string(Prompts.goalNote(goal))])
            goalSeen = goal
        }
        return (messages, goalSeen)
    }

    /// Consecutive user messages (e.g. tool results followed by new context) are merged, so roles alternate.
    public static func normalized(_ messages: [JSONValue]) -> [JSONValue] {
        var out: [JSONValue] = []
        for m in messages {
            if let last = out.last, last["role"]?.string == "user", m["role"]?.string == "user" {
                out[out.count - 1] = ["role": "user", "content": .array(contentArray(last) + contentArray(m))]
            } else {
                out.append(m)
            }
        }
        return out
    }

    private static func contentArray(_ m: JSONValue) -> [JSONValue] {
        if let a = m["content"]?.array { return a }
        if let s = m["content"]?.string { return [["type": "text", "text": .string(s)]] }
        return []
    }
}

/// Builds the /v1/messages request body for one bot turn.
public enum RequestBuilder {
    public static func systemPrompt(bot: Bot, chat: ChatInfo, bots: [Bot]) -> String {
        var parts = [Prompts.builderCore, "Your name is \(bot.name). Your role: \(bot.role)."]
        let custom = bot.instructions.trimmingCharacters(in: .whitespacesAndNewlines)
        if !custom.isEmpty { parts.append("Instructions from the user for this bot:\n\(custom)") }
        if chat.isGroup {
            parts.append(Prompts.groupRules)
            let team = bots.filter { chat.botIds.contains($0.id) && $0.id != bot.id }
                .map { "- \($0.name): \($0.role)" }.joined(separator: "\n")
            parts.append("Your teammates:\n\(team)")
            if chat.effectiveLeadId == bot.id { parts.append(Prompts.leadGuide) }
        }
        if bot.machinePolicy != .off { parts.append(Prompts.machineRules) }
        var guides = [Prompts.toolGuide]
        if bot.machinePolicy != .off { guides.append(Prompts.machineToolGuide) }
        if chat.isGroup { guides.append(Prompts.handoffGuide) }
        parts.append(guides.joined(separator: "\n"))
        return parts.joined(separator: "\n\n")
    }

    public static func tools(bot: Bot, chat: ChatInfo, bots: [Bot]) -> [JSONValue] {
        var tools: [JSONValue] = []
        if chat.isGroup {
            let others = bots.filter { chat.botIds.contains($0.id) && $0.id != bot.id }.map { JSONValue.string($0.name) }
            if !others.isEmpty {
                tools.append(clientTool(
                    "handoff",
                    "Hand a well-scoped task to a teammate. They see the task text and the chat so far.",
                    properties: [
                        "to": ["type": "string", "enum": .array(others), "description": "teammate name"],
                        "task": ["type": "string", "description": "self-contained task: what to do, constraints, expected output"],
                        "report_back": ["type": "boolean", "description": "true if you need their result to continue"],
                    ]))
            }
        }
        tools.append(clientTool(
            "save_page",
            "Create or replace a page (plan, spec, checklist, report) in this chat's Library. Pages are matched by title.",
            properties: [
                "title": ["type": "string"],
                "markdown": ["type": "string", "description": "full page content in markdown"],
            ]))
        tools.append(clientTool(
            "remember",
            "Save one durable fact for future work: a user preference or correction (store you), a team decision (store team), or a lesson about your own job (store bot).",
            properties: [
                "store": ["type": "string", "enum": chat.isGroup ? ["you", "team", "bot"] : ["you", "bot"]],
                "note": ["type": "string", "description": "one short fact; never secrets"],
            ]))
        tools.append(clientTool(
            "start_background_task",
            "Hand a long task (more than a few minutes of work: building a feature, a research report, a multi-step fix) to " + (chat.isGroup ? "the team" : "yourself") + " as a background run on the server. It returns at once: the work continues while you keep chatting, and the result arrives in this chat as ☁️ messages.",
            properties: chat.isGroup ? [
                "task": ["type": "string", "description": "self-contained task: goal, constraints, what done looks like"],
                "deliverable": ["type": "boolean", "description": "true if the result is a concrete artifact to check against a rubric"],
                "who": ["type": "string", "enum": ["team", "me"], "description": "team: the whole team under its Lead (default); me: only you"],
            ] : [
                "task": ["type": "string", "description": "self-contained task: goal, constraints, what done looks like"],
                "deliverable": ["type": "boolean", "description": "true if the result is a concrete artifact to check against a rubric"],
            ]))
        tools.append(clientTool(
            "load_skill",
            "Load a skill from the skills index by name and follow it.",
            properties: ["name": ["type": "string"]]))
        tools.append(clientTool(
            "propose_skill",
            "Propose a reusable procedure for the team's skills library after it worked.",
            properties: [
                "name": ["type": "string", "description": "short kebab-case name"],
                "description": ["type": "string"],
                "when_to_use": ["type": "string"],
                "body": ["type": "string", "description": "markdown: numbered steps and checks"],
                "reason": ["type": "string", "description": "evidence it works"],
            ]))
        if bot.machinePolicy != .off {
            tools.append(clientTool(
                "bash",
                "Run a shell command on the team's Linux machine (bash -lc, cwd /workspace). Returns the exit code and output. Risky commands wait for the user's approval.",
                properties: [
                    "command": ["type": "string"],
                    "timeout_s": ["type": "integer", "description": "seconds before the command is killed (1-3600; 120 is a good default)"],
                    "background": ["type": "boolean", "description": "true for servers and watchers: returns at once, output goes to a log file"],
                ]))
            tools.append(clientTool(
                "read_file",
                "Read a text file on the team machine with line numbers.",
                properties: [
                    "path": ["type": "string", "description": "absolute (/workspace/...) or relative to /workspace"],
                    "offset": ["type": "integer", "description": "first line, 1-based"],
                    "limit": ["type": "integer", "description": "max lines (up to 2000)"],
                ]))
            tools.append(clientTool(
                "write_file",
                "Create or replace a file on the team machine.",
                properties: [
                    "path": ["type": "string"],
                    "content": ["type": "string", "description": "the complete file content"],
                ]))
            tools.append(clientTool(
                "edit_file",
                "Replace one exact snippet in a file. `old` must appear exactly once; include enough surrounding lines to make it unique.",
                properties: [
                    "path": ["type": "string"],
                    "old": ["type": "string"],
                    "new": ["type": "string"],
                ]))
        }
        if bot.webSearch {
            tools.append(["type": "web_search_20260318", "name": "web_search", "max_uses": 5])
        }
        return tools
    }

    private static func clientTool(_ name: String, _ description: String, properties: [String: JSONValue]) -> JSONValue {
        [
            "name": .string(name),
            "description": .string(description),
            "strict": true,
            "eager_input_streaming": true,
            "input_schema": [
                "type": "object",
                "additionalProperties": false,
                "properties": .object(properties),
                "required": .array(properties.keys.sorted().map { .string($0) }),
            ],
        ]
    }

    public static func body(bot: Bot, chat: ChatInfo, bots: [Bot], digest: Digest, messages: [JSONValue]) -> JSONValue {
        var system: [JSONValue] = [
            ["type": "text", "text": .string(systemPrompt(bot: bot, chat: chat, bots: bots)), "cache_control": ["type": "ephemeral"]],
        ]
        system.append(["type": "text", "text": .string(Prompts.learnedKnowledge(digest))])
        var body: [String: JSONValue] = [
            "model": .string(bot.mode.model),
            "max_tokens": .number(Double(bot.mode.maxTokens)),
            "system": .array(system),
            "messages": .array(Transcript.normalized(messages)),
            "tools": .array(tools(bot: bot, chat: chat, bots: bots)),
            "output_config": ["effort": .string(bot.mode.effort)],
            "cache_control": ["type": "ephemeral"],
        ]
        if let thinking = bot.mode.thinking { body["thinking"] = thinking }
        return .object(body)
    }
}
