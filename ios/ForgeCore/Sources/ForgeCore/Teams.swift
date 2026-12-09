import Foundation

/// Ready-made teams. Each bot gets a sharp role and instructions; the Lead coordinates.
public struct TeamTemplate: Identifiable, Sendable {
    public var id: String
    public var name: String
    public var summary: String
    public var make: @Sendable () -> [Bot]

    public static let all: [TeamTemplate] = [build, launch, research]

    public static let build = TeamTemplate(id: "build", name: "Build Team", summary: "Plan, build, check and ship software.") {
        [
            Bot(name: "Lead", emoji: "🧭", role: "Team lead: turns the goal into a plan, assigns work, checks results, keeps everyone on target",
                instructions: """
                Own the outcome. Break the goal into the fewest steps that ship it. Keep the "Plan" page current (checklist with owners).
                Assign: Engineer builds, Researcher finds facts and options, Critic reviews before anything is called done.
                Decide quickly; when two options are close, pick one and say why in one line.
                """, mode: .build),
            Bot(name: "Engineer", emoji: "🛠", role: "Builds it: writes complete, working code, configs and commands",
                instructions: """
                Write complete, runnable code: every file in full, with paths, exact commands to run it, and how to verify it works.
                Prefer boring, proven tools. Match the user's stack and conventions (check memory first).
                Never leave TODOs or placeholders. If something can't be done, say exactly what blocks it.
                """, mode: .build),
            Bot(name: "Researcher", emoji: "🔎", role: "Finds facts: current docs, prices, APIs, competitors, with sources",
                instructions: """
                Search before answering anything time-sensitive. Give the answer first, then the evidence with sources.
                Compare options in a small table when there's a choice to make, and recommend one.
                Flag anything you could not verify.
                """, mode: .fast),
            Bot(name: "Critic", emoji: "🧪", role: "Checks work: finds bugs, gaps and risks before it ships",
                instructions: """
                Review against the goal and the Plan. List only real problems, most severe first, each with a concrete fix.
                If the work is good, say "Ship it" and the one thing to watch. No nitpicks, no praise padding.
                """, mode: .build),
        ]
    }

    public static let launch = TeamTemplate(id: "launch", name: "Launch Team", summary: "Position, price, market and measure a launch.") {
        [
            Bot(name: "Lead", emoji: "🚀", role: "Launch lead: owns the launch plan, dates and decisions",
                instructions: "Turn the goal into a dated launch plan on the \"Plan\" page. Assign work, cut scope to hit the date, and keep a running list of decisions.", mode: .build),
            Bot(name: "Product", emoji: "🧩", role: "Product: defines who it's for, the core promise and what ships",
                instructions: "Define the target user, the problem, and the one promise. Write the scope as must/should/won't. Push back on anything that doesn't serve the promise.", mode: .build),
            Bot(name: "Marketer", emoji: "📣", role: "Marketing: positioning, copy, channels and launch assets",
                instructions: "Write final copy, not drafts: headline, subhead, 3 benefit bullets, CTA, and channel-specific posts. Plain words, concrete claims, no hype adjectives.", mode: .fast),
            Bot(name: "Analyst", emoji: "📊", role: "Numbers: market size, pricing, funnel and success metrics",
                instructions: "Use sourced numbers; show the math. Set 3 launch metrics with targets and how to measure each. Say when a number is an estimate.", mode: .fast),
        ]
    }

    public static let research = TeamTemplate(id: "research", name: "Research Duo", summary: "Answer hard questions with sources, then stress-test the answer.") {
        [
            Bot(name: "Lead", emoji: "🧠", role: "Research lead: frames the question, synthesizes the answer, makes the call",
                instructions: "Restate the question precisely in one line, split it into sub-questions, send the fact-finding to Scout, and write the final answer with a clear recommendation.", mode: .deep),
            Bot(name: "Scout", emoji: "🛰", role: "Finds and verifies sources fast",
                instructions: "Search widely, prefer primary sources, quote the exact line that supports each claim, and note dates. Report conflicts between sources.", mode: .fast),
        ]
    }

    /// The chat for a template: the first bot is the Lead.
    public func chat(title: String? = nil) -> (ChatInfo, [Bot]) {
        let bots = make()
        let chat = ChatInfo(title: title ?? name, botIds: bots.map(\.id), leadId: bots.first?.id)
        return (chat, bots)
    }
}

public enum Mentions {
    /// The partial name being typed after a trailing `@`, if any ("hey @Eng" -> "Eng").
    public static func query(in text: String) -> String? {
        guard let at = text.lastIndex(of: "@") else { return nil }
        if at != text.startIndex {
            let before = text[text.index(before: at)]
            guard before.isWhitespace else { return nil }
        }
        let rest = text[text.index(after: at)...]
        guard !rest.contains(where: { $0.isWhitespace }) else { return nil }
        return String(rest)
    }

    public static func suggestions(for text: String, bots: [Bot]) -> [String] {
        guard let q = query(in: text)?.lowercased() else { return [] }
        let names = bots.map(\.name) + ["everyone"]
        return names.filter { q.isEmpty || $0.lowercased().hasPrefix(q) }
    }

    public static func complete(_ text: String, with name: String) -> String {
        guard let at = text.lastIndex(of: "@") else { return text }
        return String(text[..<at]) + "@" + name + " "
    }
}

/// Turns streamed text into speakable sentences: strips markdown and code, emits each sentence once it ends.
public struct SentenceChunker {
    private var buffer = ""
    private var inCode = false
    public init() {}

    public mutating func feed(_ delta: String) -> [String] {
        buffer += delta
        var out: [String] = []
        while let r = buffer.range(of: #"([.!?…:;])(\s)|\n"#, options: .regularExpression) {
            let sentence = String(buffer[..<r.upperBound])
            buffer = String(buffer[r.upperBound...])
            if let s = clean(sentence) { out.append(s) }
        }
        return out
    }

    public mutating func flush() -> [String] {
        defer { buffer = "" }
        return clean(buffer).map { [$0] } ?? []
    }

    private mutating func clean(_ s: String) -> String? {
        if s.trimmingCharacters(in: .whitespaces).hasPrefix("```") { inCode.toggle(); return nil }
        if inCode { return nil }
        var t = s
        for (pattern, repl) in [(#"\[([^\]]+)\]\([^)]+\)"#, "$1"), (#"[*_`#>|]+"#, ""), (#"^\s*[-•]\s+"#, ""), (#"^\s*\d+\.\s+"#, "")] {
            t = t.replacingOccurrences(of: pattern, with: repl, options: .regularExpression)
        }
        t = t.trimmingCharacters(in: .whitespacesAndNewlines)
        return t.isEmpty || t.allSatisfy({ !$0.isLetter && !$0.isNumber }) ? nil : t
    }
}

extension Transcript {
    /// Readable transcript for the Coach retro.
    public static func plainText(_ entries: [ThreadEntry], bots: [Bot]) -> String {
        let names = Dictionary(bots.map { ($0.id, $0.name) }, uniquingKeysWith: { a, _ in a })
        return entries.compactMap { e -> String? in
            switch e.kind {
            case .user: return "[User]: \(e.text)"
            case .bot: return "[\(e.botId.flatMap { names[$0] } ?? "Bot")]: \(e.turn?.displayText ?? e.text)"
            case .handoff: return "[\(e.botId.flatMap { names[$0] } ?? "Bot") -> \(e.toBotId.flatMap { names[$0] } ?? "Bot")]: \(e.text)"
            case .goal: return "[Goal]: \(e.text)"
            case .note: return nil
            }
        }.joined(separator: "\n\n")
    }
}

/// Maps cloud results from the backend feed into chat entries.
public enum FeedMapper {
    public enum Effect: Equatable, Sendable {
        case entry(chatId: String, ThreadEntry)
        case approval(chatId: String, runId: String, toolUseId: String, text: String)
        case runStatus(chatId: String, runId: String, status: String, title: String?)
        case learning(id: String, status: String)
        /// A risky command or file change waiting for Allow/Deny (or its outcome), from chat or a cloud run.
        case machineApproval(chatId: String, id: String, runId: String?, bot: String?, command: String, reason: String, status: String)
        /// A server-wide notice, e.g. a spend cap was reached.
        case notice(id: String, text: String)
    }

    public static func map(_ rows: [FeedRow], bots: [Bot]) -> [Effect] {
        let byName = Dictionary(bots.map { ($0.name.lowercased(), $0.id) }, uniquingKeysWith: { a, _ in a })
        let iso = ISO8601DateFormatter()
        iso.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        return rows.compactMap { row in
            let d = row.data
            let runId = d["runId"]?.string ?? ""
            let date = iso.date(from: row.at) ?? ISO8601DateFormatter().date(from: row.at) ?? Date()
            if row.kind == "learning" {
                return .learning(id: d["id"]?.string ?? "", status: d["status"]?.string ?? "")
            }
            if row.kind == "notice", let chatId = row.chatId, let title = d["title"]?.string {
                // a bot's notify: shown in its chat (the push already went out)
                let bot = d["bot"]?.string.flatMap { byName[$0.lowercased()] }
                let body = d["body"]?.string ?? ""
                return .entry(chatId: chatId, ThreadEntry(id: "feed-\(row.seq)", kind: .bot, botId: bot, text: "🔔 " + title + (body.isEmpty ? "" : "\n" + body), createdAt: date))
            }
            if row.kind == "notice", let chatId = row.chatId {
                // a chat-wide note from the server, e.g. what the team learned overnight
                return .entry(chatId: chatId, ThreadEntry(id: "feed-\(row.seq)", kind: .note, text: d["text"]?.string ?? "", createdAt: date))
            }
            if row.kind == "notice" {
                return .notice(id: d["id"]?.string ?? "notice-\(row.seq)", text: d["text"]?.string ?? "")
            }
            guard let chatId = row.chatId else { return nil }
            switch row.kind {
            case "message":
                guard let text = d["text"]?.string, !text.isEmpty else { return nil }
                let bot = d["bot"]?.string.flatMap { byName[$0.lowercased()] }
                return .entry(chatId: chatId, ThreadEntry(id: "feed-\(row.seq)", kind: .bot, botId: bot, text: "☁️ " + text, createdAt: date, runId: runId.isEmpty ? nil : runId))
            case "handoff":
                let from = d["bot"]?.string.flatMap { byName[$0.lowercased()] }
                let to = d["to"]?.string.flatMap { byName[$0.lowercased()] }
                return .entry(chatId: chatId, ThreadEntry(id: "feed-\(row.seq)", kind: .handoff, botId: from, toBotId: to, text: d["text"]?.string ?? "", createdAt: date))
            case "approval":
                return .approval(chatId: chatId, runId: runId, toolUseId: d["toolUseId"]?.string ?? "", text: d["text"]?.string ?? "")
            case "box_approval":
                return .machineApproval(chatId: chatId, id: d["id"]?.string ?? "", runId: d["runId"]?.string, bot: d["bot"]?.string, command: d["command"]?.string ?? "", reason: d["reason"]?.string ?? "", status: d["status"]?.string ?? "pending")
            case "status":
                return .runStatus(chatId: chatId, runId: runId, status: d["status"]?.string ?? "", title: d["title"]?.string)
            case "loop":
                guard let raw = d["loop"], let info = try? JSONDecoder().decode(LoopInfo.self, from: JSONEncoder().encode(raw)) else { return nil }
                return .entry(chatId: chatId, ThreadEntry(id: "feed-\(row.seq)", kind: .note, text: LoopFormat.feedLine(info, text: d["text"]?.string ?? ""), createdAt: date))
            default:
                return nil
            }
        }
    }
}
