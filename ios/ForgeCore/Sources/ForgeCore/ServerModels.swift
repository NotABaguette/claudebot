import Foundation

// The server's own records, as its HTTP API and event streams send them (the same shapes the web app reads,
// server/web/src/types.ts). Decoding is lenient: a field the server leaves out takes its default, and an event or
// kind this app doesn't know is skipped, never an error.

extension KeyedDecodingContainer {
    /// The value, or `fallback` when it is missing, null or of another type.
    func soft<T: Decodable>(_ key: Key, _ fallback: T) -> T { ((try? decodeIfPresent(T.self, forKey: key)) ?? nil) ?? fallback }
    func soft<T: Decodable>(_ key: Key) -> T? { (try? decodeIfPresent(T.self, forKey: key)) ?? nil }
    /// A flag the server sends as true/false or as 0/1.
    func flag(_ key: Key, _ fallback: Bool = false) -> Bool {
        if let b: Bool = soft(key) { return b }
        if let n: Int = soft(key) { return n != 0 }
        return fallback
    }
}

// MARK: - Chats

/// Whose turn it is in a chat: the turn running now and the ones waiting.
public struct LaneStatus: Codable, Hashable, Sendable {
    public var running: String?
    public var queued: [String]
    public init(running: String? = nil, queued: [String] = []) { self.running = running; self.queued = queued }
    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        running = c.soft(.running)
        queued = c.soft(.queued, [])
    }
}

/// A team's layout: how its work is split, checked, written down and scheduled (made by the team architect).
public struct TeamLayout: Codable, Hashable, Sendable {
    public struct Step: Codable, Hashable, Sendable {
        public var who: String, does: String, then: String
        public init(who: String, does: String, then: String) { self.who = who; self.does = does; self.then = then }
        public init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            who = c.soft(.who, ""); does = c.soft(.does, ""); then = c.soft(.then, "")
        }
    }
    public struct Check: Codable, Hashable, Sendable {
        public var what: String, by: String, when: String
        public init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            what = c.soft(.what, ""); by = c.soft(.by, ""); when = c.soft(.when, "")
        }
    }
    public struct StateFile: Codable, Hashable, Sendable {
        public var path: String, purpose: String, owner: String?, startsAs: String
        public init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            path = c.soft(.path, ""); purpose = c.soft(.purpose, ""); owner = c.soft(.owner); startsAs = c.soft(.startsAs, "")
        }
    }
    public struct Schedule: Codable, Hashable, Sendable {
        public var title: String, cron: String, task: String
        public init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            title = c.soft(.title, ""); cron = c.soft(.cron, ""); task = c.soft(.task, "")
        }
    }
    public struct Risk: Codable, Hashable, Sendable {
        public var risk: String, guard_: String
        enum CodingKeys: String, CodingKey { case risk, guard_ = "guard" }
        public init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            risk = c.soft(.risk, ""); guard_ = c.soft(.guard_, "")
        }
    }
    public struct Alternative: Codable, Hashable, Sendable {
        public var option: String, tradeoff: String
        public init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            option = c.soft(.option, ""); tradeoff = c.soft(.tradeoff, "")
        }
    }
    public var shape: String
    public var shapeName: String
    public var why: String
    public var flow: [Step]
    public var checks: [Check]
    public var state: [StateFile]
    /// off | 30m | 1h | 4h
    public var heartbeat: String
    public var heartbeatWhy: String
    public var schedules: [Schedule]
    public var risks: [Risk]
    public var alternatives: [Alternative]
    /// light | moderate | heavy
    public var cost: String
    public var costWhy: String

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        shape = c.soft(.shape, ""); shapeName = c.soft(.shapeName, ""); why = c.soft(.why, "")
        flow = c.soft(.flow, []); checks = c.soft(.checks, []); state = c.soft(.state, [])
        heartbeat = c.soft(.heartbeat, "off"); heartbeatWhy = c.soft(.heartbeatWhy, "")
        schedules = c.soft(.schedules, []); risks = c.soft(.risks, []); alternatives = c.soft(.alternatives, [])
        cost = c.soft(.cost, "light"); costWhy = c.soft(.costWhy, "")
    }
}

/// A chat as the server keeps it: a team (several bots) or a solo chat (one).
public struct Chat: Codable, Hashable, Identifiable, Sendable {
    public struct Last: Codable, Hashable, Sendable {
        public var text: String
        public var at: String
        public var botId: String?
        public init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            text = c.soft(.text, ""); at = c.soft(.at, ""); botId = c.soft(.botId)
        }
    }
    public var id: String
    public var title: String
    public var botIds: [String]
    public var leadId: String?
    public var goal: String?
    public var repo: ChatInfo.Repo?
    public var layout: TeamLayout?
    /// false: bots are not given a turn when background work they started ends.
    public var wake: Bool?
    /// Who answers a message that names nobody: "all" (the default) or "lead".
    public var talk: String?
    /// YOLO mode: nothing waits for approval and the bots don't stop to ask.
    public var yolo: Bool?
    public var updatedAt: String?
    public var last: Last?
    public var telegram: Bool?
    public var busy: Bool?
    /// Only from GET /chats/:id.
    public var status: LaneStatus?

    public var isTeam: Bool { botIds.count > 1 }
    public var effectiveLeadId: String? { leadId ?? botIds.first }
    public var yoloOn: Bool { yolo == true }
    public var wakeOn: Bool { wake != false }
    public var talkMode: String { talk ?? "all" }

    public init(id: String, title: String, botIds: [String], leadId: String? = nil, goal: String? = nil) {
        self.id = id; self.title = title; self.botIds = botIds; self.leadId = leadId; self.goal = goal
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        title = c.soft(.title, "Chat")
        botIds = c.soft(.botIds, [])
        leadId = c.soft(.leadId); goal = c.soft(.goal); repo = c.soft(.repo); layout = c.soft(.layout)
        wake = c.soft(.wake); talk = c.soft(.talk); yolo = c.soft(.yolo); updatedAt = c.soft(.updatedAt)
        last = c.soft(.last); telegram = c.soft(.telegram); busy = c.soft(.busy); status = c.soft(.status)
    }
}

// MARK: - The thread

public struct PublicStep: Codable, Hashable, Sendable {
    /// "$ command" for a command, otherwise the tool's name.
    public var label: String
    public var exit: Int?
    public init(label: String, exit: Int? = nil) { self.label = label; self.exit = exit }
    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        label = c.soft(.label, ""); exit = c.soft(.exit)
    }
}

public struct PublicAttachment: Codable, Hashable, Sendable {
    /// image | pdf | text
    public var type: String
    public var mediaType: String
    public var name: String
    public var bytes: Int
    public init(type: String, mediaType: String, name: String, bytes: Int) { self.type = type; self.mediaType = mediaType; self.name = name; self.bytes = bytes }
    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        type = c.soft(.type, "text"); mediaType = c.soft(.mediaType, ""); name = c.soft(.name, "file"); bytes = c.soft(.bytes, 0)
    }
}

/// The question a reply ended on, with the answers you can tap.
public struct AskUser: Codable, Hashable, Sendable {
    public var question: String
    public var options: [String]
    public var other: Bool
    public init(question: String, options: [String], other: Bool) { self.question = question; self.options = options; self.other = other }
    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        question = c.soft(.question, ""); options = c.soft(.options, []); other = c.flag(.other, true)
    }
}

/// One entry of a chat's thread.
public struct Entry: Codable, Hashable, Identifiable, Sendable {
    public var seq: Int?
    public var id: String
    /// user | bot | handoff | goal | note
    public var kind: String
    public var botId: String?
    public var toBotId: String?
    public var text: String
    public var runId: String?
    public var at: String
    public var canRate: Bool
    public var steps: [PublicStep]?
    public var attachments: [PublicAttachment]?
    /// A reply given when the bot's background work ended, not in answer to a message.
    public var wake: Bool?
    /// A wake the bot had nothing to add to: never shown.
    public var silent: Bool?
    /// A finished background run's report, shown under its note.
    public var report: String?
    public var ask: AskUser?

    public init(id: String, kind: String, botId: String? = nil, toBotId: String? = nil, text: String, runId: String? = nil, at: String,
                canRate: Bool = false, steps: [PublicStep]? = nil, attachments: [PublicAttachment]? = nil, seq: Int? = nil) {
        self.id = id; self.kind = kind; self.botId = botId; self.toBotId = toBotId; self.text = text; self.runId = runId; self.at = at
        self.canRate = canRate; self.steps = steps; self.attachments = attachments; self.seq = seq
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        seq = c.soft(.seq); kind = c.soft(.kind, "note"); botId = c.soft(.botId); toBotId = c.soft(.toBotId)
        text = c.soft(.text, ""); runId = c.soft(.runId); at = c.soft(.at, ""); canRate = c.flag(.canRate)
        steps = c.soft(.steps); attachments = c.soft(.attachments)
        wake = c.soft(.wake); silent = c.soft(.silent); report = c.soft(.report); ask = c.soft(.ask)
    }

    public var isWake: Bool { wake == true }
    public var isSilent: Bool { silent == true }
}

/// Who a live turn belongs to.
public struct BotTag: Codable, Hashable, Sendable {
    public var id: String
    public var name: String
    public var emoji: String
    public init(id: String, name: String, emoji: String) { self.id = id; self.name = name; self.emoji = emoji }
    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = c.soft(.id, ""); name = c.soft(.name, "Bot"); emoji = c.soft(.emoji, "🤖")
    }
}

/// A page of the thread: GET /chats/:id/thread.
public struct ThreadPage: Decodable, Sendable {
    public var entries: [Entry]
    public var hasMore: Bool
    public var status: LaneStatus
    enum CodingKeys: String, CodingKey { case entries, hasMore, status }
    public init(entries: [Entry], hasMore: Bool, status: LaneStatus = LaneStatus()) { self.entries = entries; self.hasMore = hasMore; self.status = status }
    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        entries = c.soft(.entries, []); hasMore = c.flag(.hasMore); status = c.soft(.status, LaneStatus())
    }
}

/// What POST /chats/:id/messages answers.
public struct SentMessage: Decodable, Sendable {
    public var turnId: String?
    public var entryId: String?
    public var position: Int?
    public var duplicate: Bool?
}

// MARK: - Live events

/// What happens inside one bot's turn.
public enum LaneEvent: Sendable, Equatable {
    case turnStarted(entry: Entry, bot: BotTag, quiet: Bool)
    case turnFinished(entry: Entry, bot: BotTag)
    case added(Entry)
    case text(entryId: String, text: String)
    case command(entryId: String, command: String)
    case commandOutput(entryId: String, data: String)
    case commandDone(entryId: String, exitCode: Int?)
    case approval(entryId: String, id: String, command: String, reason: String)
    case tool(entryId: String, name: String)
    case unknown(String)
}

/// One event of a chat's stream (GET /chats/:id/events), or of all chats (GET /events, with `chatId`).
public enum HubEvent: Sendable, Equatable {
    case hello(epoch: String, status: LaneStatus?)
    case resync
    case queued(turnId: String, user: Entry, origin: String, position: Int)
    case started(turnId: String, wake: Bool)
    case lane(turnId: String, event: LaneEvent)
    case done(turnId: String, added: [Entry], aborted: Bool, error: String?, wake: Bool)
    case added(Entry)
    case feed(kind: String, data: JSONValue)
    case cleared
    case rewound(fromSeq: Int)
    case deleted
    case unknown(String)

    /// The type name, for the all-chats stream's bookkeeping.
    public var type: String {
        switch self {
        case .hello: "hello"
        case .resync: "resync"
        case .queued: "queued"
        case .started: "started"
        case .lane: "lane"
        case .done: "done"
        case .added: "added"
        case .feed: "feed"
        case .cleared: "cleared"
        case .rewound: "rewound"
        case .deleted: "deleted"
        case .unknown(let t): t
        }
    }
}

extension LaneEvent {
    public init(json v: JSONValue) {
        let entryId = v["entryId"]?.string ?? ""
        switch v["type"]?.string ?? "" {
        case "turn_started":
            guard let e: Entry = ServerJSON.decode(v["entry"]), let b: BotTag = ServerJSON.decode(v["bot"]) else { self = .unknown("turn_started"); return }
            self = .turnStarted(entry: e, bot: b, quiet: v["quiet"]?.bool ?? false)
        case "turn_finished":
            guard let e: Entry = ServerJSON.decode(v["entry"]), let b: BotTag = ServerJSON.decode(v["bot"]) else { self = .unknown("turn_finished"); return }
            self = .turnFinished(entry: e, bot: b)
        case "added":
            guard let e: Entry = ServerJSON.decode(v["entry"]) else { self = .unknown("added"); return }
            self = .added(e)
        case "text": self = .text(entryId: entryId, text: v["text"]?.string ?? "")
        case "command": self = .command(entryId: entryId, command: v["command"]?.string ?? "")
        case "command_output": self = .commandOutput(entryId: entryId, data: v["data"]?.string ?? "")
        case "command_done": self = .commandDone(entryId: entryId, exitCode: v["exitCode"]?.int)
        case "approval":
            self = .approval(entryId: entryId, id: v["id"]?.string ?? "", command: v["command"]?.string ?? "", reason: v["reason"]?.string ?? "")
        case "tool": self = .tool(entryId: entryId, name: v["name"]?.string ?? "")
        case let t: self = .unknown(t)
        }
    }
}

extension HubEvent {
    public init(json v: JSONValue) {
        switch v["type"]?.string ?? "" {
        case "hello": self = .hello(epoch: v["epoch"]?.string ?? "", status: ServerJSON.decode(v["status"]))
        case "resync": self = .resync
        case "queued":
            guard let user: Entry = ServerJSON.decode(v["user"]) else { self = .unknown("queued"); return }
            self = .queued(turnId: v["turnId"]?.string ?? "", user: user, origin: v["origin"]?.string ?? "", position: v["position"]?.int ?? 0)
        case "started": self = .started(turnId: v["turnId"]?.string ?? "", wake: v["wake"]?.bool ?? false)
        case "lane": self = .lane(turnId: v["turnId"]?.string ?? "", event: LaneEvent(json: v["event"] ?? .null))
        case "done":
            let added = (v["added"]?.array ?? []).compactMap { ServerJSON.decode($0) as Entry? }
            self = .done(turnId: v["turnId"]?.string ?? "", added: added, aborted: v["aborted"]?.bool ?? false, error: v["error"]?.string, wake: v["wake"]?.bool ?? false)
        case "added":
            guard let e: Entry = ServerJSON.decode(v["entry"]) else { self = .unknown("added"); return }
            self = .added(e)
        case "feed": self = .feed(kind: v["kind"]?.string ?? "", data: v["data"] ?? .null)
        case "cleared": self = .cleared
        case "rewound": self = .rewound(fromSeq: v["fromSeq"]?.int ?? 0)
        case "deleted": self = .deleted
        case let t: self = .unknown(t)
        }
    }
}

/// Decoding the server's JSON: camelCase as sent, with the snake_case rows of older routes (chat_id) accepted too.
public enum ServerJSON {
    public static let decoder: JSONDecoder = {
        let d = JSONDecoder()
        d.keyDecodingStrategy = .convertFromSnakeCase
        return d
    }()

    public static func decode<T: Decodable>(_ v: JSONValue?) -> T? {
        guard let v, v != .null, let data = try? JSONEncoder().encode(v) else { return nil }
        return try? decoder.decode(T.self, from: data)
    }

    public static func decode<T: Decodable>(_ data: Data, as: T.Type = T.self) throws -> T { try decoder.decode(T.self, from: data) }
}

// MARK: - Open work

/// One item of a chat's open work: what the team still owes you.
public struct Todo: Codable, Hashable, Identifiable, Sendable {
    public var n: Int
    public var title: String
    /// open | waiting | done | dropped
    public var status: String
    public var owner: String?
    public var runId: String?
    public var note: String?
    /// bot | user | auto
    public var createdBy: String
    /// Where the run working on it stands, while it is going.
    public var runStatus: String?
    /// The task board: queued | in_progress | for_review | done | canceled (older servers send none).
    public var stage: String?
    /// The task's markdown body; line 1 is its status (`statusLine`). nil for a plain to-do item.
    public var body: String?
    public var statusLine: String?
    /// A queued task: the outside event that will wake it.
    public var wake: String?
    /// A task in review: the decision it waits on.
    public var question: TaskQuestion?
    public var id: Int { n }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        n = c.soft(.n, 0); title = c.soft(.title, ""); status = c.soft(.status, "open"); owner = c.soft(.owner)
        runId = c.soft(.runId); note = c.soft(.note); createdBy = c.soft(.createdBy, "bot"); runStatus = c.soft(.runStatus)
        stage = c.soft(.stage); body = c.soft(.body); statusLine = c.soft(.statusLine); wake = c.soft(.wake); question = c.soft(.question)
    }

    /// A task on the board (it has a body and a stage), rather than a plain to-do item.
    public var isTask: Bool { body != nil && stage != nil }

    /// Waiting on you: the item itself, or its run needs your approval.
    public var waitingOnYou: Bool { status == "waiting" || runStatus == "waiting" }
}

/// The multiple-choice question a task in review waits on; `recommended` is the index of the suggested option.
public struct TaskQuestion: Codable, Hashable, Sendable {
    public var question: String
    public var options: [String]
    public var recommended: Int
}
