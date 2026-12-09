import XCTest
@testable import ForgeCore
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

final class BackendTests: XCTestCase {
    func testPairing() {
        let ok = BackendConfig.fromPairing("forge://pair?url=https://forge.example.workers.dev&token=abcdefghijklmnopqrstuvwxyz012345")
        XCTAssertEqual(ok?.baseURL.host, "forge.example.workers.dev")
        // the link printed by backend/scripts/pair.mjs percent-encodes the URL
        let encoded = BackendConfig.fromPairing("forge://pair?url=https%3A%2F%2Fforge-backend.x.workers.dev&token=abcDEF_-0123456789abcdefghijklmnop")
        XCTAssertEqual(encoded?.baseURL.absoluteString, "https://forge-backend.x.workers.dev")
        XCTAssertNil(BackendConfig.fromPairing("forge://pair?url=http://evil.example&token=abcdefghijklmnopqrstuvwxyz012345"), "plain http only for localhost")
        XCTAssertNil(BackendConfig.fromPairing("forge://pair?url=https://x.dev&token=short"))
        XCTAssertNil(BackendConfig.fromPairing("https://x.dev"))
    }

    func testRequestShape() throws {
        let client = BackendClient(config: BackendConfig(baseURL: URL(string: "https://w.dev")!, token: "t"))
        let r = client.request("GET", "brain/digest", query: ["bot": "b1", "chat": nil])
        XCTAssertEqual(r.url?.absoluteString, "https://w.dev/brain/digest?bot=b1")
        XCTAssertEqual(r.value(forHTTPHeaderField: "Authorization"), "Bearer t")
    }

    func testDecodesBackendRows() throws {
        let learning = """
        [{"id":"l1","bot_id":"eng","chat_id":null,"source":"coach","kind":"skill","action":"upsert","store":"skills","path":"/ship.md",
          "content":"x","prev_content":null,"memory_id":"m","version_id":"v","reason":"worked twice","status":"pending","created_at":"2026-12-01T00:00:00Z"}]
        """
        let rows = try BackendClient.decoder.decode([LearningRow].self, from: Data(learning.utf8))
        XCTAssertEqual(rows[0].botId, "eng")
        XCTAssertEqual(rows[0].status, "pending")

        let feed = #"[{"seq":3,"chatId":"c1","kind":"message","data":{"runId":"s","bot":"Lead","text":"done"},"at":"2026-12-01"}]"#
        let f = try BackendClient.decoder.decode([FeedRow].self, from: Data(feed.utf8))
        XCTAssertEqual(f[0].data["text"]?.string, "done")

        let routines = #"[{"id":"r1","chat_id":"c1","bot_id":null,"solo_bot_id":null,"deployment_id":"d","name":"Daily","cron":"0 9 * * *","timezone":"UTC","prompt":"p","paused":1,"created_at":"x"}]"#
        let r = try BackendClient.decoder.decode([RoutineRow].self, from: Data(routines.utf8))
        XCTAssertTrue(r[0].isPaused)

        let digest = #"{"skillsIndex":"- a","memories":[{"store":"you","path":"/p.md","content":"tabs"}]}"#
        let d = try BackendClient.decoder.decode(Digest.self, from: Data(digest.utf8))
        XCTAssertEqual(d.memories.first?.content, "tabs")
    }

    func testDecodesProviderAndHealth() throws {
        let settings = #"{"kind":"openai","baseUrl":"https://openrouter.ai/api/v1","models":{"fast":"a/small","build":"a/mid","deep":"a/mid"},"hasKey":true,"subscription":true,"allowPrivate":false}"#
        let s = try BackendClient.decoder.decode(ProviderSettings.self, from: Data(settings.utf8))
        XCTAssertEqual(s.kind, .openai)
        XCTAssertTrue(s.models.isComplete)
        XCTAssertTrue(s.subscription)

        let health = #"{"ok":true,"apiKey":true,"push":false,"provider":{"kind":"openai","host":"openrouter.ai","models":{"fast":"a/small","build":"a/mid","deep":"a/mid"}},"subscription":false}"#
        let h = try BackendClient.decoder.decode(Health.self, from: Data(health.utf8))
        XCTAssertEqual(h.provider?.summary, "openrouter.ai · a/small, a/mid")
        let claude = #"{"ok":true,"apiKey":true,"push":false,"provider":{"kind":"anthropic","host":"api.anthropic.com","models":{"fast":"","build":"","deep":""}}}"#
        XCTAssertEqual(try BackendClient.decoder.decode(Health.self, from: Data(claude.utf8)).provider?.summary, "Claude")
        // older servers don't send provider fields
        XCTAssertNil(try BackendClient.decoder.decode(Health.self, from: Data(#"{"ok":true,"apiKey":false,"push":false}"#.utf8)).provider)
    }

    func testDecodesSafetyAndNotices() throws {
        let health = #"{"ok":true,"apiKey":true,"push":false,"halted":true,"spend":{"hourUsd":1.234,"dayUsd":0.004,"subscriptionDayUsd":0,"limits":{"dailyUsd":20,"hourlyUsd":0,"maxConcurrentRuns":3},"blocked":null}}"#
        let h = try BackendClient.decoder.decode(Health.self, from: Data(health.utf8))
        XCTAssertEqual(h.halted, true)
        XCTAssertEqual(h.spend?.hourLine, "$1.23")
        XCTAssertEqual(h.spend?.dayLine, "<$0.01 of $20.00")
        XCTAssertNil(h.spend?.blocked)
        let rows = try BackendClient.decoder.decode([FeedRow].self, from: Data(#"[{"seq":9,"chatId":null,"kind":"notice","data":{"id":"cap_1","text":"The hourly spend cap ($5) is reached."},"at":"2026-12-09T00:00:00Z"}]"#.utf8))
        XCTAssertEqual(FeedMapper.map(rows, bots: []), [.notice(id: "cap_1", text: "The hourly spend cap ($5) is reached.")])
        XCTAssertEqual(ReplyMode.allCases.map(\.rawValue), ["queue", "interrupt", "steer"])
    }

    func testDecodesAutomations() throws {
        let routines = try BackendClient.decoder.decode([RoutineRow].self, from: Data(#"[{"id":"rtn_1","chat_id":"c1","bot_id":"b1","solo_bot_id":null,"name":"Check deploy","cron":"","timezone":"UTC","prompt":"p","budget_usd":null,"paused":0,"last_fired":null,"created_at":"2026-12-09T00:00:00Z","run_at":"2026-12-09T01:00:00.000Z","created_by":"agent","continue_thread":1,"last_run_id":null,"source_run_id":"run_1","upcoming":["2026-12-09T01:00:00.000Z"]}]"#.utf8))
        XCTAssertTrue(routines[0].madeByBot)
        XCTAssertEqual(routines[0].runAt, "2026-12-09T01:00:00.000Z")
        XCTAssertEqual(routines[0].upcoming?.count, 1)

        let hb = try BackendClient.decoder.decode(Heartbeat.self, from: Data(##"{"every":"1h","activeStart":8,"activeEnd":22,"timezone":"UTC","budgetUsd":0.5,"botId":null,"routineId":"rtn_2","upcoming":["2026-12-09T08:07:00.000Z"],"lastRun":{"id":"run_9","status":"done","at":"2026-12-09T07:07:30.000Z","quiet":true},"file":"/workspace/HEARTBEAT.md","template":"# Heartbeat"}"##.utf8))
        XCTAssertEqual(hb.every, .hour)
        XCTAssertEqual(hb.summary, "Every hour, 08:00–22:00")
        XCTAssertTrue(hb.lastLine?.hasSuffix("all clear") == true)
        let sent = try JSONValue.parse(BackendClient.encoder.encode(Heartbeat(every: .halfHour, timezone: "Europe/Berlin")))
        XCTAssertEqual(sent["every"]?.string, "30m")
        XCTAssertEqual(sent["timezone"]?.string, "Europe/Berlin")

        let created = try BackendClient.decoder.decode(TriggerCreated.self, from: Data(#"{"trigger":{"id":"hook_1","chat_id":"c1","solo_bot_id":null,"name":"PRs","kind":"github","prompt":"Review","events":["pull_request.closed"],"enabled":1,"budget_usd":null,"rate_per_hour":30,"fired":0,"last_fired":null,"created_at":"x","url":"https://f.example/hooks/hook_1","recent":0},"secret":"s3cret"}"#.utf8))
        XCTAssertTrue(created.trigger.isGitHub && created.trigger.isEnabled)
        XCTAssertEqual(created.trigger.ratePerHour, 30)
        XCTAssertEqual(created.secret, "s3cret")
        XCTAssertEqual(NewTrigger.parseEvents("push, pull_request.closed\n"), ["push", "pull_request.closed"])
        XCTAssertNil(NewTrigger.parseEvents("  "))
    }

    func testBotNotifyLandsInItsChat() throws {
        let bots = [Bot(id: "b1", name: "Builder", role: "r", mode: .fast)]
        let rows = try BackendClient.decoder.decode([FeedRow].self, from: Data(#"[{"seq":4,"chatId":"c1","kind":"notice","data":{"id":"ntf_1","bot":"Builder","title":"Deploy failed","body":"Rolled back.","text":"Builder: Deploy failed"},"at":"2026-12-09T00:00:00Z"}]"#.utf8))
        guard case .entry(let chatId, let entry)? = FeedMapper.map(rows, bots: bots).first else { return XCTFail("expected a chat entry") }
        XCTAssertEqual(chatId, "c1")
        XCTAssertEqual(entry.botId, "b1")
        XCTAssertEqual(entry.text, "🔔 Deploy failed\nRolled back.")
    }

    func testDecodesGoals() throws {
        let json = #"[{"id":"goal_1","chat_id":"c1","title":"Faster homepage","outcome":null,"metric":"p95 load","unit":"ms","target":800,"direction":"down","cadence":"0 9 * * 1","timezone":"UTC","budget_usd":null,"value":900,"status":"active","routine_id":"rtn_1","created_at":"2026-12-01T00:00:00Z","updated_at":"2026-12-09T00:00:00Z","history":[{"at":"2026-12-09T00:00:00Z","value":900,"evidence":"lighthouse","run_id":"run_2","bot":"Builder"},{"at":"2026-12-01T00:00:00Z","value":1200,"evidence":"lighthouse","run_id":null,"bot":null}]}]"#
        let goals = try BackendClient.decoder.decode([Goal].self, from: Data(json.utf8))
        let g = try XCTUnwrap(goals.first)
        XCTAssertEqual(g.chatId, "c1")
        XCTAssertEqual(g.direction, .down)
        XCTAssertEqual(g.history.first?.runId, "run_2")
        XCTAssertEqual(g.progressLine, "p95 load: 900 ms (target 800 ms, lower is better)")
        XCTAssertEqual(g.progress ?? 0, 0.75, accuracy: 0.001)
        XCTAssertEqual(g.cadenceLabel, "Mondays at 9:00")
        let patch = try JSONValue.parse(BackendClient.encoder.encode(GoalPatch(status: .paused)))
        XCTAssertEqual(patch, .object(["status": .string("paused")]), "unset fields are left out")
    }

    func testChatNoticesAndCloudMessagesCarryWhatTheAppNeeds() throws {
        let bots = [Bot(id: "b1", name: "Builder", role: "r", mode: .fast)]
        let rows = try BackendClient.decoder.decode([FeedRow].self, from: Data(#"[{"seq":5,"chatId":"c1","kind":"notice","data":{"id":"dream_1","text":"🌙 Overnight the team reviewed 2 runs"},"at":"2026-12-09T04:17:00Z"},{"seq":6,"chatId":"c1","kind":"message","data":{"runId":"run_9","bot":"Builder","text":"Done."},"at":"2026-12-09T04:18:00Z"},{"seq":7,"chatId":"c1","kind":"outcome","data":{"runId":"run_9"},"at":"2026-12-09T04:19:00Z"}]"#.utf8))
        let effects = FeedMapper.map(rows, bots: bots)
        XCTAssertEqual(effects.count, 2)
        guard case .entry(_, let note) = effects[0], case .entry(_, let msg) = effects[1] else { return XCTFail("expected entries") }
        XCTAssertEqual(note.kind, .note)
        XCTAssertTrue(note.text.hasPrefix("🌙"))
        XCTAssertEqual(msg.runId, "run_9")
    }

    func testBotEncodesLikeBackendRecord() throws {
        let bot = Bot(id: "b", name: "Eng", role: "code", mode: .deep)
        let json = try JSONValue.parse(BackendClient.encoder.encode(bot))
        XCTAssertEqual(json["mode"]?.string, "deep")
        XCTAssertEqual(json["webSearch"], true)
        XCTAssertEqual(json["learning"]?["skills"]?.string, "ask")
    }

    func testUpstreamErrorsAreTold() throws {
        let resp = HTTPURLResponse(url: URL(string: "https://w.dev")!, statusCode: 401, httpVersion: nil, headerFields: nil)!
        XCTAssertThrowsError(try BackendClient.check(Data(#"{"error":"invalid x-api-key","upstream":true}"#.utf8), resp)) { e in
            XCTAssertEqual((e as? BackendError)?.upstream, true)
            XCTAssertTrue((e as? LocalizedError)?.errorDescription?.contains("API key") == true)
        }
        XCTAssertThrowsError(try BackendClient.check(Data(#"{"error":"unauthorized"}"#.utf8), resp)) { e in
            XCTAssertTrue((e as? LocalizedError)?.errorDescription?.contains("app token") == true)
        }
    }

    func testToolHostDescriptions() throws {
        func row(_ status: String) throws -> LearningRow {
            try BackendClient.decoder.decode(LearningRow.self, from: Data(#"{"id":"1","source":"bot","kind":"memory","action":"upsert","store":"you","path":"/p","status":"\#(status)","reason":"contains a secret","created_at":"x"}"#.utf8))
        }
        XCTAssertEqual(BackendToolHost.describe(try row("applied"), applied: "Saved."), "Saved.")
        XCTAssertTrue(BackendToolHost.describe(try row("pending"), applied: "").contains("approves"))
        XCTAssertTrue(BackendToolHost.describe(try row("rejected"), applied: "").contains("contains a secret"))
    }
}
