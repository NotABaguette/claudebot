import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

/// A standing goal: an outcome a chat's team keeps working toward, measured by a metric over time
/// (`GET /goals?chatId=`, the server's `goalView`: the goal row plus its recent measurements).
public struct Goal: Codable, Sendable, Identifiable, Equatable {
    public enum Status: String, Codable, Sendable, CaseIterable { case active, paused, met, archived }
    public enum Direction: String, Codable, Sendable, CaseIterable { case up, down }

    public var id: String
    public var chatId: String
    public var title: String
    public var outcome: String?
    public var metric: String
    public var unit: String?
    public var target: Double?
    public var direction: Direction
    /// Cron line for the review run.
    public var cadence: String
    public var timezone: String
    public var budgetUsd: Double?
    /// Latest measured value.
    public var value: Double?
    public var status: Status
    public var routineId: String?
    public var createdAt: String
    public var updatedAt: String
    /// Newest first, as the server sends it (its last 50 measurements).
    public var history: [GoalValue]

    enum CodingKeys: String, CodingKey {
        case id, chatId, title, outcome, metric, unit, target, direction, cadence, timezone, budgetUsd, value, status, routineId, createdAt, updatedAt, history
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = c.soft(.id, "")
        chatId = c.soft(.chatId, "")
        title = c.soft(.title, "")
        outcome = c.soft(.outcome)
        metric = c.soft(.metric, "")
        unit = c.soft(.unit)
        target = c.soft(.target)
        direction = Direction(rawValue: c.soft(.direction, "up")) ?? .up
        cadence = c.soft(.cadence, "")
        timezone = c.soft(.timezone, "")
        budgetUsd = c.soft(.budgetUsd)
        value = c.soft(.value)
        status = Status(rawValue: c.soft(.status, "active")) ?? .active
        routineId = c.soft(.routineId)
        createdAt = c.soft(.createdAt, "")
        updatedAt = c.soft(.updatedAt, "")
        history = c.soft(.history, [])
    }

    public func format(_ v: Double?) -> String {
        guard let v else { return "not measured yet" }
        let n = v == v.rounded() ? String(Int(v)) : String(format: "%.2f", v)
        return unit.map { "\(n) \($0)" } ?? n
    }
    /// "p95 load time: 750 ms (target 800 ms, lower is better)"
    public var progressLine: String {
        var s = "\(metric): \(format(value))"
        var extra: [String] = []
        if let t = target { extra.append("target \(format(t))") }
        extra.append(direction == .down ? "lower is better" : "higher is better")
        s += " (" + extra.joined(separator: ", ") + ")"
        return s
    }
    /// How far along the meter is, 0...1: from the first measurement to the target. Nil when there is no target, no
    /// value or no measurement yet (the web app's GoalMeter is hidden then). A target equal to the first value is full.
    public var progress: Double? {
        guard let t = target, let v = value, let first = history.last?.value else { return nil }
        let span = t - first
        if span == 0 { return 1 }
        return min(1, max(0, (v - first) / span))
    }
    public var cadenceLabel: String { CadencePreset.label(for: cadence) }

    /// The latest value as the web app prints it, or "—".
    public var valueText: String { value.map(Goal.number) ?? "—" }
    /// " ms", or "" without a unit.
    public var unitSuffix: String {
        guard let unit, !unit.isEmpty else { return "" }
        return " \(unit)"
    }
    /// "(target ≤ 800 ms)", or nil without a target.
    public var targetText: String? {
        guard let target else { return nil }
        return "(target \(direction == .down ? "≤" : "≥") \(Goal.number(target))\(unitSuffix))"
    }

    /// A number as JavaScript prints it: 900, 0.5, 12.75.
    public static func number(_ v: Double) -> String {
        if v == v.rounded(), abs(v) < 1e15 { return String(Int64(v)) }
        return String(v)
    }
}

/// One measurement a bot reported for a goal, with how it measured it.
public struct GoalValue: Codable, Sendable, Equatable, Identifiable {
    public var at: String
    public var value: Double
    public var evidence: String
    public var runId: String?
    public var bot: String?
    public var id: String { at + String(value) }
    public var when: String { BackendTime.short(at) }

    enum CodingKeys: String, CodingKey { case at, value, evidence, runId, bot }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        at = c.soft(.at, "")
        value = c.soft(.value, 0)
        evidence = c.soft(.evidence, "")
        runId = c.soft(.runId)
        bot = c.soft(.bot)
    }
}

/// `POST /goals`, as the web app's "New goal" sheet sends it. Nil fields are left out (the server's defaults apply).
public struct NewGoal: Encodable, Sendable {
    public var chatId: String
    public var title: String
    public var outcome: String?
    public var metric: String
    public var unit: String?
    public var target: Double?
    public var direction: Goal.Direction
    /// Nil: the server's default, Mondays at 9:00.
    public var cadence: String?
    public var timezone: String
    public var budgetUsd: Double?
    public init(chatId: String, title: String, outcome: String? = nil, metric: String, unit: String? = nil, target: Double? = nil,
                direction: Goal.Direction = .up, cadence: String? = CadencePreset.weekly.cron, timezone: String = TimeZone.current.identifier, budgetUsd: Double? = nil) {
        self.chatId = chatId; self.title = title; self.outcome = outcome; self.metric = metric; self.unit = unit; self.target = target
        self.direction = direction; self.cadence = cadence; self.timezone = timezone; self.budgetUsd = budgetUsd
    }

    /// What the sheet's fields make, the way the web app reads them: trimmed, empty optional fields left out, and the
    /// target read as a number ("1,5" too) or left out when it isn't one.
    public static func fromForm(chatId: String, title: String, outcome: String, metric: String, unit: String, target: String,
                                direction: Goal.Direction, cadence: String, timezone: String) -> NewGoal {
        func clean(_ s: String) -> String? {
            let t = s.trimmingCharacters(in: .whitespacesAndNewlines)
            return t.isEmpty ? nil : t
        }
        let number = clean(target).flatMap { Double($0.replacingOccurrences(of: ",", with: ".")) }.flatMap { $0.isFinite ? $0 : nil }
        return NewGoal(chatId: chatId, title: clean(title) ?? "", outcome: clean(outcome), metric: clean(metric) ?? "", unit: clean(unit),
                       target: number, direction: direction, cadence: clean(cadence), timezone: timezone)
    }
}

/// A change to a goal; nil fields stay as they are.
public struct GoalPatch: Encodable, Sendable {
    public var title: String?
    public var outcome: String?
    public var metric: String?
    public var unit: String?
    public var target: Double?
    public var direction: Goal.Direction?
    public var cadence: String?
    public var status: Goal.Status?
    public init(title: String? = nil, outcome: String? = nil, metric: String? = nil, unit: String? = nil, target: Double? = nil,
                direction: Goal.Direction? = nil, cadence: String? = nil, status: Goal.Status? = nil) {
        self.title = title; self.outcome = outcome; self.metric = metric; self.unit = unit; self.target = target
        self.direction = direction; self.cadence = cadence; self.status = status
    }
}

/// How often a goal is reviewed.
public enum CadencePreset: String, CaseIterable, Identifiable, Sendable {
    case daily, weekdays, weekly, monthly
    public var id: String { rawValue }
    public var cron: String {
        switch self {
        case .daily: return "0 9 * * *"
        case .weekdays: return "0 9 * * 1-5"
        case .weekly: return "0 9 * * 1"
        case .monthly: return "0 9 1 * *"
        }
    }
    public var label: String {
        switch self {
        case .daily: return "Every day at 9:00"
        case .weekdays: return "Weekdays at 9:00"
        case .weekly: return "Mondays at 9:00"
        case .monthly: return "The 1st of each month"
        }
    }
    public static func label(for cron: String) -> String { allCases.first { $0.cron == cron }?.label ?? cron }
}

public enum RunOutcome: String, Codable, Sendable { case good, bad }

extension BackendClient {
    /// The chat's goals that aren't archived, oldest first.
    public func goals(chatId: String) async throws -> [Goal] { try await send("GET", "goals", query: ["chatId": chatId]) }
    public func goal(id: String) async throws -> Goal { try await send("GET", "goals/\(id)") }
    public func createGoal(_ g: NewGoal) async throws -> Goal { try await send("POST", "goals", json: g) }
    @discardableResult
    public func updateGoal(id: String, _ patch: GoalPatch) async throws -> Goal { try await send("PATCH", "goals/\(id)", json: patch) }
    /// Runs the goal's review now; returns the run.
    @discardableResult
    public func reviewGoal(id: String) async throws -> String? {
        let r: JSONValue = try await send("POST", "goals/\(id)/review", json: JSONValue.object([:]))
        return r["runId"]?.string
    }

    /// The user rewrote a bot's reply; the Coach learns the preference in the background.
    public func editFeedback(chatId: String, botId: String, before: String, after: String) async throws {
        _ = try await send("POST", "feedback/edit", json: ["chatId": chatId, "botId": botId, "before": before, "after": after]) as JSONValue
    }

    /// The user's verdict on a cloud run's result.
    public func setOutcome(runId: String, _ result: RunOutcome, note: String? = nil) async throws {
        var body: [String: String] = ["result": result.rawValue]
        if let note, !note.isEmpty { body["note"] = note }
        _ = try await send("POST", "runs/\(runId)/outcome", json: body) as JSONValue
    }
}
