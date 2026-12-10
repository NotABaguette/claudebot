import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

// The team architect (server/src/architect.ts; the web app's architect.ts and screens/Builder.tsx): a conversation
// that ends in a team design, layout first. POST /architect answers one step of it (questions, or a design);
// POST /architect/apply saves a design you may have edited. Nothing is stored on the server until then: the whole
// conversation is kept here and sent back each time.

fileprivate extension String {
    var architectTidy: String { trimmingCharacters(in: .whitespacesAndNewlines) }
}

// MARK: - What the architect writes

/// A question the architect asks before designing, because the answer would change the layout.
public struct ArchitectQuestion: Codable, Hashable, Sendable, Identifiable {
    public var id: String
    public var question: String
    /// What in the design depends on the answer.
    public var why: String
    /// Two to four answers to pick from.
    public var options: [String]

    public init(id: String, question: String, why: String = "", options: [String] = []) {
        self.id = id; self.question = question; self.why = why; self.options = options
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = c.soft(.id, ""); question = c.soft(.question, ""); why = c.soft(.why, ""); options = c.soft(.options, [])
    }
}

/// The number a team can tell it has reached its goal by.
public struct ArchitectMetric: Codable, Hashable, Sendable {
    public var name: String
    public var unit: String
    public var target: Double?
    /// higher | lower
    public var direction: String

    enum CodingKeys: String, CodingKey { case name, unit, target, direction }

    public init(name: String, unit: String = "", target: Double? = nil, direction: String = "higher") {
        self.name = name; self.unit = unit; self.target = target; self.direction = direction
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        name = c.soft(.name, ""); unit = c.soft(.unit, ""); target = c.soft(.target); direction = c.soft(.direction, "higher")
    }

    public func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encode(name, forKey: .name)
        try c.encode(unit, forKey: .unit)
        try c.encode(target, forKey: .target)
        try c.encode(direction, forKey: .direction)
    }
}

/// One member of a designed team: one of your bots (`existingId`), possibly retuned in a redesign, or a new one.
/// `key` is this app's handle on it while you edit (the web app's DraftMember key): the bot's id, or `draft_<hex>`.
public struct ArchitectMember: Codable, Hashable, Sendable, Identifiable {
    public var key: String
    public var existingId: String?
    public var name: String
    public var emoji: String
    public var role: String
    public var instructions: String
    public var mode: Mode
    public var webSearch: Bool
    public var machine: CommandPolicy
    /// Why the layout needs this member.
    public var why: String
    public var lead: Bool
    /// The context this member holds that the others don't.
    public var owns: String
    /// For one of your bots in a redesign: the settings the architect would change
    /// (instructions, mode, webSearch, machine).
    public var changes: [String]?

    public var id: String { key }
    /// The id its colour and avatar go by.
    public var avatarId: String { existingId ?? key }
    public var isExisting: Bool { existingId != nil }
    /// The architect would change this bot of yours.
    public var isChanged: Bool { !(changes ?? []).isEmpty }
    /// What would change, in words: "instructions, thinking".
    public var changeNames: String { (changes ?? []).map(ArchitectText.changeName).joined(separator: ", ") }

    enum CodingKeys: String, CodingKey { case key, existingId, name, emoji, role, instructions, mode, webSearch, machine, why, lead, owns, changes }

    public init(key: String, existingId: String? = nil, name: String = "", emoji: String = "🤖", role: String = "", instructions: String = "",
                mode: Mode = .build, webSearch: Bool = true, machine: CommandPolicy = .askRisky, why: String = "", lead: Bool = false,
                owns: String = "", changes: [String]? = nil) {
        self.key = key; self.existingId = existingId; self.name = name; self.emoji = emoji; self.role = role; self.instructions = instructions
        self.mode = mode; self.webSearch = webSearch; self.machine = machine; self.why = why; self.lead = lead; self.owns = owns; self.changes = changes
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        existingId = c.soft(.existingId)
        key = c.soft(.key) ?? existingId ?? Format.newId("draft")
        name = c.soft(.name, ""); emoji = c.soft(.emoji, "🤖"); role = c.soft(.role, ""); instructions = c.soft(.instructions, "")
        mode = c.soft(.mode, Mode.build); webSearch = c.flag(.webSearch); machine = c.soft(.machine, CommandPolicy.askRisky)
        why = c.soft(.why, ""); lead = c.flag(.lead); owns = c.soft(.owns, ""); changes = c.soft(.changes)
    }

    public func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encode(key, forKey: .key)
        try c.encode(existingId, forKey: .existingId) // null for a new bot, as the web app sends it
        try c.encode(name, forKey: .name)
        try c.encode(emoji, forKey: .emoji)
        try c.encode(role, forKey: .role)
        try c.encode(instructions, forKey: .instructions)
        try c.encode(mode, forKey: .mode)
        try c.encode(webSearch, forKey: .webSearch)
        try c.encode(machine, forKey: .machine)
        try c.encode(why, forKey: .why)
        try c.encode(lead, forKey: .lead)
        try c.encode(owns, forKey: .owns)
        try c.encodeIfPresent(changes, forKey: .changes)
    }
}

/// A team the architect designed: its layout first, then who is on it.
public struct ArchitectDesign: Codable, Hashable, Sendable {
    /// At most this many bots on a team.
    public static let maxMembers = 5

    public var title: String
    public var goal: String
    public var summary: String
    /// A first message you could send to get the team started.
    public var kickoff: String
    public var layout: TeamLayout
    /// The working agreement every member reads (charter.md), Markdown.
    public var charter: String
    public var metric: ArchitectMetric?
    public var members: [ArchitectMember]

    enum CodingKeys: String, CodingKey { case title, goal, summary, kickoff, layout, charter, metric, members }

    /// A layout with nothing in it.
    public static var emptyLayout: TeamLayout {
        // TeamLayout reads every field leniently, so an empty object is a valid (empty) layout
        try! JSONDecoder().decode(TeamLayout.self, from: Data("{}".utf8))
    }

    public init(title: String = "", goal: String = "", summary: String = "", kickoff: String = "", layout: TeamLayout = ArchitectDesign.emptyLayout,
                charter: String = "", metric: ArchitectMetric? = nil, members: [ArchitectMember] = []) {
        self.title = title; self.goal = goal; self.summary = summary; self.kickoff = kickoff; self.layout = layout
        self.charter = charter; self.metric = metric; self.members = members
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        title = c.soft(.title, ""); goal = c.soft(.goal, ""); summary = c.soft(.summary, ""); kickoff = c.soft(.kickoff, "")
        layout = c.soft(.layout) ?? Self.emptyLayout
        charter = c.soft(.charter, ""); metric = c.soft(.metric); members = c.soft(.members, [])
    }

    public func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encode(title, forKey: .title)
        try c.encode(goal, forKey: .goal)
        try c.encode(summary, forKey: .summary)
        try c.encode(kickoff, forKey: .kickoff)
        try c.encode(layout, forKey: .layout)
        try c.encode(charter, forKey: .charter)
        try c.encode(metric, forKey: .metric)
        try c.encode(members, forKey: .members)
    }

    // MARK: reading it

    /// How many members are bots you already have.
    public var reused: Int { members.filter(\.isExisting).count }

    /// "One researcher, one checker · 2 bots (1 yours, 1 new)"
    public var subtitle: String {
        let n = members.count
        return "\(layout.shapeName) · \(n) bot\(n == 1 ? "" : "s") (\(reused) yours, \(n - reused) new)"
    }

    /// The member a flow step names (case doesn't matter).
    public func member(named name: String) -> ArchitectMember? {
        let n = name.architectTidy.lowercased()
        return members.first { $0.name.lowercased() == n }
    }

    /// There is something that would run without you: a goal to track, schedules or a check-in.
    public var hasExtras: Bool { metric != nil || !layout.schedules.isEmpty || layout.heartbeat != "off" }

    /// A new bot is missing its name or role ("Every new bot needs a name and a role.").
    public var newMemberIncomplete: Bool {
        members.contains { $0.existingId == nil && ($0.name.architectTidy.isEmpty || $0.role.architectTidy.isEmpty) }
    }

    /// There is room for another member.
    public var canAddMember: Bool { members.count < Self.maxMembers }

    /// Your bots that aren't on the team yet.
    public func available(from bots: [Bot]) -> [Bot] { bots.filter { b in !members.contains { $0.existingId == b.id } } }

    // MARK: editing it

    /// Changes one member.
    public mutating func updateMember(_ key: String, _ change: (inout ArchitectMember) -> Void) {
        guard let i = members.firstIndex(where: { $0.key == key }) else { return }
        change(&members[i])
    }

    /// Takes a member off; if that leaves no lead, the first one leads.
    public mutating func removeMember(_ key: String) {
        members.removeAll { $0.key == key }
        if !members.isEmpty && !members.contains(where: \.lead) { members[0].lead = true }
    }

    public mutating func makeLead(_ key: String) {
        for i in members.indices { members[i].lead = members[i].key == key }
    }

    /// Adds a blank new bot (leading if the team was empty) and returns its key.
    @discardableResult
    public mutating func addNewMember() -> String? {
        guard canAddMember else { return nil }
        let key = Format.newId("draft")
        members.append(ArchitectMember(key: key, existingId: nil, name: "", emoji: "🤖", role: "", instructions: "", mode: .build, webSearch: true,
                                       machine: .askRisky, why: "Added by you.", lead: members.isEmpty, owns: ""))
        return key
    }

    /// Adds one of your bots as it is (leading if the team was empty).
    public mutating func addExisting(_ bot: Bot) {
        guard canAddMember, !members.contains(where: { $0.existingId == bot.id }) else { return }
        members.append(ArchitectMember(key: bot.id, existingId: bot.id, name: bot.name, emoji: bot.emoji.isEmpty ? "🤖" : bot.emoji, role: bot.role,
                                       instructions: bot.instructions, mode: bot.mode, webSearch: bot.webSearch, machine: bot.machinePolicy,
                                       why: "Added by you.", lead: members.isEmpty, owns: ""))
    }

    /// The design as you edit it: every member keyed by its bot's id, or a new draft key (the web app's toDraft).
    public func asDraft() -> ArchitectDesign {
        var d = self
        d.members = members.map { m in
            var m = m
            m.key = m.existingId ?? Format.newId("draft")
            return m
        }
        return d
    }
}

/// One step of the conversation: the architect's questions, or its design.
public struct ArchitectStep: Codable, Hashable, Sendable {
    /// questions | design
    public var kind: String
    /// A line or two to you: why it is asking, or what this design does or changed and what it traded.
    public var note: String
    public var questions: [ArchitectQuestion]
    public var design: ArchitectDesign?

    enum CodingKeys: String, CodingKey { case kind, note, questions, design }

    /// A design to show (the server never sends kind "design" without one).
    public var isDesign: Bool { kind == "design" && design != nil }

    public init(kind: String, note: String = "", questions: [ArchitectQuestion] = [], design: ArchitectDesign? = nil) {
        self.kind = kind; self.note = note; self.questions = questions; self.design = design
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        kind = c.soft(.kind, "questions"); note = c.soft(.note, ""); questions = c.soft(.questions, []); design = c.soft(.design)
    }

    public func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encode(kind, forKey: .kind)
        try c.encode(note, forKey: .note)
        try c.encode(questions, forKey: .questions)
        try c.encode(design, forKey: .design)
    }
}

/// What you said back to a step: answers to its questions, or a change you want in your own words.
public struct ArchitectSaid: Hashable, Sendable {
    public var answers: [String: String]?
    public var message: String?
    public init(answers: [String: String]? = nil, message: String? = nil) { self.answers = answers; self.message = message }
    public static func answers(_ a: [String: String]) -> ArchitectSaid { ArchitectSaid(answers: a) }
    public static func message(_ m: String) -> ArchitectSaid { ArchitectSaid(message: m) }
}

/// One finished exchange: what the architect said, and what you said back.
public struct ArchitectTurn: Codable, Hashable, Sendable {
    public var step: ArchitectStep
    public var answers: [String: String]?
    public var message: String?

    public init(step: ArchitectStep, answers: [String: String]? = nil, message: String? = nil) {
        self.step = step; self.answers = answers; self.message = message
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        step = c.soft(.step) ?? ArchitectStep(kind: "questions")
        answers = c.soft(.answers); message = c.soft(.message)
    }
}

/// The extras that cost money each time they run: all off until you tick them.
public struct ArchitectEnable: Codable, Hashable, Sendable {
    /// Track the metric as a standing goal.
    public var metric: Bool
    /// The check-in on a clock.
    public var heartbeat: Bool
    /// Which of `layout.schedules` to create, by index.
    public var schedules: [Int]

    public init(metric: Bool = false, heartbeat: Bool = false, schedules: [Int] = []) {
        self.metric = metric; self.heartbeat = heartbeat; self.schedules = schedules
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        metric = c.flag(.metric); heartbeat = c.flag(.heartbeat); schedules = c.soft(.schedules, [])
    }

    public func has(schedule i: Int) -> Bool { schedules.contains(i) }

    public mutating func toggle(schedule i: Int) {
        if schedules.contains(i) { schedules.removeAll { $0 == i } } else { schedules.append(i) }
    }
}

// MARK: - Requests and answers

/// POST /architect
public struct ArchitectRequest: Encodable, Hashable, Sendable {
    public var need: String
    public var goal: String?
    /// Redesign this team instead of designing a new one.
    public var chatId: String?
    /// The conversation so far.
    public var turns: [ArchitectTurn]
    /// Skip questions: design from what is known.
    public var designNow: Bool?

    public init(need: String, goal: String? = nil, chatId: String? = nil, turns: [ArchitectTurn] = [], designNow: Bool? = nil) {
        self.need = need; self.goal = goal; self.chatId = chatId; self.turns = turns; self.designNow = designNow
    }
}

/// POST /architect/apply
public struct ArchitectApplyRequest: Encodable, Hashable, Sendable {
    /// Redesign this team in place; a new team otherwise.
    public var chatId: String?
    public var design: ArchitectDesign
    public var enable: ArchitectEnable
    public var timezone: String

    public init(chatId: String?, design: ArchitectDesign, enable: ArchitectEnable, timezone: String) {
        self.chatId = chatId; self.design = design; self.enable = enable; self.timezone = timezone
    }
}

/// What applying a design did.
public struct ArchitectApplied: Decodable, Hashable, Sendable {
    public var chatId: String
    public var botIds: [String]
    public var created: [String]
    public var updated: [String]
    /// Files written to the team's memory.
    public var seeded: [String]
    public var goalId: String?
    public var schedules: [String]
    public var heartbeat: Bool

    enum CodingKeys: String, CodingKey { case chatId, botIds, created, updated, seeded, goalId, schedules, heartbeat }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        chatId = try c.decode(String.self, forKey: .chatId)
        botIds = c.soft(.botIds, []); created = c.soft(.created, []); updated = c.soft(.updated, []); seeded = c.soft(.seeded, [])
        goalId = c.soft(.goalId); schedules = c.soft(.schedules, []); heartbeat = c.flag(.heartbeat)
    }
}

extension BackendClient {
    /// One step of the conversation with the team architect: its questions, or a design. A careful design takes a
    /// minute or two (409 when the server has no model key yet).
    public func architect(need: String, goal: String? = nil, chatId: String? = nil, turns: [ArchitectTurn] = [], designNow: Bool? = nil) async throws -> ArchitectStep {
        let body = ArchitectRequest(need: need, goal: goal, chatId: chatId, turns: turns, designNow: designNow)
        var r = request("POST", "architect", body: try Self.encoder.encode(body))
        r.timeoutInterval = 900
        let (data, resp) = try await session.data(for: r)
        try Self.check(data, resp)
        return try Self.decoder.decode(ArchitectStep.self, from: data)
    }

    /// Saves a design: the bots, the chat with its layout, the working agreement and starting files in the team's
    /// memory, and the goal, schedules and check-in you ticked. With `chatId` the team is redesigned in place.
    public func applyArchitect(chatId: String?, design: ArchitectDesign, enable: ArchitectEnable, timezone: String) async throws -> ArchitectApplied {
        try await send("POST", "architect/apply", json: ArchitectApplyRequest(chatId: chatId, design: design, enable: enable, timezone: timezone))
    }
}

// MARK: - The conversation, as this app keeps it

/// The conversation with the architect for one team (the web app's architect Session). It outlives the screen that
/// shows it; `thinking`, `since` and `error` are not saved.
public struct ArchitectSession: Codable, Hashable, Sendable {
    public enum Stage: String, Codable, Hashable, Sendable { case brief, questions, design }

    public var need: String
    public var goal: String
    public var stage: Stage
    /// A request is out; `since` is when it left.
    public var thinking: Bool
    public var since: Date?
    /// Every finished exchange so far, sent back whole each time.
    public var turns: [ArchitectTurn]
    /// What the architect said last: its questions, or the design as it wrote it.
    public var step: ArchitectStep?
    /// The design as you've edited it.
    public var design: ArchitectDesign?
    /// Your answers to the questions, by question id.
    public var answers: [String: String]
    public var enable: ArchitectEnable
    /// Send the design's first message once the team exists.
    public var kickoff: Bool
    public var error: String

    enum CodingKeys: String, CodingKey { case need, goal, stage, turns, step, design, answers, enable, kickoff }

    /// A fresh session, optionally keeping what you described.
    public init(need: String = "", goal: String = "") {
        self.need = need; self.goal = goal; stage = .brief; thinking = false; since = nil; turns = []; step = nil; design = nil
        answers = [:]; enable = ArchitectEnable(); kickoff = true; error = ""
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        need = c.soft(.need, ""); goal = c.soft(.goal, ""); stage = c.soft(.stage, Stage.brief)
        thinking = false; since = nil; error = ""
        turns = c.soft(.turns, []); step = c.soft(.step); design = c.soft(.design)
        answers = c.soft(.answers, [:]); enable = c.soft(.enable, ArchitectEnable()); kickoff = c.flag(.kickoff, true)
    }

    /// The questions on screen that have an answer.
    public var answeredCount: Int {
        (step?.questions ?? []).filter { !(answers[$0.id] ?? "").architectTidy.isEmpty }.count
    }

    /// The conversation to send for the next step. With nothing said it is the opening brief (no turns); otherwise
    /// the last step with what you said to it, and in the design stage the architect builds on the design as you
    /// edited it, not as it first wrote it.
    public func turns(after said: ArchitectSaid?) -> [ArchitectTurn] {
        guard let said, var last = step else { return [] }
        if stage == .design, let design { last.design = design }
        return turns + [ArchitectTurn(step: last, answers: said.answers, message: said.message)]
    }

    /// A request left.
    public mutating func begin(at date: Date = Date()) {
        thinking = true; since = date; error = ""
    }

    /// The architect answered: a design to look at, or questions.
    public mutating func receive(_ next: ArchitectStep, turns sent: [ArchitectTurn], redesign: Bool) {
        thinking = false
        turns = sent
        step = next
        answers = [:]
        if next.kind == "design", let d = next.design {
            stage = .design
            design = d.asDraft()
            enable = ArchitectEnable()
            kickoff = !redesign
        } else {
            stage = .questions
        }
    }

    /// The request failed.
    public mutating func failed(_ message: String) {
        thinking = false; error = message
    }
}

// MARK: - Words

/// The architect screen's wording that depends on the data.
public enum ArchitectText {
    /// What the architect is doing, one line every 9 seconds while you wait (it stays on the last).
    public static let thinkingLines = ["Reading what you need", "Tracing one piece of work from start to finish", "Deciding how to split it", "Placing the checks",
                                       "Deciding what the team writes down", "Choosing who is needed", "Writing the working agreement", "Weighing other layouts"]

    public static func thinkingLine(seconds: Int) -> String {
        thinkingLines[min(max(0, seconds) / 9, thinkingLines.count - 1)]
    }

    /// "1:05"
    public static func clock(seconds: Int) -> String {
        let s = max(0, seconds)
        return "\(s / 60):\(s % 60 < 10 ? "0" : "")\(s % 60)"
    }

    /// The cost pill: "Light to run", "Moderate to run", "Heavy to run".
    public static func cost(_ cost: String) -> String {
        switch cost {
        case "light": "Light to run"
        case "moderate": "Moderate to run"
        case "heavy": "Heavy to run"
        default: ""
        }
    }

    /// "every 30 minutes", "every hour", "every 4 hours".
    public static func heartbeat(_ every: String) -> String {
        switch every {
        case "30m": "every 30 minutes"
        case "1h": "every hour"
        case "4h": "every 4 hours"
        default: every
        }
    }

    /// A setting the architect would change, in words.
    public static func changeName(_ field: String) -> String {
        switch field {
        case "instructions": "instructions"
        case "mode": "thinking"
        case "webSearch": "web search"
        case "machine": "machine access"
        default: field
        }
    }

    /// A number as JavaScript prints it: 10, 2.5.
    public static func number(_ n: Double) -> String {
        if n.rounded() == n, abs(n) < 1e15 { return String(Int64(n)) }
        return String(n)
    }

    /// Under "Track a goal: …": the target, if there is one, and what tracking means.
    public static func metricDetail(_ m: ArchitectMetric) -> String {
        let target = m.target.map { "Target: \(m.direction == "lower" ? "at most" : "at least") \(number($0)) \(m.unit). " } ?? ""
        return "\(target)The team reports the number with evidence and reviews it weekly."
    }

    /// A schedule line in words, where it is one of the common shapes; the line itself otherwise.
    public static func cronInWords(_ cron: String) -> String {
        let f = cron.architectTidy.split(whereSeparator: { $0.isWhitespace }).map(String.init)
        guard f.count == 5 else { return cron }
        let (m, h, dom, mon, dow) = (f[0], f[1], f[2], f[3], f[4])
        guard mon == "*" else { return cron }
        if digits(m) && h == "*" && dom == "*" && dow == "*" { return "Every hour" }
        if digits(m), h.hasPrefix("*/"), digits(String(h.dropFirst(2))), dom == "*", dow == "*" { return "Every \(h.dropFirst(2)) hours" }
        guard digits(m), digits(h) else { return cron }
        let at = "\(pad2(h)):\(pad2(m))"
        let days = ["Sundays", "Mondays", "Tuesdays", "Wednesdays", "Thursdays", "Fridays", "Saturdays", "Sundays"]
        if dom == "*" && dow == "*" { return "Every day at \(at)" }
        if dom == "*" && dow == "1-5" { return "Weekdays at \(at)" }
        if dom == "*" {
            let parts = dow.split(separator: ",", omittingEmptySubsequences: false).map(String.init)
            if parts.allSatisfy({ $0.count == 1 && "01234567".contains($0) }) {
                return "\(parts.map { days[Int($0) ?? 0] }.joined(separator: " and ")) at \(at)"
            }
        }
        if digits(dom) && dow == "*" { return "Day \(dom) of each month at \(at)" }
        return cron
    }

    private static func digits(_ s: String) -> Bool { !s.isEmpty && s.allSatisfy { $0.isASCII && $0.isNumber } }
    private static func pad2(_ s: String) -> String { s.count >= 2 ? s : String(repeating: "0", count: 2 - s.count) + s }
}
