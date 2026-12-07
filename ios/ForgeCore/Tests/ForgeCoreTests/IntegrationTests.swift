import XCTest
@testable import ForgeCore

/// Runs against a real backend when FORGE_BACKEND_URL and FORGE_APP_TOKEN are set (e.g. `npm run dev`).
/// With FORGE_LIVE=1 it also sends one tiny Fast-mode message through the proxy (costs a fraction of a cent).
final class IntegrationTests: XCTestCase {
    var client: BackendClient!

    override func setUpWithError() throws {
        let env = ProcessInfo.processInfo.environment
        guard let u = env["FORGE_BACKEND_URL"], let url = URL(string: u), let token = env["FORGE_APP_TOKEN"] else {
            throw XCTSkip("set FORGE_BACKEND_URL and FORGE_APP_TOKEN to run")
        }
        client = BackendClient(config: BackendConfig(baseURL: url, token: token))
    }

    func testHealthFeedAndDevices() async throws {
        let health = try await client.health()
        XCTAssertTrue(health.ok)
        let feed = try await client.feed(since: 0)
        XCTAssertNotNil(feed)
        try await client.registerDevice(token: String(repeating: "ab", count: 32))
    }

    func testWrongTokenIsRejected() async throws {
        let bad = BackendClient(config: BackendConfig(baseURL: client.config.baseURL, token: "wrong-token-wrong-token-wrong"))
        do {
            _ = try await bad.health()
            XCTFail("expected 401")
        } catch let e as BackendError {
            XCTAssertEqual(e.status, 401)
        }
    }

    func testStreamingProxy() async throws {
        let live = ProcessInfo.processInfo.environment["FORGE_LIVE"] == "1"
        let bot = Bot(name: "Probe", role: "Answers in one word", mode: .fast, webSearch: false)
        let chat = ChatInfo(title: "probe", botIds: [bot.id])
        let orch = Orchestrator(transport: URLSessionTransport(client: client), host: nil)
        var events: [OrchestratorEvent] = []
        for try await e in orch.respond(chat: chat, bots: [bot], entries: [ThreadEntry(kind: .user, text: "Reply with the single word: pong")], digests: [:]) {
            events.append(e)
        }
        guard case .turnFinished(let entry)? = events.last else { return XCTFail("no reply: \(events)") }
        if !live {
            // a local dev backend has a placeholder key: the user must see that the API key is the problem
            XCTAssertNil(entry.turn)
            XCTAssertTrue(entry.text.contains("API key"), entry.text)
            return
        }
        XCTAssertTrue(entry.text.lowercased().contains("pong"), entry.text)
        XCTAssertEqual(entry.turn?.stopReason, "end_turn")
    }
}
