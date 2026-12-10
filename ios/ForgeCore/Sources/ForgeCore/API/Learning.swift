import Foundation

// Learning: memories and skill changes the bots picked up, as the web app's Learning screen reads them
// (GET /learning, POST /learning/:id/:action; server/src/learning.ts listLearning).

/// One thing a bot learned or wants to learn: a memory file or a skill change. `LearningRow` without the skill's
/// folder; this is the whole row the server sends, decoded leniently.
public struct LearningEntry: Decodable, Sendable, Identifiable, Hashable {
    public var id: String
    public var botId: String?
    public var chatId: String?
    /// coach, edit, outcome, dream, practice, cloud, rollback, feedback, bot, or something newer.
    public var source: String
    /// memory | skill
    public var kind: String
    /// upsert | delete
    public var action: String
    public var store: String
    public var path: String
    public var content: String?
    public var prevContent: String?
    public var reason: String?
    /// pending | applied | undone | rejected | forgotten
    public var status: String
    public var createdAt: String
    /// A skill change: the names of its other files (scripts, reference notes, a tool server).
    public var files: [String]
    /// A skill change waiting for a decision: the whole folder, as JSON (path -> content).
    public var filesJson: String?
    /// A skill change: what the check before publishing found, as JSON (`{tools, check}`).
    public var metaJson: String?

    enum CodingKeys: String, CodingKey {
        case id, botId, chatId, source, kind, action, store, path, content, prevContent, reason, status, createdAt, files, filesJson, metaJson
    }

    public init(id: String, botId: String? = nil, chatId: String? = nil, source: String = "bot", kind: String = "memory",
                action: String = "upsert", store: String = "", path: String = "", content: String? = nil, prevContent: String? = nil,
                reason: String? = nil, status: String = "pending", createdAt: String = "", files: [String] = [],
                filesJson: String? = nil, metaJson: String? = nil) {
        self.id = id; self.botId = botId; self.chatId = chatId; self.source = source; self.kind = kind; self.action = action
        self.store = store; self.path = path; self.content = content; self.prevContent = prevContent; self.reason = reason
        self.status = status; self.createdAt = createdAt; self.files = files; self.filesJson = filesJson; self.metaJson = metaJson
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = c.soft(.id, ""); botId = c.soft(.botId); chatId = c.soft(.chatId)
        source = c.soft(.source, ""); kind = c.soft(.kind, "memory"); action = c.soft(.action, "upsert")
        store = c.soft(.store, ""); path = c.soft(.path, "")
        content = c.soft(.content); prevContent = c.soft(.prevContent); reason = c.soft(.reason)
        status = c.soft(.status, ""); createdAt = c.soft(.createdAt, "")
        files = c.soft(.files, []); filesJson = c.soft(.filesJson); metaJson = c.soft(.metaJson)
    }

    public var isSkill: Bool { kind == "skill" }
    public var isPending: Bool { status == "pending" }
    public var isApplied: Bool { status == "applied" }
    /// The change takes something away.
    public var removes: Bool { action == "delete" }
    /// "Skill" or "Memory".
    public var kindLabel: String { isSkill ? "Skill" : "Memory" }
    /// Where it came from, in words ("from a conversation").
    public var sourceLabel: String { Self.sourceLabel(source) }
    /// There is something to show (the web app's Show/Hide).
    public var hasContent: Bool { !(content ?? "").isEmpty }

    /// The web app's source labels; an unknown source is shown as it is.
    public static func sourceLabel(_ source: String) -> String {
        switch source {
        case "coach": "from a conversation"
        case "edit": "from your edit"
        case "outcome": "from a run's result"
        case "dream": "overnight review"
        case "practice": "from a practice session"
        case "cloud": "written during a run"
        case "rollback": "put back: the newer version did worse"
        case "feedback": "from your rating"
        case "bot": "the bot proposed it"
        default: source
        }
    }

    /// "<bot> · <source> · <ago>[ · removes this]". `botName` is nil when the entry has no bot; a bot that is gone
    /// reads "A bot".
    public func byline(botName: String?, now: Date = Date()) -> String {
        var s = botId != nil ? "\(botName ?? "A bot") · " : ""
        s += "\(sourceLabel) · \(Format.ago(createdAt, now: now))"
        if removes { s += " · removes this" }
        return s
    }

    /// The tools a skill change adds (`meta_json.tools[].name`).
    public var tools: [String] {
        guard let metaJson, let meta = try? JSONValue.parse(metaJson) else { return [] }
        return (meta["tools"]?.array ?? []).compactMap { $0["name"]?.string }
    }

    /// " · adds the tool(s) a, b", or "" when it adds none.
    public var toolsNote: String {
        let t = tools
        guard !t.isEmpty else { return "" }
        return " · adds the tool\(t.count == 1 ? "" : "s") \(t.joined(separator: ", "))"
    }

    /// Every file of a skill change waiting for a decision, except SKILL.md and CHANGELOG.md (its `content` is
    /// SKILL.md): a skill can carry code, so before you keep it every file is there to read. In the server's order.
    public var folder: [LearningFile] {
        guard let filesJson, let all = (try? JSONValue.parse(filesJson))?.object else { return [] }
        let hidden: Set<String> = ["SKILL.md", "CHANGELOG.md"]
        var out: [LearningFile] = []
        var seen = Set<String>()
        // `files` is the folder's names in the server's order (minus the two above)
        for name in files where !hidden.contains(name) {
            if let text = all[name]?.string, seen.insert(name).inserted { out.append(LearningFile(name: name, text: text)) }
        }
        for name in all.keys.sorted() where !hidden.contains(name) && !seen.contains(name) {
            if let text = all[name]?.string { out.append(LearningFile(name: name, text: text)) }
        }
        return out
    }
}

/// One file of a skill change: its path in the skill's folder and its text.
public struct LearningFile: Sendable, Hashable, Identifiable {
    public var name: String
    public var text: String
    public var id: String { name }
    public init(name: String, text: String) { self.name = name; self.text = text }
}

/// What you can do with a learning entry: keep or reject one that waits for you, undo or forget one that was applied.
public enum LearningDecision: String, Sendable, CaseIterable {
    case approve, reject, undo, forget
}

extension BackendClient {
    /// Up to 200 entries, newest first; `status: "pending"` for the ones waiting for you.
    public func learningEntries(status: String? = nil) async throws -> [LearningEntry] {
        try await send("GET", "learning", query: ["status": status])
    }

    /// Keep, reject, undo or forget an entry. Returns the entry as it is now.
    @discardableResult
    public func decideLearning(id: String, _ decision: LearningDecision) async throws -> LearningEntry {
        try await send("POST", "learning/\(id)/\(decision.rawValue)")
    }
}
