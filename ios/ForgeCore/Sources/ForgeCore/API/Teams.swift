import Foundation

// Teams and bots, as the web app edits them (server/web/src/screens/Teams.tsx): a chat's team and settings
// (PUT /chats/:id), and a bot (PUT /bots/:id, DELETE /bots/:id).

/// A check that failed before anything was sent; its message is shown as it is.
public struct TeamFormError: Error, LocalizedError, Equatable, Sendable {
    public var message: String
    public init(_ message: String) { self.message = message }
    public var errorDescription: String? { message }
}

// MARK: - A chat's team

/// Who answers a message that names nobody, in a team.
public enum TeamTalk: String, CaseIterable, Sendable, Identifiable {
    /// Everyone may speak: the Lead first, then each teammate that has something of its own (the default).
    case all
    /// Only the Lead, and whoever it hands work to or you name.
    case lead

    public var id: String { rawValue }

    public var label: String {
        switch self {
        case .all: "Everyone may speak"
        case .lead: "The Lead first"
        }
    }

    public var hint: String {
        switch self {
        case .all: "The Lead answers first. Then each teammate has the floor: it speaks if it has something of its own to say, and stays silent if not. They follow the Lead's direction. Every teammate reads each message, so this uses more of your model budget."
        case .lead: "Only the Lead answers. A teammate speaks when the Lead hands it work, or when you name it with @Name or write to @everyone. Cheaper and quieter."
        }
    }
}

/// What the team editor holds while you pick the bots of a new chat or change a chat's settings (the web app's
/// TeamForm state).
public struct TeamDraft: Hashable, Sendable {
    /// The server refuses a bigger team.
    public static let maxBots = 5

    /// The chat being changed; nil for a new chat.
    public var chatId: String?
    public var title: String
    /// In the order they were picked.
    public var botIds: [String]
    public var leadId: String
    public var goal: String
    public var repo: String
    public var branch: String
    /// Wake the bot when its background work ends.
    public var wake: Bool
    public var talk: TeamTalk
    /// YOLO mode.
    public var yolo: Bool

    /// A new chat: no bots picked yet, wake on, everyone may speak, YOLO off.
    public init() {
        chatId = nil; title = ""; botIds = []; leadId = ""; goal = ""; repo = ""; branch = ""
        wake = true; talk = .all; yolo = false
    }

    /// A chat's settings as GET /chats/:id sends them.
    public init(chat: Chat) {
        chatId = chat.id
        title = chat.title
        botIds = chat.botIds
        leadId = chat.leadId ?? ""
        goal = chat.goal ?? ""
        repo = chat.repo?.url ?? ""
        branch = chat.repo?.branch ?? ""
        wake = chat.wake != false
        talk = chat.talk == "lead" ? .lead : .all
        yolo = chat.yolo == true
    }

    public var isNew: Bool { chatId == nil }
    /// More than one bot picked: a team, with a Lead, a goal, who answers and YOLO mode.
    public var isTeam: Bool { botIds.count > 1 }
    /// The Lead: the one you made lead if it is picked, otherwise the first bot picked.
    public var lead: String? { botIds.contains(leadId) ? leadId : botIds.first }

    public func includes(_ botId: String) -> Bool { botIds.contains(botId) }

    /// Picks a bot, or leaves it out.
    public mutating func toggle(_ botId: String) {
        if let i = botIds.firstIndex(of: botId) { botIds.remove(at: i) } else { botIds.append(botId) }
    }

    public mutating func set(_ botId: String, included: Bool) {
        if included != includes(botId) { toggle(botId) }
    }

    /// The name field's placeholder.
    public var titlePlaceholder: String { isTeam ? "e.g. Launch team" : "Optional" }

    /// "3 picked", or nothing with none.
    public var pickedText: String { botIds.isEmpty ? "" : "\(botIds.count) picked" }

    /// What PUT /chats/:id is sent, after the checks the web app makes first. The title falls back to the bot's
    /// name for one bot, or "Team". Fields left out keep their value on the server.
    public func body(id: String, bots: [Bot]) throws -> JSONValue {
        if botIds.isEmpty { throw TeamFormError("Pick at least one bot") }
        if botIds.count > Self.maxBots { throw TeamFormError("A team can have at most \(Self.maxBots) bots") }
        let name = title.teamTrimmed
        let t = !name.isEmpty ? name : (botIds.count == 1 ? (bots.first { $0.id == botIds[0] }?.name ?? "Team") : "Team")
        var o: [String: JSONValue] = [
            "id": .string(id),
            "title": .string(t),
            "botIds": .array(botIds.map { .string($0) }),
            "wake": .bool(wake),
            "talk": .string(talk.rawValue),
            "yolo": .bool(yolo),
        ]
        if isTeam, let lead { o["leadId"] = .string(lead) }
        let g = goal.teamTrimmed
        if !g.isEmpty { o["goal"] = .string(g) }
        let url = repo.teamTrimmed
        if !url.isEmpty {
            var r: [String: JSONValue] = ["url": .string(url)]
            let b = branch.teamTrimmed
            if !b.isEmpty { r["branch"] = .string(b) }
            o["repo"] = .object(r)
        }
        return .object(o)
    }
}

// MARK: - A bot

/// A ready-made start for a new bot: its emoji, name and role.
public struct BotFormPreset: Hashable, Sendable, Identifiable {
    public var emoji: String
    public var name: String
    public var role: String
    public var id: String { name }

    public static let all: [BotFormPreset] = [
        BotFormPreset(emoji: "🛠", name: "Engineer", role: "Software engineer who writes, runs and tests code"),
        BotFormPreset(emoji: "🔎", name: "Researcher", role: "Researcher who finds and checks facts with sources"),
        BotFormPreset(emoji: "✍️", name: "Writer", role: "Writer who drafts clear, friendly copy"),
        BotFormPreset(emoji: "📋", name: "PM", role: "Product manager who plans, breaks down work and keeps the team on track"),
    ]
}

/// A bot as the bot editor changes it: the record exactly as GET /bots sent it, so a field this app doesn't know
/// is sent back untouched (as the web app does by spreading the record).
public struct BotForm: Hashable, Sendable, Identifiable {
    public private(set) var record: [String: JSONValue]

    public init(record: JSONValue) { self.record = record.object ?? [:] }

    /// A new bot with the web app's defaults.
    public static func blank(id: String = Format.newId("bot")) -> BotForm {
        BotForm(record: [
            "id": .string(id), "name": "", "emoji": "🤖", "role": "", "instructions": "", "mode": "build", "webSearch": true,
            "machine": "askRisky", "learning": ["memory": "auto", "skills": "ask"],
        ])
    }

    public var id: String { record["id"]?.string ?? "" }

    public var name: String {
        get { record["name"]?.string ?? "" }
        set { record["name"] = .string(newValue) }
    }

    public var emoji: String {
        get { record["emoji"]?.string ?? "" }
        set { record["emoji"] = .string(newValue) }
    }

    public var role: String {
        get { record["role"]?.string ?? "" }
        set { record["role"] = .string(newValue) }
    }

    public var instructions: String {
        get { record["instructions"]?.string ?? "" }
        set { record["instructions"] = .string(newValue) }
    }

    /// Thinking: Build when the record says nothing.
    public var mode: Mode {
        get { record["mode"]?.string.flatMap(Mode.init(rawValue:)) ?? .build }
        set { record["mode"] = .string(newValue.rawValue) }
    }

    /// Team machine: ask before risky commands when the record says nothing.
    public var machine: CommandPolicy {
        get { record["machine"]?.string.flatMap(CommandPolicy.init(rawValue:)) ?? .askRisky }
        set { record["machine"] = .string(newValue.rawValue) }
    }

    /// Search the web. A record without it searches (that is how the server runs it).
    public var webSearch: Bool {
        get { record["webSearch"]?.bool ?? true }
        set { record["webSearch"] = .bool(newValue) }
    }

    /// New memories: kept automatically when the record says nothing.
    public var memory: LearningPolicy {
        get { record["learning"]?["memory"]?.string.flatMap(LearningPolicy.init(rawValue:)) ?? .auto }
        set { setLearning("memory", newValue) }
    }

    /// New skills: ask first when the record says nothing.
    public var skills: LearningPolicy {
        get { record["learning"]?["skills"]?.string.flatMap(LearningPolicy.init(rawValue:)) ?? .ask }
        set { setLearning("skills", newValue) }
    }

    /// The voice this phone reads the bot's replies in (an AVSpeechSynthesisVoice identifier); nil picks one.
    public var voice: String? {
        get { record["voice"]?.string }
        set {
            if let newValue, !newValue.isEmpty { record["voice"] = .string(newValue) } else { record.removeValue(forKey: "voice") }
        }
    }

    private mutating func setLearning(_ key: String, _ value: LearningPolicy) {
        var l = record["learning"]?.object ?? [:]
        l[key] = .string(value.rawValue)
        record["learning"] = .object(l)
    }

    /// Fills in a preset's emoji, name and role.
    public mutating func apply(_ preset: BotFormPreset) {
        emoji = preset.emoji
        name = preset.name
        role = preset.role
    }

    /// What PUT /bots/:id is sent: the record with its name and role trimmed and without `updatedAt`.
    public func body() throws -> JSONValue {
        let n = name.teamTrimmed, r = role.teamTrimmed
        if n.isEmpty || r.isEmpty { throw TeamFormError("A bot needs a name and a role") }
        var o = record
        o["name"] = .string(n)
        o["role"] = .string(r)
        o.removeValue(forKey: "updatedAt")
        return .object(o)
    }

    // MARK: limits and labels

    /// The longest emoji and name the editor takes, in UTF-16 units as the web app counts them.
    public static let emojiLimit = 8
    public static let nameLimit = 40

    /// `s` cut to at most `limit` UTF-16 units, without splitting a character.
    public static func clip(_ s: String, _ limit: Int) -> String {
        guard s.utf16.count > limit else { return s }
        var out = "", n = 0
        for ch in s {
            let w = String(ch).utf16.count
            if n + w > limit { break }
            out.append(ch)
            n += w
        }
        return out
    }

    /// The team machine choices, in the web app's order.
    public static let machineChoices: [CommandPolicy] = [.askRisky, .askAlways, .free, .off]

    public static func label(_ p: CommandPolicy) -> String {
        switch p {
        case .askRisky: "Ask before risky commands"
        case .askAlways: "Ask before every command"
        case .free: "Run freely"
        case .off: "No machine access"
        }
    }

    public static let learningChoices: [LearningPolicy] = [.auto, .ask, .off]

    public static func label(_ l: LearningPolicy) -> String {
        switch l {
        case .auto: "Keep automatically"
        case .ask: "Ask me first"
        case .off: "Off"
        }
    }

    /// The machine pill on a bot's card: none without machine access.
    public static func machinePill(_ p: CommandPolicy?) -> String? {
        switch p {
        case .off: nil
        case .free: "Runs freely"
        default: "Asks first"
        }
    }

    /// The question asked before deleting a bot.
    public static func deleteQuestion(_ name: String) -> String { "Delete \(name)? Its memory and skills go with it." }
}

extension String {
    fileprivate var teamTrimmed: String { trimmingCharacters(in: .whitespacesAndNewlines) }
}

// MARK: - Requests

extension BackendClient {
    /// Starts a new chat (a new id) or saves a chat's settings: PUT /chats/:id. Answers the chat's id.
    /// 410 if the chat was deleted; every bot must exist.
    @discardableResult
    public func saveTeam(_ draft: TeamDraft, bots: [Bot]) async throws -> String {
        let id = draft.chatId ?? Format.newId("chat")
        try await saveChat(id: id, draft.body(id: id, bots: bots))
        return id
    }

    /// Every bot as the server keeps it (GET /bots), each ready to edit.
    public func botForms() async throws -> [BotForm] {
        (try await callJSON("GET", "bots").array ?? []).filter { $0.object != nil }.map(BotForm.init(record:))
    }

    /// Creates or saves a bot: PUT /bots/:id. 410 if the bot was deleted.
    public func saveBotForm(_ form: BotForm) async throws {
        try await saveBot(form.body(), id: form.id)
    }
}
