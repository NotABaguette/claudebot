import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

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
}

/// A chat's heartbeat: its bots check in on a schedule, work through HEARTBEAT.md, and stay quiet when nothing needs doing.
public struct Heartbeat: Codable, Sendable, Equatable {
    public struct LastRun: Codable, Sendable, Equatable {
        public var id: String
        public var status: String
        public var at: String
        /// Nothing needed doing (the bot answered HEARTBEAT_OK).
        public var quiet: Bool
    }
    public var every: HeartbeatEvery
    /// Local hours it may run: start inclusive, end exclusive. Nil: around the clock.
    public var activeStart: Int?
    public var activeEnd: Int?
    public var timezone: String?
    public var budgetUsd: Double?
    public var botId: String?
    public var upcoming: [String]?
    public var lastRun: LastRun?

    public init(every: HeartbeatEvery, activeStart: Int? = nil, activeEnd: Int? = nil, timezone: String? = TimeZone.current.identifier, budgetUsd: Double? = nil, botId: String? = nil) {
        self.every = every; self.activeStart = activeStart; self.activeEnd = activeEnd
        self.timezone = timezone; self.budgetUsd = budgetUsd; self.botId = botId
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

/// A webhook that starts a run in a chat.
public struct TriggerRow: Decodable, Sendable, Identifiable, Hashable {
    public var id: String
    public var chatId: String
    public var soloBotId: String?
    public var name: String
    /// "generic" (a key) or "github" (signed deliveries).
    public var kind: String
    public var prompt: String
    public var events: [String]?
    public var enabled: Int
    public var budgetUsd: Double?
    public var ratePerHour: Int
    public var fired: Int
    public var lastFired: String?
    public var url: String
    /// Deliveries in the last 24 hours.
    public var recent: Int?
    public var isEnabled: Bool { enabled != 0 }
    public var isGitHub: Bool { kind == "github" }
}

/// A new trigger and its secret, shown once.
public struct TriggerCreated: Decodable, Sendable {
    public var trigger: TriggerRow
    public var secret: String
}

public struct TriggerEventRow: Decodable, Sendable, Identifiable, Hashable {
    public var id: String
    public var at: String
    public var event: String?
    /// started | ignored | skipped
    public var status: String
    public var runId: String?
    public var summary: String?
}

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

    /// "push, pull_request.closed" → ["push", "pull_request.closed"]
    public static func parseEvents(_ text: String) -> [String]? {
        let list = text.split(whereSeparator: { $0 == "," || $0 == " " || $0 == "\n" }).map(String.init).filter { !$0.isEmpty }
        return list.isEmpty ? nil : list
    }
}

enum BackendTime {
    static func short(_ iso: String) -> String {
        let f = ISO8601DateFormatter()
        f.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        guard let d = f.date(from: iso) ?? ISO8601DateFormatter().date(from: iso) else { return iso }
        let out = DateFormatter()
        out.dateStyle = Calendar.current.isDateInToday(d) ? .none : .short
        out.timeStyle = .short
        return out.string(from: d)
    }
}

extension BackendClient {
    public func routines(chatId: String) async throws -> [RoutineRow] { try await send("GET", "routines", query: ["chatId": chatId]) }

    public func heartbeat(chatId: String) async throws -> Heartbeat { try await send("GET", "chats/\(chatId)/heartbeat") }
    @discardableResult
    public func setHeartbeat(chatId: String, _ h: Heartbeat) async throws -> Heartbeat { try await send("PUT", "chats/\(chatId)/heartbeat", json: h) }
    public func heartbeatChecklist(chatId: String) async throws -> String {
        let r: JSONValue = try await send("GET", "chats/\(chatId)/heartbeat/checklist")
        return r["content"]?.string ?? ""
    }
    public func setHeartbeatChecklist(chatId: String, content: String) async throws {
        _ = try await send("PUT", "chats/\(chatId)/heartbeat/checklist", json: ["content": content]) as JSONValue
    }

    public func triggers() async throws -> [TriggerRow] { try await send("GET", "triggers") }
    public func createTrigger(_ t: NewTrigger) async throws -> TriggerCreated { try await send("POST", "triggers", json: t) }
    @discardableResult
    public func setTrigger(id: String, enabled: Bool) async throws -> TriggerRow { try await send("PATCH", "triggers/\(id)", json: ["enabled": enabled]) }
    public func rotateTrigger(id: String) async throws -> String {
        let r: JSONValue = try await send("POST", "triggers/\(id)/rotate")
        return r["secret"]?.string ?? ""
    }
    public func deleteTrigger(id: String) async throws { _ = try await send("DELETE", "triggers/\(id)") as JSONValue }
    /// Sends a sample event through the trigger (no key needed); returns the run it started.
    public func testTrigger(id: String) async throws -> String? {
        let r: JSONValue = try await send("POST", "triggers/\(id)/test", json: JSONValue.object(["test": .bool(true), "from": .string("Forge app")]))
        return r["runId"]?.string
    }
    public func triggerEvents(id: String) async throws -> [TriggerEventRow] { try await send("GET", "triggers/\(id)/events") }
}
