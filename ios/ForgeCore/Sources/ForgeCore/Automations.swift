import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

// A chat's automations, as the server's routes send them and the web app's Automations screen uses them: the
// heartbeat (GET/PUT /chats/:id/heartbeat and its HEARTBEAT.md checklist), schedules (/routines) and webhook
// triggers (/triggers).

// MARK: - Heartbeat

/// How often a chat's heartbeat checks in.
public enum HeartbeatEvery: String, Codable, Sendable, CaseIterable, Identifiable {
    case off
    case halfHour = "30m"
    case hour = "1h"
    case fourHours = "4h"
    public var id: String { rawValue }
    public var label: String {
        switch self {
        case .off: return "Off"
        case .halfHour: return "Every 30 minutes"
        case .hour: return "Every hour"
        case .fourHours: return "Every 4 hours"
        }
    }
    /// The web app's segment labels: Off, 30m, 1h, 4h.
    public var short: String { self == .off ? "Off" : rawValue }
}

/// A chat's heartbeat: its bots check in on a schedule, work through HEARTBEAT.md, and stay quiet when nothing needs doing.
public struct Heartbeat: Codable, Sendable, Equatable {
    public struct LastRun: Codable, Sendable, Equatable {
        public var id: String
        public var status: String
        public var at: String
        /// Nothing needed doing (the bot answered HEARTBEAT_OK).
        public var quiet: Bool

        enum CodingKeys: String, CodingKey { case id, status, at, quiet }

        public init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            id = c.soft(.id, "")
            status = c.soft(.status, "")
            at = c.soft(.at, "")
            quiet = c.flag(.quiet)
        }
    }
    public var every: HeartbeatEvery
    /// Local hours it may run: start inclusive, end exclusive. Nil: around the clock.
    public var activeStart: Int?
    public var activeEnd: Int?
    public var timezone: String?
    public var budgetUsd: Double?
    public var botId: String?
    /// The schedule that runs it (made by the heartbeat, hidden from the schedules list).
    public var routineId: String?
    /// Its next times (ISO).
    public var upcoming: [String]?
    public var lastRun: LastRun?
    /// Where the checklist lives on the team machine (/workspace/HEARTBEAT.md).
    public var file: String?

    enum CodingKeys: String, CodingKey { case every, activeStart, activeEnd, timezone, budgetUsd, botId, routineId, upcoming, lastRun, file }

    public init(every: HeartbeatEvery, activeStart: Int? = nil, activeEnd: Int? = nil, timezone: String? = TimeZone.current.identifier, budgetUsd: Double? = nil, botId: String? = nil) {
        self.every = every; self.activeStart = activeStart; self.activeEnd = activeEnd
        self.timezone = timezone; self.budgetUsd = budgetUsd; self.botId = botId
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        every = HeartbeatEvery(rawValue: c.soft(.every, "off")) ?? .off
        activeStart = c.soft(.activeStart)
        activeEnd = c.soft(.activeEnd)
        timezone = c.soft(.timezone)
        budgetUsd = c.soft(.budgetUsd)
        botId = c.soft(.botId)
        routineId = c.soft(.routineId)
        upcoming = c.soft(.upcoming)
        lastRun = c.soft(.lastRun)
        file = c.soft(.file)
    }

    /// The body of PUT /chats/:id/heartbeat, as the web app sends it: `every`, the active hours (null for around the
    /// clock) and the time zone. A budget or bot is sent only when set.
    public func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encode(every, forKey: .every)
        if let activeStart { try c.encode(activeStart, forKey: .activeStart) } else { try c.encodeNil(forKey: .activeStart) }
        if let activeEnd { try c.encode(activeEnd, forKey: .activeEnd) } else { try c.encodeNil(forKey: .activeEnd) }
        try c.encodeIfPresent(timezone, forKey: .timezone)
        try c.encodeIfPresent(budgetUsd, forKey: .budgetUsd)
        try c.encodeIfPresent(botId, forKey: .botId)
    }

    /// The web app's "Only 8:00–22:00" switch is on.
    public var daytimeOnly: Bool { activeStart != nil }

    /// What the web app sends for a change: these settings in your time zone, with `every` or the hours changed.
    public func change(every: HeartbeatEvery? = nil, daytimeOnly: Bool? = nil, timezone: String) -> Heartbeat {
        var h = Heartbeat(every: every ?? self.every, activeStart: activeStart, activeEnd: activeEnd, timezone: timezone)
        if let daytimeOnly {
            h.activeStart = daytimeOnly ? 8 : nil
            h.activeEnd = daytimeOnly ? 22 : nil
        }
        return h
    }

    /// "Next in 25m. Last: nothing needed 3h." (the line under the web app's heartbeat card), or "".
    public func statusLine(now: Date = Date()) -> String {
        var parts: [String] = []
        if let next = upcoming?.first, !next.isEmpty { parts.append("Next \(Format.ago(next, now: now)).") }
        if let r = lastRun { parts.append("Last: \(r.quiet ? "nothing needed" : r.status) \(Format.ago(r.at, now: now)).") }
        return parts.joined(separator: " ")
    }

    public var summary: String {
        guard every != .off else { return "Off" }
        var s = every.label
        if let a = activeStart, let b = activeEnd, a != b { s += String(format: ", %02d:00–%02d:00", a, b) }
        return s
    }
    public var lastLine: String? {
        guard let r = lastRun else { return nil }
        let when = BackendTime.short(r.at)
        if r.quiet { return "Last beat \(when): all clear" }
        switch r.status {
        case "done": return "Last beat \(when): reported in the chat"
        case "queued", "running", "waiting": return "Beat in progress"
        default: return "Last beat \(when): \(r.status)"
        }
    }
}

// MARK: - Schedules

/// A schedule as `GET /routines?chatId=` sends it: the routine row plus its next times. Made by you, by a bot for
/// itself, by the heartbeat or by a goal's review.
public struct ScheduleRow: Decodable, Sendable, Identifiable, Hashable {
    public var id: String
    public var chatId: String
    public var botId: String?
    public var soloBotId: String?
    public var name: String
    /// Five-field cron; "" for a one-off.
    public var cron: String
    public var timezone: String
    public var prompt: String
    public var budgetUsd: Double?
    public var isPaused: Bool
    public var lastFired: String?
    public var createdAt: String?
    /// A one-off time (ISO); the schedule is removed after it fires.
    public var runAt: String?
    /// "user", "agent" (a bot scheduled it for itself), "heartbeat" or "goal".
    public var createdBy: String
    /// Each run picks up the previous run's thread.
    public var continueThread: Bool
    public var lastRunId: String?
    public var sourceRunId: String?
    /// Its next times (ISO); empty while paused.
    public var upcoming: [String]

    enum CodingKeys: String, CodingKey {
        case id, chatId, botId, soloBotId, name, cron, timezone, prompt, budgetUsd, paused, lastFired, createdAt, runAt, createdBy, continueThread, lastRunId, sourceRunId, upcoming
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = c.soft(.id, "")
        chatId = c.soft(.chatId, "")
        botId = c.soft(.botId)
        soloBotId = c.soft(.soloBotId)
        name = c.soft(.name, "")
        cron = c.soft(.cron, "")
        timezone = c.soft(.timezone, "UTC")
        prompt = c.soft(.prompt, "")
        budgetUsd = c.soft(.budgetUsd)
        isPaused = c.flag(.paused)
        lastFired = c.soft(.lastFired)
        createdAt = c.soft(.createdAt)
        runAt = c.soft(.runAt)
        createdBy = c.soft(.createdBy, "user")
        continueThread = c.flag(.continueThread)
        lastRunId = c.soft(.lastRunId)
        sourceRunId = c.soft(.sourceRunId)
        upcoming = c.soft(.upcoming, [])
    }

    /// The heartbeat's own schedule: the web app leaves it out of the list.
    public var isHeartbeat: Bool { createdBy == "heartbeat" }
    public var madeByBot: Bool { createdBy == "agent" }
    /// "you", "a bot", or who made it ("goal").
    public var byText: String {
        switch createdBy {
        case "user": return "you"
        case "agent": return "a bot"
        default: return createdBy
        }
    }
    /// "next in 2h" while it isn't paused and has a next time, else nil.
    public func nextText(now: Date = Date()) -> String? {
        guard !isPaused, let next = upcoming.first, !next.isEmpty else { return nil }
        return "next \(Format.ago(next, now: now))"
    }
}

/// The cron presets of the web app's "New schedule" sheet.
public struct SchedulePreset: Hashable, Sendable, Identifiable {
    public let label: String
    public let cron: String
    public var id: String { cron }
    public static let all: [SchedulePreset] = [
        SchedulePreset(label: "Every morning (9:00)", cron: "0 9 * * *"),
        SchedulePreset(label: "Weekdays 9:00", cron: "0 9 * * 1-5"),
        SchedulePreset(label: "Every hour", cron: "0 * * * *"),
        SchedulePreset(label: "Mondays 9:00", cron: "0 9 * * 1"),
    ]
}

/// `POST /routines`, as the web app's "New schedule" sheet sends it.
public struct NewSchedule: Encodable, Sendable, Equatable {
    public var chatId: String
    public var name: String
    public var prompt: String
    public var cron: String
    public var timezone: String
    /// "Remember the previous run".
    public var continueThread: Bool
    public init(chatId: String, name: String, prompt: String, cron: String, timezone: String, continueThread: Bool = true) {
        self.chatId = chatId; self.name = name; self.prompt = prompt; self.cron = cron; self.timezone = timezone; self.continueThread = continueThread
    }
}

/// What `POST /routines` answers: the new schedule's id and its next times.
public struct ScheduleCreated: Decodable, Sendable, Equatable {
    public var id: String
    public var upcoming: [String]
    enum CodingKeys: String, CodingKey { case id, upcoming }
    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = c.soft(.id, "")
        upcoming = c.soft(.upcoming, [])
    }
}

// MARK: - Triggers

/// A webhook that starts a run in a chat (`GET /triggers`: every chat's, newest first).
public struct TriggerRow: Decodable, Sendable, Identifiable, Hashable {
    public var id: String
    public var chatId: String
    public var soloBotId: String?
    public var name: String
    /// "generic" (a key) or "github" (signed deliveries).
    public var kind: String
    public var prompt: String
    /// The events it starts on; nil for all.
    public var events: [String]?
    public var isEnabled: Bool
    public var budgetUsd: Double?
    public var ratePerHour: Int
    public var fired: Int
    public var lastFired: String?
    public var createdAt: String?
    /// The address to call.
    public var url: String
    /// Deliveries in the last 24 hours.
    public var recent: Int

    enum CodingKeys: String, CodingKey {
        case id, chatId, soloBotId, name, kind, prompt, events, enabled, budgetUsd, ratePerHour, fired, lastFired, createdAt, url, recent
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = c.soft(.id, "")
        chatId = c.soft(.chatId, "")
        soloBotId = c.soft(.soloBotId)
        name = c.soft(.name, "")
        kind = c.soft(.kind, "generic")
        prompt = c.soft(.prompt, "")
        events = c.soft(.events)
        isEnabled = c.flag(.enabled, true)
        budgetUsd = c.soft(.budgetUsd)
        ratePerHour = c.soft(.ratePerHour, 30)
        fired = c.soft(.fired, 0)
        lastFired = c.soft(.lastFired)
        createdAt = c.soft(.createdAt)
        url = c.soft(.url, "")
        recent = c.soft(.recent, 0)
    }

    public var isGitHub: Bool { kind == "github" }
    /// "GitHub" or "Any service".
    public var kindLabel: String { isGitHub ? "GitHub" : "Any service" }
    /// "GitHub · 3 in the last day"
    public var activityLine: String { "\(kindLabel) · \(recent) in the last day" }
}

/// A new trigger and its secret, shown once.
public struct TriggerCreated: Decodable, Sendable {
    public var trigger: TriggerRow
    public var secret: String
    enum CodingKeys: String, CodingKey { case trigger, secret }
    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        trigger = try c.decode(TriggerRow.self, forKey: .trigger)
        secret = c.soft(.secret, "")
    }
}

/// A trigger's address and secret, for the "Copy this now" sheet (after creating one or making a new secret).
public struct TriggerSecret: Hashable, Sendable, Identifiable {
    public var url: String
    public var secret: String
    public var id: String { secret }
    public init(url: String, secret: String) { self.url = url; self.secret = secret }
}

public struct TriggerEventRow: Decodable, Sendable, Identifiable, Hashable {
    public var id: String
    public var at: String
    public var event: String?
    /// started | ignored | skipped
    public var status: String
    public var runId: String?
    public var summary: String?

    enum CodingKeys: String, CodingKey { case id, at, event, status, runId, summary }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = c.soft(.id, "")
        at = c.soft(.at, "")
        event = c.soft(.event)
        status = c.soft(.status, "")
        runId = c.soft(.runId)
        summary = c.soft(.summary)
    }
}

/// `POST /triggers`, as the web app's "New trigger" sheet sends it.
public struct NewTrigger: Encodable, Sendable {
    public var chatId: String
    public var botId: String?
    public var name: String
    public var kind: String
    public var prompt: String
    public var events: [String]?
    public var budgetUsd: Double?
    public init(chatId: String, botId: String? = nil, name: String, kind: String = "generic", prompt: String, events: [String]? = nil, budgetUsd: Double? = nil) {
        self.chatId = chatId; self.botId = botId; self.name = name; self.kind = kind; self.prompt = prompt; self.events = events; self.budgetUsd = budgetUsd
    }

    /// "push, pull_request.closed" → ["push", "pull_request.closed"]; nil for all events (comma separated, as on the web).
    public static func parseEvents(_ text: String) -> [String]? {
        let list = text.split(separator: ",").map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }.filter { !$0.isEmpty }
        return list.isEmpty ? nil : list
    }
}

enum BackendTime {
    static func short(_ iso: String) -> String {
        guard let d = Format.date(iso) else { return iso }
        let out = DateFormatter()
        out.dateStyle = Calendar.current.isDateInToday(d) ? .none : .short
        out.timeStyle = .short
        return out.string(from: d)
    }
}

// MARK: - Requests

extension BackendClient {
    /// The chat's routines, the heartbeat's and goals' included (newest first). Prefer `schedules(chatId:)`.
    public func routines(chatId: String) async throws -> [RoutineRow] { try await send("GET", "routines", query: ["chatId": chatId]) }

    /// The chat's schedules, newest first: yours, the bots', the goals' reviews and the heartbeat's (`isHeartbeat`).
    public func schedules(chatId: String) async throws -> [ScheduleRow] { try await send("GET", "routines", query: ["chatId": chatId]) }
    /// A new schedule. Pause, run and delete it with `setRoutine(id:paused:)`, `runRoutine(id:)` and `deleteRoutine(id:)`.
    @discardableResult
    public func createSchedule(_ s: NewSchedule) async throws -> ScheduleCreated { try await send("POST", "routines", json: s) }

    public func heartbeat(chatId: String) async throws -> Heartbeat { try await send("GET", "chats/\(chatId)/heartbeat") }
    @discardableResult
    public func setHeartbeat(chatId: String, _ h: Heartbeat) async throws -> Heartbeat { try await send("PUT", "chats/\(chatId)/heartbeat", json: h) }
    /// HEARTBEAT.md, or the starter text before it exists.
    public func heartbeatChecklist(chatId: String) async throws -> String {
        let r: JSONValue = try await send("GET", "chats/\(chatId)/heartbeat/checklist")
        return r["content"]?.string ?? ""
    }
    /// Saves HEARTBEAT.md (at most 100 KB).
    public func setHeartbeatChecklist(chatId: String, content: String) async throws {
        _ = try await send("PUT", "chats/\(chatId)/heartbeat/checklist", json: ["content": content]) as JSONValue
    }

    /// Every chat's triggers; filter by `chatId`.
    public func triggers() async throws -> [TriggerRow] { try await send("GET", "triggers") }
    public func createTrigger(_ t: NewTrigger) async throws -> TriggerCreated { try await send("POST", "triggers", json: t) }
    @discardableResult
    public func setTrigger(id: String, enabled: Bool) async throws -> TriggerRow { try await send("PATCH", "triggers/\(id)", json: ["enabled": enabled]) }
    /// A new secret; the old one stops working.
    public func rotateTrigger(id: String) async throws -> String {
        let r: JSONValue = try await send("POST", "triggers/\(id)/rotate", json: JSONValue.object([:]))
        return r["secret"]?.string ?? ""
    }
    public func deleteTrigger(id: String) async throws { _ = try await send("DELETE", "triggers/\(id)") as JSONValue }
    /// Sends a test event through the trigger (an empty JSON body, as the web app does); returns the run it started.
    @discardableResult
    public func testTrigger(id: String) async throws -> String? {
        let r: JSONValue = try await send("POST", "triggers/\(id)/test", json: JSONValue.object([:]))
        return r["runId"]?.string
    }
    public func triggerEvents(id: String) async throws -> [TriggerEventRow] { try await send("GET", "triggers/\(id)/events") }
}
