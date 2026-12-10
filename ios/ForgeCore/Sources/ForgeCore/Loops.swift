import Foundation

// Loop mode: a Master owns a goal and pushes worker bots in loops until its checklist is met,
// or the loop cap or dollar cap is hit. It runs on the user's server; the app starts, watches and steers it.

public struct LoopCheck: Codable, Sendable, Hashable {
    public var item: String
    public var done: Bool
    public var evidence: String
    public init(item: String, done: Bool, evidence: String = "") {
        self.item = item
        self.done = done
        self.evidence = evidence
    }
    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        item = c.soft(.item, "")
        done = c.flag(.done)
        evidence = c.soft(.evidence, "")
    }
}

public struct LoopDirection: Codable, Sendable, Hashable {
    public var bot: String
    public var task: String
    public init(bot: String, task: String) {
        self.bot = bot
        self.task = task
    }
    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        bot = c.soft(.bot, "")
        task = c.soft(.task, "")
    }
    /// "team" means the whole team under its Lead.
    public var isTeam: Bool { bot.isEmpty || bot.caseInsensitiveCompare("team") == .orderedSame }
}

/// Carried by run items of kind "loop": the plan, the start of a loop, or the Master's review of it.
public struct LoopInfo: Decodable, Sendable, Hashable {
    public var phase: String // plan | start | review
    public var n: Int
    public var maxLoops: Int
    public var checklist: [LoopCheck]?
    public var directions: [LoopDirection]?
    public var achieved: Bool?
    public var spentUsd: Double?
    public var budgetUsd: Double?

    public var doneCount: Int { checklist?.filter(\.done).count ?? 0 }
    /// "Loop 2/10 · 3/5 checks".
    public var headline: String {
        let checks = checklist.map { " · \($0.filter(\.done).count)/\($0.count) checks" } ?? ""
        switch phase {
        case "plan": return "Plan\(checks)"
        case "start": return "Loop \(n) of \(maxLoops)"
        default: return "Loop \(n)/\(maxLoops)\(checks)"
        }
    }
}

extension LoopInfo {
    enum CodingKeys: String, CodingKey { case phase, n, maxLoops, checklist, directions, achieved, spentUsd, budgetUsd }
    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        phase = c.soft(.phase, "")
        n = c.soft(.n, 0)
        maxLoops = c.soft(.maxLoops, 0)
        checklist = c.soft(.checklist)
        directions = c.soft(.directions)
        achieved = c.soft(.achieved)
        spentUsd = c.soft(.spentUsd)
        budgetUsd = c.soft(.budgetUsd)
    }
}

/// GET /loops/:id
public struct LoopState: Decodable, Sendable, Hashable {
    public struct Next: Decodable, Sendable, Hashable {
        public var assign: String
        public var directions: [LoopDirection]
        public var note: String
        enum CodingKeys: String, CodingKey { case assign, directions, note }
        public init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            assign = c.soft(.assign, "team")
            directions = c.soft(.directions, [])
            note = c.soft(.note, "")
        }
    }
    public var runId: String
    public var chatId: String
    public var status: String
    public var goal: String
    public var maxLoops: Int
    public var budgetUsd: Double
    public var loop: Int
    public var spentUsd: Double
    public var checklist: [LoopCheck]
    public var next: Next?
    public var paused: Bool
    public var pendingSteers: Int
    public var active: Bool

    enum CodingKeys: String, CodingKey {
        case runId, chatId, status, goal, maxLoops, budgetUsd, loop, spentUsd, checklist, next, paused, pendingSteers, active
    }
    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        runId = c.soft(.runId, "")
        chatId = c.soft(.chatId, "")
        status = c.soft(.status, "")
        goal = c.soft(.goal, "")
        maxLoops = c.soft(.maxLoops, 0)
        budgetUsd = c.soft(.budgetUsd, 0)
        loop = c.soft(.loop, 0)
        spentUsd = c.soft(.spentUsd, 0)
        checklist = c.soft(.checklist, [])
        next = c.soft(.next)
        paused = c.flag(.paused)
        pendingSteers = c.soft(.pendingSteers, 0)
        active = c.flag(.active)
    }

    public var isFinished: Bool { ["done", "failed", "budget", "stopped", "limit"].contains(status) }
    /// A loop that stopped short of its goal can keep going (with more loops or budget when a cap was hit).
    public var canResume: Bool { !active && ["paused", "limit", "budget", "stopped", "failed"].contains(status) }
    /// The loop card's line: "Loop 2/5 · $0.42 of $5.00", and " · paused" when paused.
    public var progressLine: String {
        "Loop \(loop)/\(maxLoops) · \(Format.usd(spentUsd)) of \(Format.usd(budgetUsd))" + (paused ? " · paused" : "")
    }
}

public enum LoopFormat {
    /// The line shown in the chat when a loop item lands in the feed.
    public static func feedLine(_ info: LoopInfo, text: String) -> String {
        let summary = text.trimmingCharacters(in: .whitespacesAndNewlines)
        if info.achieved == true { return "🔁 \(info.headline) · goal achieved\n\(summary)" }
        return "🔁 \(info.headline)\n\(summary)"
    }

    public static func statusText(_ status: String) -> String {
        switch status {
        case "running": return "Looping"
        case "waiting": return "Needs your approval"
        case "paused": return "Paused"
        case "done": return "Goal achieved"
        case "limit": return "Loop cap reached"
        case "budget": return "Budget spent"
        case "stopped": return "Stopped"
        case "failed": return "Failed"
        default: return status
        }
    }

    /// The loop card offers Pause while the run is active and the loop isn't paused already.
    public static func canPause(_ state: LoopState, runStatus: String?) -> Bool {
        RunDetail.activeStatuses.contains(runStatus ?? "") && !state.paused
    }

    /// The loop card offers "Resume (+3 loops)" when the loop is paused or hit its loop cap.
    public static func canResumeWithMoreLoops(_ state: LoopState, runStatus: String?) -> Bool {
        state.paused || runStatus == "limit"
    }
}

extension BackendClient {
    /// Starts a loop on the chat's team. Returns the run id (it streams like any background run).
    public func startLoop(chatId: String, goal: String, maxLoops: Int, budgetUsd: Double?) async throws -> String {
        guard let id = try await startLoopRun(chatId: chatId, goal: goal, maxLoops: maxLoops, budgetUsd: budgetUsd).newRunId else {
            throw BackendError(status: 500, message: "no run id")
        }
        return id
    }
    public func loop(runId: String) async throws -> LoopState { try await send("GET", "loops/\(runId)") }
    /// The Master reads it at its next review (or when a paused loop resumes).
    public func steerLoop(runId: String, text: String) async throws { _ = try await send("POST", "loops/\(runId)/steer", json: ["text": text]) as JSONValue }
    public func pauseLoop(runId: String) async throws { _ = try await send("POST", "loops/\(runId)/pause") as JSONValue }
    public func resumeLoop(runId: String, extraLoops: Int = 0, extraBudgetUsd: Double = 0) async throws {
        var body: [String: JSONValue] = ["extraLoops": .number(Double(extraLoops))]
        if extraBudgetUsd > 0 { body["extraBudgetUsd"] = .number(extraBudgetUsd) }
        _ = try await send("POST", "loops/\(runId)/resume", json: JSONValue.object(body)) as JSONValue
    }
}
