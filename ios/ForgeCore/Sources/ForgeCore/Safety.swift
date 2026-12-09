import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

/// Spend caps and concurrency (Settings → Safety). 0 means no cap.
public struct SpendLimits: Codable, Sendable, Equatable {
    public var dailyUsd: Double
    public var hourlyUsd: Double
    public var maxConcurrentRuns: Int
    public init(dailyUsd: Double, hourlyUsd: Double, maxConcurrentRuns: Int) {
        self.dailyUsd = dailyUsd; self.hourlyUsd = hourlyUsd; self.maxConcurrentRuns = maxConcurrentRuns
    }
}

/// What the server spent on model calls, against the caps.
public struct SpendStatus: Decodable, Sendable, Equatable {
    public var hourUsd: Double
    public var dayUsd: Double
    /// Claude Code runs on your subscription, at API prices (not billed).
    public var subscriptionDayUsd: Double?
    public var limits: SpendLimits
    /// Why model calls are refused right now, if a cap is reached.
    public var blocked: String?

    public static func money(_ usd: Double) -> String {
        usd < 0.01 && usd > 0 ? "<$0.01" : String(format: "$%.2f", usd)
    }
    public var hourLine: String { "\(Self.money(hourUsd))" + (limits.hourlyUsd > 0 ? " of \(Self.money(limits.hourlyUsd))" : "") }
    public var dayLine: String { "\(Self.money(dayUsd))" + (limits.dailyUsd > 0 ? " of \(Self.money(limits.dailyUsd))" : "") }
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

    @discardableResult
    public func setLimits(_ limits: SpendLimits) async throws -> SpendStatus { try await send("PUT", "settings/limits", json: limits) }

    /// The kill switch: stops every run and loop, running or queued, and pauses schedules until `resumeAll()`.
    @discardableResult
    public func stopAll() async throws -> Int {
        let r: JSONValue = try await send("POST", "control/stop-all")
        return r["stopped"]?.int ?? 0
    }

    public func resumeAll() async throws { _ = try await send("POST", "control/resume") as JSONValue }

    /// The audit log as CSV (who ran what, approvals, settings changes, kill switch).
    public func auditCSV(since: String? = nil) async throws -> Data {
        let (data, resp) = try await session.data(for: request("GET", "audit", query: ["format": "csv", "since": since, "limit": "50000"]))
        try Self.check(data, resp)
        return data
    }

    public func reply(runId: String, text: String, mode: ReplyMode) async throws {
        _ = try await send("POST", "runs/\(runId)/reply", json: ["text": text, "mode": mode.rawValue]) as JSONValue
    }
}
