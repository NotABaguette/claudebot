import Foundation

/// Who answers a user message in a chat.
public enum Router {
    public struct Route: Equatable, Sendable {
        public var botIds: [String]
        public var everyone: Bool
    }

    /// `@Name` sends to those bots (in the order mentioned), `@everyone`/`@all` to every bot,
    /// otherwise the Lead answers (or the only bot in a 1:1 chat).
    public static func route(_ text: String, chat: ChatInfo, bots: [Bot]) -> Route {
        let members = bots.filter { chat.botIds.contains($0.id) }
        guard chat.isGroup else { return Route(botIds: Array(chat.botIds.prefix(1)), everyone: false) }
        let lower = text.lowercased()
        if lower.range(of: #"(^|\s)@(everyone|all)\b"#, options: .regularExpression) != nil {
            return Route(botIds: chat.botIds, everyone: true)
        }
        var hits: [(String.Index, String)] = []
        for bot in members.sorted(by: { $0.name.count > $1.name.count }) {
            var search = lower.startIndex..<lower.endIndex
            while let r = lower.range(of: "@" + bot.name.lowercased(), range: search) {
                let after = r.upperBound
                let boundary = after == lower.endIndex || !(lower[after].isLetter || lower[after].isNumber)
                if boundary, !hits.contains(where: { $0.1 == bot.id }) { hits.append((r.lowerBound, bot.id)) }
                search = after..<lower.endIndex
            }
        }
        if !hits.isEmpty { return Route(botIds: hits.sorted { $0.0 < $1.0 }.map(\.1), everyone: false) }
        return Route(botIds: [chat.effectiveLeadId].compactMap { $0 }, everyone: false)
    }
}

/// What the app implements for the bots' client tools.
public protocol ToolHost: AnyObject, Sendable {
    func savePage(chat: ChatInfo, bot: Bot, title: String, markdown: String) async throws -> String
    func remember(chat: ChatInfo, bot: Bot, store: String, note: String) async throws -> String
    func loadSkill(name: String) async throws -> (content: String, versionId: String)
    func proposeSkill(chat: ChatInfo, bot: Bot, name: String, description: String, whenToUse: String, body: String, reason: String) async throws -> String
    /// Run a command on the team machine. Ends with `.finished`.
    func runCommand(chat: ChatInfo, bot: Bot, command: String, timeoutS: Int, background: Bool) -> AsyncThrowingStream<CommandEvent, Error>
    /// read_file / write_file / edit_file: returns the tool_result text.
    func fileTool(chat: ChatInfo, bot: Bot, name: String, input: JSONValue) async throws -> String
    /// start_background_task: queue a background run on the server; returns at once.
    func startBackgroundTask(chat: ChatInfo, bot: Bot, task: String, deliverable: Bool, onlyMe: Bool) async throws -> BackgroundTask
}

/// A background run a bot started from chat.
public struct BackgroundTask: Equatable, Sendable {
    public var runId: String
    /// "running", or "queued" when other work holds every slot.
    public var status: String
    public init(runId: String, status: String) { self.runId = runId; self.status = status }
}

public extension ToolHost {
    func runCommand(chat: ChatInfo, bot: Bot, command: String, timeoutS: Int, background: Bool) -> AsyncThrowingStream<CommandEvent, Error> {
        AsyncThrowingStream { $0.finish(throwing: ToolError("the team machine is not available")) }
    }
    func fileTool(chat: ChatInfo, bot: Bot, name: String, input: JSONValue) async throws -> String {
        throw ToolError("the team machine is not available")
    }
    func startBackgroundTask(chat: ChatInfo, bot: Bot, task: String, deliverable: Bool, onlyMe: Bool) async throws -> BackgroundTask {
        throw ToolError("background runs are not available")
    }
}

public enum OrchestratorEvent: Sendable {
    /// A bot starts replying; the entry is a placeholder whose text fills in through `.update`.
    case turnStarted(ThreadEntry)
    case update(entryId: String, StreamUpdate)
    case turnFinished(ThreadEntry)
    /// Handoffs and notes, appended to the thread.
    case added(ThreadEntry)
}

public struct Handoff: Equatable, Sendable {
    public var from: String
    public var to: String
    public var task: String
    public var reportBack: Bool
}

/// Runs a chat turn: routes the user message, streams each bot's reply, executes tools,
/// follows handoffs, and stops at the hop limit.
public final class Orchestrator: @unchecked Sendable {
    public let transport: MessageTransport
    public weak var host: ToolHost?
    public var hopLimit: Int
    public var maxToolRounds = 8
    /// Bots with a machine iterate more (run, read output, fix, rerun).
    public var machineToolRounds = 30

    public init(transport: MessageTransport, host: ToolHost?, hopLimit: Int = 6) {
        self.transport = transport
        self.host = host
        self.hopLimit = hopLimit
    }

    /// `entries` must already contain the user's message as the last entry.
    public func respond(chat: ChatInfo, bots: [Bot], entries: [ThreadEntry], digests: [String: Digest], spoken: Bool = false) -> AsyncThrowingStream<OrchestratorEvent, Error> {
        AsyncThrowingStream { continuation in
            let task = Task {
                do {
                    try await self.run(chat: chat, bots: bots, entries: entries, digests: digests, spoken: spoken) { continuation.yield($0) }
                    continuation.finish()
                } catch {
                    continuation.finish(throwing: error)
                }
            }
            continuation.onTermination = { _ in task.cancel() }
        }
    }

    func run(chat: ChatInfo, bots: [Bot], entries initial: [ThreadEntry], digests: [String: Digest], spoken: Bool, emit: (OrchestratorEvent) -> Void) async throws {
        var entries = initial
        let members = bots.filter { chat.botIds.contains($0.id) }
        let byId = Dictionary(uniqueKeysWithValues: members.map { ($0.id, $0) })
        let byName = Dictionary(members.map { ($0.name.lowercased(), $0) }, uniquingKeysWith: { a, _ in a })
        let userText = initial.last(where: { $0.kind == .user })?.text ?? ""
        var queue = Router.route(userText, chat: chat, bots: bots).botIds
        var turns = 0
        var lastSpeaker: String?

        let digest = { (id: String) in digests[id] ?? digests["*"] ?? Digest() }
        let spokenNote: String? = spoken ? Prompts.spokenStyle : nil

        // Normal turns, up to the hop limit. The last allowed turn can't hand off: nobody would pick it up.
        while !queue.isEmpty, turns < hopLimit {
            try Task.checkCancellation()
            let botId = queue.removeFirst()
            guard let bot = byId[botId] else { continue }
            let (entry, handoffs) = try await runTurn(bot: bot, chat: chat, bots: members, entries: entries, digest: digest(bot.id), note: spokenNote, allowHandoff: turns + 1 < hopLimit, emit: emit)
            entries.append(entry)
            emit(.turnFinished(entry))
            turns += 1
            lastSpeaker = bot.id

            var requeueRequester = false
            for h in handoffs {
                guard let target = byName[h.to.lowercased()], target.id != bot.id else { continue }
                let e = ThreadEntry(kind: .handoff, botId: bot.id, toBotId: target.id, text: h.task)
                entries.append(e)
                emit(.added(e))
                if !queue.contains(target.id) { queue.append(target.id) }
                if h.reportBack { requeueRequester = true }
            }
            if requeueRequester, !queue.contains(bot.id) { queue.append(bot.id) }
        }

        // Out of hops: the Lead wraps up with where things stand, unless it already had the last word.
        if turns >= hopLimit, chat.isGroup, let lead = chat.effectiveLeadId.flatMap({ byId[$0] }), lastSpeaker != lead.id {
            try Task.checkCancellation()
            let note = [spokenNote, Self.hopLimitNote].compactMap { $0 }.joined(separator: "\n\n")
            let (entry, _) = try await runTurn(bot: lead, chat: chat, bots: members, entries: entries, digest: digest(lead.id), note: note, allowHandoff: false, emit: emit)
            emit(.turnFinished(entry))
        }
    }

    static let hopLimitNote = "[Note]: The hand-off limit for this message was reached. Summarize where things stand and the single next action for the user. Do not hand off."

    /// One bot's reply, including any tool-use rounds.
    func runTurn(bot: Bot, chat: ChatInfo, bots: [Bot], entries: [ThreadEntry], digest: Digest, note: String?, allowHandoff: Bool, emit: (OrchestratorEvent) -> Void) async throws -> (ThreadEntry, [Handoff]) {
        let history = Transcript.history(for: bot.id, in: entries)
        let ctx = Transcript.newContext(for: bot, chat: chat, bots: bots, entries: entries, extraNote: note)
        var turn = BotTurn(context: ctx.messages, model: bot.mode.model, goalSeen: ctx.goalSeen)
        var entry = ThreadEntry(kind: .bot, botId: bot.id, text: "")
        emit(.turnStarted(entry))
        var handoffs: [Handoff] = []

        let rounds = bot.machinePolicy == .off ? maxToolRounds : max(maxToolRounds, machineToolRounds)
        for _ in 0..<rounds {
            let body = RequestBuilder.body(bot: bot, chat: chat, bots: bots, digest: digest, messages: history + turn.context + turn.messages)
            var acc = MessageAccumulator()
            var parser = SSEParser()
            do {
                for try await line in try await transport.lines(body: body.encoded()) {
                    try Task.checkCancellation()
                    if let ev = parser.feed(line) {
                        for u in try acc.apply(data: ev.data) { emit(.update(entryId: entry.id, u)) }
                    }
                }
                if let ev = parser.finish() {
                    for u in try acc.apply(data: ev.data) { emit(.update(entryId: entry.id, u)) }
                }
            } catch {
                // keep what streamed as plain text; an incomplete turn can't be replayed as-is
                let partial = (turn.displayText + (acc.content.compactMap { $0.type == "text" ? $0["text"]?.string : nil }.joined()))
                entry.text = partial.isEmpty ? "⚠️ \(error.localizedDescription)" : partial + "\n\n⚠️ \(error.localizedDescription)"
                entry.turn = nil
                return (entry, [])
            }

            turn.messages.append(acc.message)
            turn.stopReason = acc.stopReason
            turn.inputTokens += acc.inputTokens
            turn.outputTokens += acc.outputTokens
            turn.cacheReadTokens += acc.cacheReadTokens
            if !acc.thinkingSummary.isEmpty { turn.thinkingSummary += acc.thinkingSummary }
            if acc.model.isEmpty == false { turn.model = acc.model }

            if acc.stopReason == "pause_turn" { continue } // server tool paused; send back as-is to continue
            guard acc.stopReason == "tool_use" else { break }

            var results: [JSONValue] = []
            for use in acc.toolUses {
                let id = use["id"]?.string ?? ""
                let name = use["name"]?.string ?? ""
                let input = use["input"] ?? [:]
                var output: String
                var isError = false
                do {
                    switch name {
                    case "handoff":
                        guard allowHandoff else { throw ToolError("Hand-off limit reached for this message: no one else will reply. Finish what you can yourself and state the next step.") }
                        guard let to = input["to"]?.string, let task = input["task"]?.string, !task.isEmpty else { throw ToolError("handoff needs to and task") }
                        guard bots.contains(where: { $0.name.lowercased() == to.lowercased() && $0.id != bot.id }) else { throw ToolError("no teammate named \(to)") }
                        handoffs.append(Handoff(from: bot.id, to: to, task: task, reportBack: input["report_back"]?.bool ?? false))
                        output = "Handed off to \(to). They will reply in the chat after you."
                    case "save_page":
                        guard let title = input["title"]?.string, let md = input["markdown"]?.string else { throw ToolError("save_page needs title and markdown") }
                        output = try await requireHost().savePage(chat: chat, bot: bot, title: title, markdown: md)
                    case "remember":
                        guard let store = input["store"]?.string, let note = input["note"]?.string else { throw ToolError("remember needs store and note") }
                        output = try await requireHost().remember(chat: chat, bot: bot, store: store, note: note)
                    case "load_skill":
                        guard let n = input["name"]?.string else { throw ToolError("load_skill needs name") }
                        let skill = try await requireHost().loadSkill(name: n)
                        turn.skillsUsed.append(SkillUse(skill: n, versionId: skill.versionId))
                        output = skill.content
                    case "propose_skill":
                        guard let n = input["name"]?.string, let b = input["body"]?.string else { throw ToolError("propose_skill needs name and body") }
                        output = try await requireHost().proposeSkill(chat: chat, bot: bot, name: n, description: input["description"]?.string ?? "", whenToUse: input["when_to_use"]?.string ?? "", body: b, reason: input["reason"]?.string ?? "")
                    case "bash":
                        guard let command = input["command"]?.string, !command.trimmingCharacters(in: .whitespaces).isEmpty else { throw ToolError("bash needs command") }
                        emit(.update(entryId: entry.id, .commandStarted(command)))
                        var finished: CommandResult?
                        var approvalId = ""
                        for try await ev in try requireHost().runCommand(chat: chat, bot: bot, command: command, timeoutS: min(max(input["timeout_s"]?.int ?? 120, 1), 3600), background: input["background"]?.bool ?? false) {
                            try Task.checkCancellation()
                            switch ev {
                            case .output(let s): emit(.update(entryId: entry.id, .commandOutput(s)))
                            case .approvalNeeded(let id, let reason):
                                approvalId = id
                                emit(.update(entryId: entry.id, .approvalNeeded(id: id, command: command, reason: reason)))
                            case .approvalResolved(let allowed): emit(.update(entryId: entry.id, .approvalResolved(id: approvalId, allowed: allowed)))
                            case .finished(let r): finished = r
                            }
                        }
                        guard let r = finished else { throw ToolError("the command ended without a result") }
                        emit(.update(entryId: entry.id, .commandFinished(exitCode: r.denied == nil ? r.exitCode : nil)))
                        let formatted = MachineFormat.commandResult(r)
                        output = formatted.text
                        isError = formatted.isError
                    case "read_file", "write_file", "edit_file":
                        output = try await requireHost().fileTool(chat: chat, bot: bot, name: name, input: input)
                    case "start_background_task":
                        guard let task = input["task"]?.string?.trimmingCharacters(in: .whitespacesAndNewlines), !task.isEmpty else { throw ToolError("start_background_task needs task") }
                        let started = try await requireHost().startBackgroundTask(chat: chat, bot: bot, task: task, deliverable: input["deliverable"]?.bool ?? false, onlyMe: input["who"]?.string == "me")
                        let first = task.split(separator: "\n").first.map(String.init) ?? task
                        emit(.added(ThreadEntry(id: "run-\(started.runId)-start", kind: .note, botId: bot.id, text: "☁️ Working on it in the background: \(first.prefix(100))", runId: started.runId)))
                        output = "Started background run \(started.runId)" + (started.status == "queued" ? " (queued: it starts when a slot frees up)" : "") + ". It works on the server; its result arrives in this chat as ☁️ messages, and the user can tap the note to watch. Tell the user in one line, then carry on."
                    default:
                        throw ToolError("unknown tool \(name)")
                    }
                } catch {
                    output = (error as? ToolError)?.message ?? "Tool failed: \(error.localizedDescription)"
                    isError = true
                }
                var result: [String: JSONValue] = ["type": "tool_result", "tool_use_id": .string(id), "content": .string(output)]
                if isError { result["is_error"] = true }
                results.append(.object(result))
            }
            turn.messages.append(["role": "user", "content": .array(results)])
        }

        // never leave an unanswered tool call in history
        if let last = turn.messages.last, last["role"]?.string == "assistant",
           (last["content"]?.array ?? []).contains(where: { $0.type == "tool_use" }) {
            let unanswered = (last["content"]?.array ?? []).filter { $0.type == "tool_use" }.map { use -> JSONValue in
                ["type": "tool_result", "tool_use_id": use["id"] ?? "", "content": "Stopped: tool round limit reached.", "is_error": true]
            }
            turn.messages.append(["role": "user", "content": .array(unanswered)])
        }

        entry.turn = turn
        entry.text = turn.stopReason == "refusal" && turn.displayText.isEmpty ? "I can't help with that request." : turn.displayText
        return (entry, handoffs)
    }

    private func requireHost() throws -> ToolHost {
        guard let host else { throw ToolError("tools are unavailable right now") }
        return host
    }
}

public struct ToolError: Error, Sendable {
    public var message: String
    public init(_ message: String) { self.message = message }
}
