import XCTest
@testable import ForgeCore
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

/// Background runs, loops and the approvals inbox, with JSON shaped as the server sends it (server/src/index.ts,
/// agents.ts, loops.ts, approvals.ts).
final class RunsAPITests: XCTestCase {
    // GET /runs: `SELECT * FROM runs`, every column.
    static let runsJSON = """
    [{"id":"loop_0a1b2c3d4e5f6a7b","chat_id":"c_team","bot_id":"b_lead","solo_bot_id":null,"kind":"loop","status":"limit",
      "title":"Ship the landing page","session_id":null,"cost_usd":1.2345,"created_at":"2026-12-10T09:00:00.000Z",
      "finished_at":"2026-12-10T09:30:00.000Z","priority":0,"attempts":0,"input":null,"trigger_id":null,"score":null,
      "flags":null,"outcome":null,"started_by":null},
     {"id":"run_1122334455667788","chat_id":"c_solo","bot_id":"b_eng","solo_bot_id":"b_eng","kind":"run","status":"done",
      "title":"","session_id":"s1","cost_usd":0,"created_at":"2026-12-10T08:00:00.000Z","finished_at":"2026-12-10T08:05:00.000Z",
      "priority":0,"attempts":1,"input":"{\\"prompt\\":\\"x\\"}","trigger_id":null,"score":0.8,"flags":null,
      "outcome":"{\\"result\\":\\"bad\\",\\"note\\":\\"not \\\\\\"good\\\\\\" at all\\",\\"source\\":\\"user\\",\\"at\\":\\"2026-12-10T08:06:00.000Z\\"}",
      "started_by":"b_lead"},
     {"id":"run_q","chat_id":"c_solo","bot_id":null,"kind":"routine","status":"queued","title":null,"cost_usd":0,"created_at":"2026-12-10 07:00:00"}]
    """

    func testDecodesRunsAsTheServerListsThem() throws {
        let runs = try BackendClient.decoder.decode([RunDetail].self, from: Data(Self.runsJSON.utf8))
        XCTAssertEqual(runs.count, 3)

        let loop = runs[0]
        XCTAssertEqual(loop.chatId, "c_team")
        XCTAssertEqual(loop.botId, "b_lead")
        XCTAssertTrue(loop.isLoop)
        XCTAssertFalse(loop.isActive, "limit is over")
        XCTAssertEqual(loop.costUsd, 1.2345, accuracy: 0.00001)
        XCTAssertEqual(loop.name, "Ship the landing page")
        XCTAssertEqual(loop.finishedAt, "2026-12-10T09:30:00.000Z")
        XCTAssertFalse(loop.hasOutcome(.good))

        let run = runs[1]
        XCTAssertEqual(run.name, "run_1122334455667788", "an empty title shows the id")
        XCTAssertEqual(run.startedBy, "b_lead")
        XCTAssertTrue(run.hasOutcome(.bad))
        XCTAssertFalse(run.hasOutcome(.good), "the note's words don't count, only the result")

        let queued = runs[2]
        XCTAssertTrue(queued.isActive)
        XCTAssertNil(queued.title)
        XCTAssertNil(queued.outcome)
        XCTAssertFalse(queued.isLoop)
    }

    func testRunDecodingIsLenient() throws {
        let odd = #"[{"id":"run_x","status":"paused","cost_usd":"n/a","title":42,"brand_new_field":{"a":1}}]"#
        let r = try BackendClient.decoder.decode([RunDetail].self, from: Data(odd.utf8))[0]
        XCTAssertEqual(r.id, "run_x")
        XCTAssertEqual(r.chatId, "")
        XCTAssertEqual(r.kind, "run")
        XCTAssertEqual(r.costUsd, 0)
        XCTAssertNil(r.title)
        XCTAssertEqual(r.name, "run_x")
        XCTAssertFalse(r.isActive)
    }

    func testActiveStatusesMatchTheWebApp() {
        for s in ["running", "waiting", "queued"] { XCTAssertTrue(RunDetail(id: "r", chatId: "c", status: s, createdAt: "").isActive, s) }
        for s in ["done", "failed", "budget", "stopped", "limit", "paused"] { XCTAssertFalse(RunDetail(id: "r", chatId: "c", status: s, createdAt: "").isActive, s) }
        XCTAssertTrue(RunDetail(id: "loop_1", chatId: "c", kind: "run", status: "done", createdAt: "").isLoop, "a loop id is a loop")
    }

    func testDecodesStartAnswers() throws {
        let run = try BackendClient.decoder.decode(RunStarted.self, from: Data(#"{"runId":"run_abc","status":"queued"}"#.utf8))
        XCTAssertEqual(run.newRunId, "run_abc")
        XCTAssertEqual(run.status, "queued")
        let loop = try BackendClient.decoder.decode(RunStarted.self, from: Data(#"{"runId":"loop_abc"}"#.utf8))
        XCTAssertEqual(loop.newRunId, "loop_abc")
        let old = try BackendClient.decoder.decode(RunStarted.self, from: Data(#"{"id":"run_old"}"#.utf8))
        XCTAssertEqual(old.newRunId, "run_old")
        let none = try BackendClient.decoder.decode(RunStarted.self, from: Data(#"{"ok":true}"#.utf8))
        XCTAssertNil(none.newRunId)
    }

    // GET /runs/:id/stream: `id: <seq>\ndata: <FeedItem>\n\n`, a `: ping` comment every 15 s, closed when the run ends.
    static let streamText = """
    id: 1
    data: {"id":"go_1","kind":"status","status":"running","at":"2026-12-10T09:00:00.000Z"}

    id: 2
    data: {"id":"u1-0","kind":"message","bot":"Lead","text":"Looking at **the repo**.","at":"2026-12-10T09:00:01.000Z"}

    : ping

    id: 3
    data: {"id":"u1-1","kind":"handoff","bot":"Lead","to":"Engineer","text":"Fix the failing test in src/app.ts and run the whole suite again, then report back with the numbers","at":"x"}

    id: 4
    data: {"id":"u1-2","kind":"activity","bot":"Engineer","text":"📄 Read src/app.ts","at":"x"}

    id: 5
    data: {"id":"apr_1","kind":"approval","bot":"Lead","toolUseId":"apr_1","text":"Pushes to a remote: git push origin main","at":"x"}

    id: 6
    data: {"id":"lp_1","kind":"loop","bot":"Master","text":"Tests pass.","at":"x","loop":{"phase":"review","n":2,"maxLoops":5,"checklist":[{"item":"Tests pass","done":true,"evidence":"12 passed"}],"achieved":false,"spentUsd":0.4,"budgetUsd":5}}

    id: 7
    data: {"id":"u2-0","kind":"future_kind","text":"?"}

    id: 8
    data: {"id":"end_1","kind":"status","status":"failed","text":"The model refused","at":"x"}


    """

    func testParsesTheRunStreamWithSeqs() throws {
        let events = Self.parse(Self.streamText)
        XCTAssertEqual(events.map(\.seq), [1, 2, 3, 4, 5, 6, 7, 8])
        XCTAssertEqual(events[1].item.kind, "message")
        XCTAssertEqual(events[1].item.bot, "Lead")
        XCTAssertEqual(events[4].item.toolUseId, "apr_1")
        XCTAssertEqual(events[5].item.loop?.n, 2)
        XCTAssertEqual(events[6].item.kind, "future_kind", "unknown kinds still decode; the screen skips them")
        XCTAssertEqual(events[1].id, "2-u1-0")
    }

    func testTimelineDropsTheReplayOfAReconnect() {
        var t = RunTimeline()
        for e in Self.parse(Self.streamText) { t.add(e) }
        XCTAssertEqual(t.count, 8)
        // a reconnect replays everything from the start, then the new item
        let again = Self.parse(Self.streamText + "id: 9\ndata: {\"id\":\"m9\",\"kind\":\"message\",\"text\":\"new\"}\n\n")
        var added = 0
        for e in again where t.add(e) { added += 1 }
        XCTAssertEqual(added, 1)
        XCTAssertEqual(t.events.map(\.seq), Array(1...9))
        // without a seq nothing can be told apart: kept, as on the web
        XCTAssertTrue(t.add(RunStreamEvent(seq: 0, item: t.events[0].item)))
        XCTAssertTrue(t.add(RunStreamEvent(seq: 0, item: t.events[0].item)))
        XCTAssertEqual(t.count, 11)
    }

    func testRunItemWordingMatchesTheWebApp() {
        let items = Self.parse(Self.streamText).map(\.item)
        XCTAssertEqual(RunFormat.handoff(from: "Lead", to: "Engineer", text: items[2].text),
                       "Lead → Engineer: Fix the failing test in src/app.ts and run the whole suite again, then report ba")
        XCTAssertEqual(RunFormat.handoff(from: "Lead", to: "Engineer", text: nil), "Lead → Engineer")
        XCTAssertEqual(RunFormat.status(items[0]), "running")
        XCTAssertEqual(RunFormat.status(items[7]), "failed: The model refused")
        XCTAssertEqual(RunFormat.loopLine(items[5]), "Loop 2/5 review: Tests pass.")

        func loopItem(_ loop: String, text: String = "") -> RunItem {
            let json = #"{"id":"l","kind":"loop","text":"\#(text)","loop":\#(loop)}"#
            return try! BackendClient.decoder.decode(RunItem.self, from: Data(json.utf8))
        }
        XCTAssertEqual(RunFormat.loopLine(loopItem(#"{"phase":"plan","n":0,"maxLoops":5}"#, text: "3 checks")), "Plan ready: 3 checks")
        XCTAssertEqual(RunFormat.loopLine(loopItem(#"{"phase":"review","n":3,"maxLoops":5,"achieved":true}"#)), "Goal achieved after loop 3")
        XCTAssertEqual(RunFormat.loopLine(loopItem(#"{"phase":"start","n":1,"maxLoops":5}"#)), "Loop 1/5 start")
        // a loop item the server sent half of still decodes
        XCTAssertEqual(RunFormat.loopLine(loopItem(#"{"phase":"review"}"#)), "Loop 0/0 review")
    }

    func testRowAndMetaLines() {
        let now = Format.date("2026-12-10T09:10:00.000Z")!
        let r = RunDetail(id: "run_1", chatId: "c", status: "running", costUsd: 0.4211, createdAt: "2026-12-10T09:05:00.000Z")
        XCTAssertEqual(RunFormat.rowSubline(r, chatTitle: "Inbox", now: now), "Inbox · 5m · $0.42")
        XCTAssertEqual(RunFormat.rowSubline(r, chatTitle: nil, now: now), "5m · $0.42")
        XCTAssertEqual(RunFormat.meta(r, reconnecting: false, now: now), "5m · $0.42")
        XCTAssertEqual(RunFormat.meta(r, reconnecting: true, now: now), "5m · $0.42 · reconnecting")
        XCTAssertEqual(RunFormat.waitingLabel(0), "Waiting for you")
        XCTAssertEqual(RunFormat.waitingLabel(3), "Waiting for you · 3")
        XCTAssertEqual(RunReplyMode.allCases.map(\.label), ["Steer now", "After this step", "Interrupt"])
        XCTAssertEqual(RunReplyMode.allCases.map(\.rawValue), ["steer", "queue", "interrupt"])
    }

    // GET /approvals?status=pending: `SELECT * FROM approvals`, with decided_by from a later migration.
    func testDecodesTheApprovalsInbox() throws {
        let json = """
        [{"id":"apr_1","chat_id":"c_team","run_id":"run_1","bot_id":"b_eng","tool":"bash","command":"git push --force origin main",
          "reason":"Rewrites history on a remote","status":"pending","created_at":"2026-12-10T09:00:00.000Z","decided_at":null,"decided_by":null},
         {"id":"apr_2","chat_id":"c_solo","run_id":null,"bot_id":null,"tool":"mcp__gmail__send","command":"{\\"to\\":\\"x\\"}",
          "reason":"","status":"pending","created_at":"2026-12-10T09:01:00.000Z","decided_at":null}]
        """
        let rows = try BackendClient.decoder.decode([ApprovalRow].self, from: Data(json.utf8))
        XCTAssertEqual(rows.map(\.runId), ["run_1", nil])
        XCTAssertTrue(rows[0].isPending)
        XCTAssertEqual(RunFormat.approvalAsk(tool: rows[0].tool, reason: rows[0].reason), "Wants to run a command: Rewrites history on a remote")
        XCTAssertEqual(RunFormat.approvalAsk(tool: rows[1].tool, reason: rows[1].reason), "Wants to use mcp__gmail__send")

        // POST /approvals/:id answers with the row, decided
        let decided = #"{"id":"apr_1","chat_id":"c_team","run_id":"run_1","bot_id":"b_eng","tool":"bash","command":"ls","reason":"r","status":"allowed","created_at":"x","decided_at":null,"decided_by":null}"#
        XCTAssertEqual(try BackendClient.decoder.decode(ApprovalRow.self, from: Data(decided.utf8)).status, "allowed")
    }

    // MARK: - requests, as the web app sends them

    func testRequestsMatchTheWebApp() async throws {
        let (client, log) = Self.mockClient { req in
            switch (req.httpMethod ?? "", req.url?.path ?? "") {
            case ("GET", "/runs"): return (200, Self.runsJSON)
            case ("POST", "/runs"): return (200, #"{"runId":"run_new","status":"queued"}"#)
            case ("POST", "/loops"): return (200, #"{"runId":"loop_new"}"#)
            case ("POST", "/runs/run_1/reply"): return (200, #"{"ok":true,"mode":"steer"}"#)
            case ("POST", "/runs/loop_1/reply"): return (200, #"{"ok":true,"when":"next review"}"#)
            case ("POST", "/runs/run_1/outcome"): return (200, #"{"ok":true,"outcome":{"result":"good","source":"user","at":"x"}}"#)
            case ("POST", "/runs/run_1/stop"), ("POST", "/runs/run_1/confirm"), ("POST", "/loops/loop_1/pause"), ("POST", "/loops/loop_1/resume"):
                return (200, #"{"ok":true}"#)
            case ("GET", "/loops/loop_1"): return (200, Self.loopJSON)
            default: return (404, #"{"error":"not found"}"#)
            }
        }

        let all = try await client.runDetails()
        XCTAssertEqual(all.count, 3)
        _ = try await client.runDetails(chatId: "c_team")
        XCTAssertEqual(log.last?.url?.query, "chat=c_team")
        let one = try await client.runDetail(id: "run_1122334455667788")
        XCTAssertEqual(one?.chatId, "c_solo")
        let missing = try await client.runDetail(id: "run_older")
        XCTAssertNil(missing, "a run older than the newest 50 isn't found, as on the web")

        let started = try await client.startBackgroundRun(chatId: "c_team", prompt: "Write the report", budgetUsd: 2)
        XCTAssertEqual(started.newRunId, "run_new")
        XCTAssertEqual(try log.json(), ["budgetUsd": 2, "chatId": "c_team", "prompt": "Write the report"])
        _ = try await client.startBackgroundRun(chatId: "c_team", prompt: "p", budgetUsd: nil)
        XCTAssertEqual(try log.json(), ["chatId": "c_team", "prompt": "p"], "no budget: left out, as `Number(x) || undefined`")

        let loop = try await client.startLoopRun(chatId: "c_team", goal: "Ship it", maxLoops: 5, budgetUsd: 5)
        XCTAssertEqual(loop.newRunId, "loop_new")
        XCTAssertEqual(try log.json(), ["budgetUsd": 5, "chatId": "c_team", "goal": "Ship it", "maxLoops": 5])
        let loopId = try await client.startLoop(chatId: "c_team", goal: "g", maxLoops: 3, budgetUsd: 1.5)
        XCTAssertEqual(loopId, "loop_new")
        XCTAssertEqual(try log.json(), ["budgetUsd": 1.5, "chatId": "c_team", "goal": "g", "maxLoops": 3])

        try await client.replyToRun(runId: "run_1", text: "Use tabs", mode: .interrupt)
        XCTAssertEqual(try log.json(), ["mode": "interrupt", "text": "Use tabs"])
        try await client.replyToRun(runId: "loop_1", text: "Faster", mode: .steer)
        XCTAssertEqual(try log.json(), ["mode": "steer", "text": "Faster"])

        try await client.rateRun(runId: "run_1", .good)
        XCTAssertEqual(try log.json(), ["result": "good"])
        try await client.rateRun(runId: "run_1", .bad, note: "Wrong file")
        XCTAssertEqual(try log.json(), ["note": "Wrong file", "result": "bad"])

        try await client.stop(runId: "run_1")
        XCTAssertEqual(log.last?.httpMethod, "POST")
        XCTAssertEqual(log.last?.url?.path, "/runs/run_1/stop")
        try await client.confirm(runId: "run_1", toolUseId: "apr_1", allow: false)
        XCTAssertEqual(try log.json(), ["allow": false, "toolUseId": "apr_1"])
        try await client.pauseLoop(runId: "loop_1")
        XCTAssertEqual(log.last?.url?.path, "/loops/loop_1/pause")
        try await client.resumeLoop(runId: "loop_1", extraLoops: 3)
        XCTAssertEqual(try log.json(), ["extraLoops": 3], "the web sends only extraLoops")

        let state = try await client.loop(runId: "loop_1")
        XCTAssertEqual(state.progressLine, "Loop 5/5 · $1.23 of $5.00 · paused")

        do {
            _ = try await client.rateRun(runId: "run_404", .good)
            XCTFail("expected 404")
        } catch let e as BackendError {
            XCTAssertEqual(e.status, 404)
            XCTAssertEqual(e.message, "not found")
        }
        XCTAssertTrue(log.all.allSatisfy { $0.value(forHTTPHeaderField: "Authorization") == "Bearer tok" })
    }

    func testRunEventsReadTheStream() async throws {
        let (client, log) = Self.mockClient { req in
            req.url?.path == "/runs/run_1/stream" ? (200, Self.streamText) : (404, #"{"error":"run not found"}"#)
        }
        var t = RunTimeline()
        for try await e in client.runEvents(runId: "run_1") { t.add(e) }
        XCTAssertEqual(t.events.map(\.seq), Array(1...8))
        XCTAssertEqual(log.last?.value(forHTTPHeaderField: "Accept"), "text/event-stream")
        XCTAssertNil(log.last?.url?.query, "no ?after: the server replays everything")

        do {
            for try await _ in client.runEvents(runId: "run_gone") {}
            XCTFail("expected 404")
        } catch let e as BackendError {
            XCTAssertEqual(e.status, 404)
        }
    }

    // MARK: - loops

    // GET /loops/:id (loops.ts loopView)
    static let loopJSON = """
    {"runId":"loop_1","chatId":"c_team","status":"paused","goal":"Ship the landing page","maxLoops":5,"budgetUsd":5,"loop":5,
     "spentUsd":1.2345,"checklist":[{"item":"Page builds","done":true,"evidence":"npm run build passed"},{"item":"Deployed","done":false,"evidence":""}],
     "next":null,"paused":true,"pendingSteers":0,"active":false}
    """

    func testLoopCardWording() throws {
        var s = try BackendClient.decoder.decode(LoopState.self, from: Data(Self.loopJSON.utf8))
        XCTAssertEqual(s.progressLine, "Loop 5/5 · $1.23 of $5.00 · paused")
        XCTAssertEqual(s.checklist.map(\.done), [true, false])
        XCTAssertEqual(s.checklist[0].evidence, "npm run build passed")
        XCTAssertNil(s.next)
        XCTAssertFalse(LoopFormat.canPause(s, runStatus: "running"), "already paused")
        XCTAssertTrue(LoopFormat.canResumeWithMoreLoops(s, runStatus: "paused"))
        s.paused = false
        XCTAssertEqual(s.progressLine, "Loop 5/5 · $1.23 of $5.00")
        XCTAssertTrue(LoopFormat.canPause(s, runStatus: "running"))
        XCTAssertFalse(LoopFormat.canPause(s, runStatus: "done"))
        XCTAssertTrue(LoopFormat.canResumeWithMoreLoops(s, runStatus: "limit"))
        XCTAssertFalse(LoopFormat.canResumeWithMoreLoops(s, runStatus: "done"))
    }

    // MARK: - helpers

    static func parse(_ text: String) -> [RunStreamEvent] {
        var p = SSEParser()
        var out: [RunStreamEvent] = []
        for line in text.components(separatedBy: "\n") {
            if let m = p.message(line), let e = RunStreamEvent.parse(m) { out.append(e) }
        }
        return out
    }

    final class RequestLog: @unchecked Sendable {
        private let lock = NSLock()
        private var requests: [URLRequest] = []
        private var bodies: [Data?] = []
        func add(_ r: URLRequest, _ body: Data?) { lock.lock(); requests.append(r); bodies.append(body); lock.unlock() }
        var all: [URLRequest] { lock.lock(); defer { lock.unlock() }; return requests }
        var last: URLRequest? { all.last }
        /// The last request's JSON body.
        func json() throws -> JSONValue {
            lock.lock(); defer { lock.unlock() }
            return try JSONValue.parse(try XCTUnwrap(bodies.last ?? nil, "no body"))
        }
    }

    static func mockClient(_ handler: @escaping @Sendable (URLRequest) -> (Int, String)) -> (BackendClient, RequestLog) {
        let log = RequestLog()
        RunsMockProtocol.install(handler: handler, log: log)
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [RunsMockProtocol.self]
        let client = BackendClient(config: BackendConfig(baseURL: URL(string: "https://forge.test")!, token: "tok"), session: URLSession(configuration: config))
        return (client, log)
    }
}

/// Answers every request from a handler, and keeps what was sent.
final class RunsMockProtocol: URLProtocol {
    private static let lock = NSLock()
    nonisolated(unsafe) private static var handler: (@Sendable (URLRequest) -> (Int, String))?
    nonisolated(unsafe) private static var log: RunsAPITests.RequestLog?

    static func install(handler: @escaping @Sendable (URLRequest) -> (Int, String), log: RunsAPITests.RequestLog) {
        lock.lock(); self.handler = handler; self.log = log; lock.unlock()
    }

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

    override func startLoading() {
        Self.lock.lock()
        let handler = Self.handler, log = Self.log
        Self.lock.unlock()
        let body = request.httpBody ?? Self.read(request.httpBodyStream)
        log?.add(request, body)
        let (status, text) = handler?(request) ?? (500, #"{"error":"no handler"}"#)
        let type = text.hasPrefix("id:") ? "text/event-stream" : "application/json"
        let resp = HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: "HTTP/1.1", headerFields: ["Content-Type": type])!
        client?.urlProtocol(self, didReceive: resp, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: Data(text.utf8))
        client?.urlProtocolDidFinishLoading(self)
    }

    override func stopLoading() {}

    private static func read(_ stream: InputStream?) -> Data? {
        guard let stream else { return nil }
        stream.open()
        defer { stream.close() }
        var data = Data()
        var buf = [UInt8](repeating: 0, count: 4096)
        while stream.hasBytesAvailable {
            let n = stream.read(&buf, maxLength: buf.count)
            if n <= 0 { break }
            data.append(buf, count: n)
        }
        return data.isEmpty ? nil : data
    }
}
