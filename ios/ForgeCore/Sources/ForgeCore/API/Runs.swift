import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

// Background runs as the web app's Activity screens use them (server/web/src/screens/Activity.tsx): the list of
// runs, one run's live items, starting, steering, stopping and rating a run, and the approvals inbox's wording.

/// A background run as GET /runs lists it: the server's `runs` row (the web app's `Run`).
public struct RunDetail: Decodable, Sendable, Identifiable, Hashable {
    public var id: String
    public var chatId: String
    /// The bot that speaks for the run (the Lead in a team run).
    public var botId: String?
    /// run | routine | improve | loop
    public var kind: String
    /// queued | running | waiting | paused | done | failed | budget | stopped | limit
    public var status: String
    public var title: String?
    public var costUsd: Double
    public var createdAt: String
    public var finishedAt: String?
    /// The user's (or GitHub's) verdict, as JSON text: `{"result":"good","source":"user","at":"…"}`.
    public var outcome: String?
    public var priority: Int?
    /// The chat bot that started it, when a bot did.
    public var startedBy: String?

    public init(id: String, chatId: String, botId: String? = nil, kind: String = "run", status: String, title: String? = nil,
                costUsd: Double = 0, createdAt: String, finishedAt: String? = nil, outcome: String? = nil,
                priority: Int? = nil, startedBy: String? = nil) {
        self.id = id; self.chatId = chatId; self.botId = botId; self.kind = kind; self.status = status; self.title = title
        self.costUsd = costUsd; self.createdAt = createdAt; self.finishedAt = finishedAt; self.outcome = outcome
        self.priority = priority; self.startedBy = startedBy
    }

    enum CodingKeys: String, CodingKey {
        case id, chatId, botId, kind, status, title, costUsd, createdAt, finishedAt, outcome, priority, startedBy
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = c.soft(.id, "")
        chatId = c.soft(.chatId, "")
        botId = c.soft(.botId)
        kind = c.soft(.kind, "run")
        status = c.soft(.status, "")
        title = c.soft(.title)
        costUsd = c.soft(.costUsd, 0)
        createdAt = c.soft(.createdAt, "")
        finishedAt = c.soft(.finishedAt)
        outcome = c.soft(.outcome)
        priority = c.soft(.priority)
        startedBy = c.soft(.startedBy)
    }

    /// The statuses of a run that isn't over: it can be stopped and told something.
    public static let activeStatuses: Set<String> = ["running", "waiting", "queued"]
    public var isActive: Bool { Self.activeStatuses.contains(status) }
    /// A loop run (a Master working in loops towards a goal).
    public var isLoop: Bool { kind == "loop" || RunFormat.isLoopId(id) }
    /// The title, or the id when it has none (the web app's `r.title || r.id`).
    public var name: String { (title ?? "").isEmpty ? id : title! }

    /// Whether the run's verdict is `result`.
    public func hasOutcome(_ result: RunVerdict) -> Bool {
        guard let outcome, !outcome.isEmpty else { return false }
        if let v = try? JSONValue.parse(outcome), let r = v["result"]?.string { return r == result.rawValue }
        return outcome.contains("\"\(result.rawValue)\"")
    }
}

/// The user's verdict on a finished run ("How did it go?"), for the Coach.
public enum RunVerdict: String, Sendable, CaseIterable {
    case good, bad
}

/// How a message reaches a run that is working.
public enum RunReplyMode: String, Sendable, CaseIterable, Identifiable {
    /// The current turn stops and the message becomes a course correction that keeps the work done so far.
    case steer
    /// Picked up when the current step ends.
    case queue
    /// The current turn stops and the message becomes the next request.
    case interrupt

    public var id: String { rawValue }
    public var label: String {
        switch self {
        case .steer: "Steer now"
        case .queue: "After this step"
        case .interrupt: "Interrupt"
        }
    }
}

/// The answer to starting a run or a loop.
public struct RunStarted: Decodable, Sendable, Hashable {
    public var runId: String?
    public var id: String?
    public var status: String?
    /// The new run's id (`runId ?? id`, as the web app reads it).
    public var newRunId: String? { runId ?? id }

    enum CodingKeys: String, CodingKey { case runId, id, status }
    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        runId = c.soft(.runId)
        id = c.soft(.id)
        status = c.soft(.status)
    }
}

/// One item of a run's live stream with its sequence number (the SSE id).
public struct RunStreamEvent: Sendable, Identifiable, Hashable {
    public var seq: Int
    public var item: RunItem
    public var id: String { "\(seq)-\(item.id)" }

    public init(seq: Int, item: RunItem) { self.seq = seq; self.item = item }

    /// A message of GET /runs/:id/stream: data is a run item, the id its seq. Anything else is skipped.
    public static func parse(_ m: SSEParser.Message) -> RunStreamEvent? {
        guard m.event == nil || m.event == "message" else { return nil }
        guard let item = try? BackendClient.decoder.decode(RunItem.self, from: Data(m.data.utf8)) else { return nil }
        return RunStreamEvent(seq: Int(m.id ?? "") ?? 0, item: item)
    }
}

/// A run's items as they arrive. The server replays everything from the start on each connection, so an item whose
/// non-zero seq is already here is dropped.
public struct RunTimeline: Sendable, Equatable {
    public private(set) var events: [RunStreamEvent] = []
    private var seqs: Set<Int> = []

    public init() {}

    /// Adds an event unless it is already here. Returns whether it was added.
    @discardableResult
    public mutating func add(_ e: RunStreamEvent) -> Bool {
        if e.seq != 0 {
            if seqs.contains(e.seq) { return false }
            seqs.insert(e.seq)
        }
        events.append(e)
        return true
    }

    public var isEmpty: Bool { events.isEmpty }
    public var count: Int { events.count }
}

/// The web app's wording for runs and approvals.
public enum RunFormat {
    /// Loops have ids like `loop_…`.
    public static func isLoopId(_ id: String) -> Bool { id.hasPrefix("loop_") }

    /// The second line of a run row: "Inbox · 5m · $0.42" across chats, "5m · $0.42" in one chat's list.
    public static func rowSubline(_ run: RunDetail, chatTitle: String?, now: Date = Date()) -> String {
        let when = "\(Format.ago(run.createdAt, now: now)) · \(Format.usd(run.costUsd))"
        guard let chatTitle, !chatTitle.isEmpty else { return when }
        return "\(chatTitle) · \(when)"
    }

    /// Under a run's title: "5m · $0.42", and " · reconnecting" while its stream is down.
    public static func meta(_ run: RunDetail, reconnecting: Bool, now: Date = Date()) -> String {
        "\(Format.ago(run.createdAt, now: now)) · \(Format.usd(run.costUsd))" + (reconnecting ? " · reconnecting" : "")
    }

    /// A handoff: "Lead → Engineer: the first 80 characters of the task".
    public static func handoff(from: String, to: String, text: String?) -> String {
        let t = text ?? ""
        return "\(from) → \(to)" + (t.isEmpty ? "" : ": \(t.prefix(80))")
    }

    /// A status item: "failed: why".
    public static func status(_ item: RunItem) -> String {
        let t = item.text ?? ""
        return (item.status ?? "") + (t.isEmpty ? "" : ": \(t)")
    }

    /// A loop item: "Plan ready", "Goal achieved after loop 3" or "Loop 2/10 review", then ": text".
    public static func loopLine(_ item: RunItem) -> String {
        let l = item.loop
        let head: String
        if l?.phase == "plan" {
            head = "Plan ready"
        } else if l?.achieved == true {
            head = "Goal achieved after loop \(l?.n ?? 0)"
        } else {
            let n = l.map { String($0.n) } ?? "?"
            let max = l.map { String($0.maxLoops) } ?? "?"
            head = "Loop \(n)/\(max) \(l?.phase ?? "")"
        }
        let t = item.text ?? ""
        return head + (t.isEmpty ? "" : ": \(t)")
    }

    /// What a waiting approval asks: "Wants to run a command: why" for bash, "Wants to use <tool>: why" otherwise.
    public static func approvalAsk(tool: String, reason: String) -> String {
        (tool == "bash" ? "Wants to run a command" : "Wants to use \(tool)") + (reason.isEmpty ? "" : ": \(reason)")
    }

    /// The Activity segment: "Waiting for you · 3", or without a count when nothing waits.
    public static func waitingLabel(_ count: Int) -> String {
        count > 0 ? "Waiting for you · \(count)" : "Waiting for you"
    }
}

extension BackendClient {
    /// GET /runs, or GET /runs?chat=<id>: the newest 50 runs, newest first.
    public func runDetails(chatId: String? = nil) async throws -> [RunDetail] {
        try await send("GET", "runs", query: ["chat": chatId])
    }

    /// One run, found among the newest 50 as the web app does (the server has no GET /runs/:id); nil when it's older.
    public func runDetail(id: String) async throws -> RunDetail? {
        try await runDetails().first { $0.id == id }
    }

    /// POST /runs {chatId, prompt, budgetUsd?}: the team works on the machine in the background.
    public func startBackgroundRun(chatId: String, prompt: String, budgetUsd: Double?) async throws -> RunStarted {
        struct Body: Encodable { var chatId: String; var prompt: String; var budgetUsd: Double? }
        return try await send("POST", "runs", json: Body(chatId: chatId, prompt: prompt, budgetUsd: budgetUsd))
    }

    /// POST /loops {chatId, goal, maxLoops, budgetUsd?}: a Master plans and the team works in loops until the goal is met.
    public func startLoopRun(chatId: String, goal: String, maxLoops: Int, budgetUsd: Double?) async throws -> RunStarted {
        struct Body: Encodable { var chatId: String; var goal: String; var maxLoops: Int; var budgetUsd: Double? }
        return try await send("POST", "loops", json: Body(chatId: chatId, goal: goal, maxLoops: maxLoops, budgetUsd: budgetUsd))
    }

    /// POST /runs/:id/reply {text, mode}. A reply to a loop is a steer, whatever the mode.
    public func replyToRun(runId: String, text: String, mode: RunReplyMode) async throws {
        try await call("POST", "runs/\(runId)/reply", json: ["text": text, "mode": mode.rawValue])
    }

    /// POST /runs/:id/outcome {result, note?}: the user's verdict, for the Coach.
    public func rateRun(runId: String, _ result: RunVerdict, note: String? = nil) async throws {
        struct Body: Encodable { var result: String; var note: String? }
        try await call("POST", "runs/\(runId)/outcome", json: Body(result: result.rawValue, note: note))
    }

    /// GET /runs/:id/stream: every item so far, then the live ones, each with its seq. The server closes it when the
    /// run ends (at once for a run that isn't running); reconnect while the run is active.
    public func runEvents(runId: String) -> AsyncThrowingStream<RunStreamEvent, Error> {
        let inner = eventStream("runs/\(runId)/stream")
        return AsyncThrowingStream { c in
            let task = Task {
                do {
                    for try await m in inner {
                        if let e = RunStreamEvent.parse(m) { c.yield(e) }
                    }
                    c.finish()
                } catch {
                    c.finish(throwing: error)
                }
            }
            c.onTermination = { _ in task.cancel() }
        }
    }
}
