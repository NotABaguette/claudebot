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
