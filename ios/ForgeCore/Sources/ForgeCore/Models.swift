import Foundation

public enum Mode: String, Codable, CaseIterable, Sendable, Identifiable {
    case fast, build, deep
    public var id: String { rawValue }

    public var model: String {
        switch self {
        case .fast: return "claude-haiku-5-5"
        case .build: return "claude-sonnet-5-5"
        case .deep: return "claude-opus-5-5"
        }
    }

    public var effort: String {
        switch self {
        case .fast: return "low"
        case .build: return "medium"
        case .deep: return "high"
        }
    }

    public var maxTokens: Int {
        switch self {
        case .fast: return 8_000
        case .build: return 32_000
        case .deep: return 64_000
        }
    }

    /// Fast skips thinking for the quickest first token; Deep shows a readable reasoning summary.
    public var thinking: JSONValue? {
        switch self {
        case .fast: return ["type": "disabled"]
        case .build: return nil // adaptive by default
        case .deep: return ["type": "adaptive", "display": "summarized"]
        }
    }

    public var label: String {
        switch self {
        case .fast: return "Fast"
        case .build: return "Build"
        case .deep: return "Deep"
        }
    }
}

public enum LearningPolicy: String, Codable, CaseIterable, Sendable {
    case auto, ask, off
}

public struct BotLearning: Codable, Hashable, Sendable {
    public var memory: LearningPolicy
    public var skills: LearningPolicy
    public init(memory: LearningPolicy = .auto, skills: LearningPolicy = .ask) {
        self.memory = memory
        self.skills = skills
    }
}

/// What a bot may do on the team machine. Risky commands (sudo, pushes, deleting folders,
/// anything outside /workspace) wait for the user's Allow / Deny unless the bot runs freely.
public enum CommandPolicy: String, Codable, CaseIterable, Sendable, Identifiable {
    case askRisky, free, askAlways, off
    public var id: String { rawValue }
    public var label: String {
        switch self {
        case .askRisky: "Ask for risky commands"
        case .free: "Run freely"
        case .askAlways: "Ask before every command"
        case .off: "No machine access"
        }
    }
}

public struct Bot: Codable, Hashable, Identifiable, Sendable {
    public var id: String
    public var name: String
    public var emoji: String
    public var role: String
    public var instructions: String
    public var mode: Mode
    public var webSearch: Bool
    public var voice: String?
    public var learning: BotLearning
    /// nil (older saves) means `.askRisky`.
    public var machine: CommandPolicy?
    public var machinePolicy: CommandPolicy { machine ?? .askRisky }
    /// When the server last saved it.
    public var updatedAt: String?

    enum CodingKeys: String, CodingKey { case id, name, emoji, role, instructions, mode, webSearch, voice, learning, machine, updatedAt }

    /// The server's bots leave out what is at its default.
    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        name = try c.decodeIfPresent(String.self, forKey: .name) ?? "Bot"
        emoji = (try? c.decodeIfPresent(String.self, forKey: .emoji)) ?? "🤖"
        role = (try? c.decodeIfPresent(String.self, forKey: .role)) ?? ""
        instructions = (try? c.decodeIfPresent(String.self, forKey: .instructions)) ?? ""
        mode = (try? c.decodeIfPresent(Mode.self, forKey: .mode)) ?? .build
        webSearch = (try? c.decodeIfPresent(Bool.self, forKey: .webSearch)) ?? true
        voice = try? c.decodeIfPresent(String.self, forKey: .voice)
        let l = try? c.decodeIfPresent(JSONValue.self, forKey: .learning)
        learning = BotLearning(memory: l?["memory"]?.string.flatMap(LearningPolicy.init(rawValue:)) ?? .auto,
                               skills: l?["skills"]?.string.flatMap(LearningPolicy.init(rawValue:)) ?? .ask)
        machine = try? c.decodeIfPresent(CommandPolicy.self, forKey: .machine)
        updatedAt = try? c.decodeIfPresent(String.self, forKey: .updatedAt)
    }

    public init(id: String = UUID().uuidString.lowercased(), name: String, emoji: String = "🤖", role: String, instructions: String = "",
                mode: Mode = .build, webSearch: Bool = true, voice: String? = nil, learning: BotLearning = BotLearning(), machine: CommandPolicy? = nil) {
        self.id = id
        self.name = name
        self.emoji = emoji
        self.role = role
        self.instructions = instructions
        self.mode = mode
        self.webSearch = webSearch
        self.voice = voice
        self.learning = learning
        self.machine = machine
    }
}

public struct ChatInfo: Codable, Hashable, Sendable {
    public var id: String
    public var title: String
    public var botIds: [String]
    public var leadId: String?
    public var goal: String?
    public var repo: Repo?

    public struct Repo: Codable, Hashable, Sendable {
        public var url: String
        public var branch: String?
        public init(url: String, branch: String? = nil) { self.url = url; self.branch = branch }
    }

    public init(id: String = UUID().uuidString.lowercased(), title: String, botIds: [String], leadId: String? = nil, goal: String? = nil, repo: Repo? = nil) {
        self.id = id
        self.title = title
        self.botIds = botIds
        self.leadId = leadId
        self.goal = goal
        self.repo = repo
    }

    public var isGroup: Bool { botIds.count > 1 }
    public var effectiveLeadId: String? { leadId ?? botIds.first }
}

public struct Attachment: Codable, Hashable, Sendable {
    public enum Kind: String, Codable, Sendable { case image, pdf, text }
    public var kind: Kind
    public var name: String
    public var mediaType: String
    /// base64 for image/pdf, raw text for text files
    public var data: String

    public init(kind: Kind, name: String, mediaType: String, data: String) {
        self.kind = kind
        self.name = name
        self.mediaType = mediaType
        self.data = data
    }

    public var contentBlock: JSONValue {
        switch kind {
        case .image:
            return ["type": "image", "source": ["type": "base64", "media_type": .string(mediaType), "data": .string(data)]]
        case .pdf:
            return ["type": "document", "source": ["type": "base64", "media_type": "application/pdf", "data": .string(data)], "title": .string(name)]
        case .text:
            return ["type": "text", "text": .string("<file name=\"\(name)\">\n\(data)\n</file>")]
        }
    }
}

public struct SkillUse: Codable, Hashable, Sendable {
    public var skill: String
    public var versionId: String
    public init(skill: String, versionId: String) { self.skill = skill; self.versionId = versionId }
}

/// One bot turn, stored exactly as sent and received so the history replays byte-for-byte.
public struct BotTurn: Codable, Hashable, Sendable {
    /// Messages appended before the bot replied (a user message with what others said, maybe a system note).
    public var context: [JSONValue]
    /// The bot's reply messages: assistant, then (for tool use) user tool_results and assistant again.
    public var messages: [JSONValue]
    public var model: String
    public var stopReason: String?
    public var goalSeen: String?
    public var skillsUsed: [SkillUse]
    public var thinkingSummary: String
    public var inputTokens: Int
    public var outputTokens: Int
    public var cacheReadTokens: Int

    public init(context: [JSONValue], messages: [JSONValue] = [], model: String, stopReason: String? = nil, goalSeen: String? = nil,
                skillsUsed: [SkillUse] = [], thinkingSummary: String = "", inputTokens: Int = 0, outputTokens: Int = 0, cacheReadTokens: Int = 0) {
        self.context = context
        self.messages = messages
        self.model = model
        self.stopReason = stopReason
        self.goalSeen = goalSeen
        self.skillsUsed = skillsUsed
        self.thinkingSummary = thinkingSummary
        self.inputTokens = inputTokens
        self.outputTokens = outputTokens
        self.cacheReadTokens = cacheReadTokens
    }

    /// Text the user sees: the text blocks of the final assistant message(s).
    public var displayText: String {
        messages.filter { $0["role"]?.string == "assistant" }
            .flatMap { $0["content"]?.array ?? [] }
            .compactMap { $0.type == "text" ? $0["text"]?.string : nil }
            .joined()
    }

    public var citations: [Citation] {
        var out: [Citation] = []
        for m in messages where m["role"]?.string == "assistant" {
            for b in m["content"]?.array ?? [] {
                for c in b["citations"]?.array ?? [] {
                    if let url = c["url"]?.string { out.append(Citation(url: url, title: c["title"]?.string ?? url)) }
                }
            }
        }
        var seen = Set<String>()
        return out.filter { seen.insert($0.url).inserted }
    }
}

public struct Citation: Codable, Hashable, Sendable {
    public var url: String
    public var title: String
}

/// Everything that appears in a chat thread.
public struct ThreadEntry: Codable, Hashable, Identifiable, Sendable {
    public enum Kind: String, Codable, Sendable {
        case user       // the user's message
        case bot        // a bot's reply (turn != nil for fast-lane replies)
        case handoff    // botId hands work to toBotId
        case goal       // goal locked/changed
        case note       // system/status notes, cloud results
    }

    public var id: String
    public var kind: Kind
    public var botId: String?
    public var toBotId: String?
    public var text: String
    public var attachments: [Attachment]
    public var turn: BotTurn?
    public var createdAt: Date
    /// A background run this entry is about (tap to open it).
    public var runId: String?

    public init(id: String = UUID().uuidString.lowercased(), kind: Kind, botId: String? = nil, toBotId: String? = nil, text: String,
                attachments: [Attachment] = [], turn: BotTurn? = nil, createdAt: Date = Date(), runId: String? = nil) {
        self.id = id
        self.kind = kind
        self.botId = botId
        self.toBotId = toBotId
        self.text = text
        self.attachments = attachments
        self.turn = turn
        self.createdAt = createdAt
        self.runId = runId
    }
}

public struct Page: Codable, Hashable, Identifiable, Sendable {
    public var id: String
    public var chatId: String
    public var title: String
    public var markdown: String
    public var updatedBy: String
    public var updatedAt: Date

    public init(id: String = UUID().uuidString.lowercased(), chatId: String, title: String, markdown: String, updatedBy: String, updatedAt: Date = Date()) {
        self.id = id
        self.chatId = chatId
        self.title = title
        self.markdown = markdown
        self.updatedBy = updatedBy
        self.updatedAt = updatedAt
    }
}

/// Learned knowledge served by the backend for the fast lane.
public struct Digest: Codable, Hashable, Sendable {
    public struct Memory: Codable, Hashable, Sendable {
        public var store: String
        public var path: String
        public var content: String
    }
    public var skillsIndex: String
    public var memories: [Memory]
    public init(skillsIndex: String = "", memories: [Memory] = []) {
        self.skillsIndex = skillsIndex
        self.memories = memories
    }
}
