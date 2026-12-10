import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

/// Spend caps and concurrency (Settings → Spending and safety). 0 means no cap.
public struct SpendLimits: Codable, Sendable, Equatable {
    public var dailyUsd: Double
    public var hourlyUsd: Double
    public var maxConcurrentRuns: Int
    public init(dailyUsd: Double, hourlyUsd: Double, maxConcurrentRuns: Int) {
        self.dailyUsd = dailyUsd; self.hourlyUsd = hourlyUsd; self.maxConcurrentRuns = maxConcurrentRuns
    }
    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        dailyUsd = c.soft(.dailyUsd, 0)
        hourlyUsd = c.soft(.hourlyUsd, 0)
        if let n: Int = c.soft(.maxConcurrentRuns) {
            maxConcurrentRuns = n
        } else if let d: Double = c.soft(.maxConcurrentRuns) {
            maxConcurrentRuns = Int(d)
        } else {
            maxConcurrentRuns = 1
        }
    }
}

/// What the server spent on model calls, against the caps (`GET /settings/limits`, and `spend` in `/health`).
public struct SpendStatus: Decodable, Sendable, Equatable {
    public var hourUsd: Double
    public var dayUsd: Double
    /// Claude Code runs on your Claude plan, at API prices (not billed, not counted against the caps).
    public var subscriptionDayUsd: Double
    public var limits: SpendLimits
    /// Why model calls are refused right now, if a cap is reached (the server sends null or false otherwise).
    public var blocked: String?

    enum CodingKeys: String, CodingKey { case hourUsd, dayUsd, subscriptionDayUsd, limits, blocked }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        hourUsd = c.soft(.hourUsd, 0)
        dayUsd = c.soft(.dayUsd, 0)
        subscriptionDayUsd = c.soft(.subscriptionDayUsd, 0)
        limits = c.soft(.limits, SpendLimits(dailyUsd: 0, hourlyUsd: 0, maxConcurrentRuns: 1))
        let why: String? = c.soft(.blocked)
        blocked = why?.isEmpty == true ? nil : why
    }

    public static func money(_ usd: Double) -> String {
        usd < 0.01 && usd > 0 ? "<$0.01" : String(format: "$%.2f", usd)
    }
    public var hourLine: String { "\(Self.money(hourUsd))" + (limits.hourlyUsd > 0 ? " of \(Self.money(limits.hourlyUsd))" : "") }
    public var dayLine: String { "\(Self.money(dayUsd))" + (limits.dailyUsd > 0 ? " of \(Self.money(limits.dailyUsd))" : "") }

    /// How full a spend meter is, 0...1 (empty when there is no cap), as the web app draws it.
    public static func fraction(_ spent: Double, of cap: Double) -> Double {
        cap > 0 ? min(1, max(0, spent / cap)) : 0
    }
    public var dayFraction: Double { Self.fraction(dayUsd, of: limits.dailyUsd) }
    public var hourFraction: Double { Self.fraction(hourUsd, of: limits.hourlyUsd) }
}

/// What happens to a message sent to a run that's still working.
public enum ReplyMode: String, Codable, Sendable, CaseIterable {
    /// Picked up when the current step ends.
    case queue
    /// Stops the current step; the message becomes the next request.
    case interrupt
    /// Stops the current step and corrects course, keeping what's done.
    case steer

    public var label: String {
        switch self {
        case .queue: return "Send after this step"
        case .interrupt: return "Interrupt and send"
        case .steer: return "Steer (keep what's done)"
        }
    }
}

extension BackendClient {
    public func spend() async throws -> SpendStatus { try await send("GET", "settings/limits") }

    /// `PUT /settings/limits`: each value a number ≥ 0 (the server keeps 1...20 runs at once).
    @discardableResult
    public func setLimits(_ limits: SpendLimits) async throws -> SpendStatus { try await send("PUT", "settings/limits", json: limits) }

    /// The kill switch: stops every run and loop, running or queued, and pauses schedules until `resumeAll()`.
    @discardableResult
    public func stopAll() async throws -> Int {
        let r: JSONValue = try await send("POST", "control/stop-all")
        return r["stopped"]?.int ?? 0
    }

    public func resumeAll() async throws { _ = try await send("POST", "control/resume") as JSONValue }

    /// The audit log as CSV (who ran what, approvals, settings changes, the kill switch), oldest first, up to the
    /// server's cap of 50,000 rows.
    public func auditCSV(since: String? = nil) async throws -> Data {
        let (data, resp) = try await session.data(for: request("GET", "audit", query: ["format": "csv", "since": since, "limit": "50000"]))
        try Self.check(data, resp)
        return data
    }

    public func reply(runId: String, text: String, mode: ReplyMode) async throws {
        _ = try await send("POST", "runs/\(runId)/reply", json: ["text": text, "mode": mode.rawValue]) as JSONValue
    }
}
