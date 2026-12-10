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

    func testProviderSettingsAreValidatedBeforeSaving() async throws {
        let before = try await client.providerSettings()
        do {
            try await client.setProvider(kind: .openai, baseUrl: "https://10.1.2.3/v1", apiKey: "k", models: TierModels(fast: "a", build: "b", deep: "c"))
            XCTFail("expected 400")
        } catch let e as BackendError {
            XCTAssertEqual(e.status, 400)
            if !before.allowPrivate { XCTAssertTrue(e.message.contains("private"), e.message) }
        }
        do {
            try await client.setProvider(kind: .openai, baseUrl: "https://api.openai.com/v1", apiKey: "k", models: TierModels(fast: "a"))
            XCTFail("expected 400")
        } catch let e as BackendError { XCTAssertEqual(e.status, 400) }
        do {
            try await client.setSubscription(token: "sk-ant-api03-not-a-subscription-token")
            XCTFail("expected 400")
        } catch let e as BackendError { XCTAssertTrue(e.message.contains("setup-token"), e.message) }
        let after = try await client.providerSettings()
        XCTAssertEqual(after, before, "nothing changed")
        let health = try await client.health()
        XCTAssertEqual(health.provider?.kind, before.kind)
    }

    func testSafetyLimitsAndKillSwitch() async throws {
        let before = try await client.spend()
        let saved = try await client.setLimits(SpendLimits(dailyUsd: 42, hourlyUsd: before.limits.hourlyUsd, maxConcurrentRuns: 2))
        XCTAssertEqual(saved.limits.dailyUsd, 42)
        XCTAssertEqual(saved.limits.maxConcurrentRuns, 2)
        try await client.setLimits(before.limits)

        _ = try await client.stopAll()
        let halted = try await client.health()
        XCTAssertEqual(halted.halted, true)
        try await client.resumeAll()
        let resumed = try await client.health()
        XCTAssertEqual(resumed.halted, false)
        let data = try await client.auditCSV()
        let csv = String(decoding: data, as: UTF8.self)
        XCTAssertTrue(csv.hasPrefix("id,at,actor,action"), csv)
        XCTAssertTrue(csv.contains("kill_switch.on"))
    }

    func testAutomations() async throws {
        let bot = Bot(name: "Watcher", role: "Keeps an eye on things", mode: .fast)
        let chat = ChatInfo(title: "automations", botIds: [bot.id])
        try await client.putBot(bot)
        try await client.putChat(chat)

        let hb = try await client.setHeartbeat(chatId: chat.id, Heartbeat(every: .hour, activeStart: 8, activeEnd: 20, timezone: "UTC"))
        XCTAssertEqual(hb.every, .hour)
        XCTAssertEqual(hb.activeStart, 8)
        XCTAssertFalse(hb.upcoming?.isEmpty ?? true)
        let starter = try await client.heartbeatChecklist(chatId: chat.id)
        XCTAssertTrue(starter.contains("Heartbeat checklist"))
        try await client.setHeartbeatChecklist(chatId: chat.id, content: "- check backups")
        let saved = try await client.heartbeatChecklist(chatId: chat.id)
        XCTAssertEqual(saved, "- check backups")
        let routines = try await client.routines(chatId: chat.id)
        XCTAssertEqual(routines.first?.createdBy, "heartbeat")
        let off = try await client.setHeartbeat(chatId: chat.id, Heartbeat(every: .off))
        XCTAssertEqual(off.every, .off)

        let created = try await client.createTrigger(NewTrigger(chatId: chat.id, name: "Alerts", prompt: "Look into it", events: NewTrigger.parseEvents("push")))
        XCTAssertTrue(created.trigger.url.hasSuffix("/hooks/\(created.trigger.id)"))
        XCTAssertFalse(created.secret.isEmpty)
        let paused = try await client.setTrigger(id: created.trigger.id, enabled: false)
        XCTAssertFalse(paused.isEnabled)
        let rotated = try await client.rotateTrigger(id: created.trigger.id)
        XCTAssertNotEqual(rotated, created.secret)
        let list = try await client.triggers()
        XCTAssertTrue(list.contains { $0.id == created.trigger.id && $0.events == ["push"] })
        let events = try await client.triggerEvents(id: created.trigger.id)
        XCTAssertTrue(events.isEmpty)
        try await client.deleteTrigger(id: created.trigger.id)
        let after = try await client.triggers()
        XCTAssertFalse(after.contains { $0.id == created.trigger.id })
    }

    func testGoalsAndFeedback() async throws {
        let bot = Bot(name: "Grower", role: "Grows signups", mode: .fast)
        let chat = ChatInfo(title: "goals", botIds: [bot.id])
        try await client.putBot(bot)
        try await client.putChat(chat)

        let g = try await client.createGoal(NewGoal(chatId: chat.id, title: "More signups", metric: "weekly signups", unit: "signups", target: 100, timezone: "UTC"))
        XCTAssertEqual(g.status, .active)
        XCTAssertEqual(g.cadenceLabel, "Mondays at 9:00")
        XCTAssertEqual(g.progressLine, "weekly signups: not measured yet (target 100 signups, higher is better)")
        let routines = try await client.routines(chatId: chat.id)
        XCTAssertEqual(routines.first?.createdBy, "goal")
        let edited = try await client.updateGoal(id: g.id, GoalPatch(target: 150, cadence: CadencePreset.daily.cron))
        XCTAssertEqual(edited.target, 150)
        XCTAssertEqual(edited.cadenceLabel, "Every day at 9:00")
        let list = try await client.goals(chatId: chat.id)
        XCTAssertEqual(list.map(\.id), [g.id])
        try await client.updateGoal(id: g.id, GoalPatch(status: .archived))
        let gone = try await client.goals(chatId: chat.id)
        XCTAssertTrue(gone.isEmpty)

        do {
            try await client.editFeedback(chatId: chat.id, botId: bot.id, before: "same", after: "same")
            XCTFail("expected 400")
        } catch let e as BackendError { XCTAssertEqual(e.status, 400) }
        try await client.editFeedback(chatId: chat.id, botId: bot.id, before: "A long answer.", after: "Short.")
        do {
            try await client.setOutcome(runId: "run_missing", .good)
            XCTFail("expected 404")
        } catch let e as BackendError { XCTAssertEqual(e.status, 404) }
    }

    func testApiKeyIsCheckedBeforeSaving() async throws {
        do {
            try await client.setApiKey("not-a-key")
            XCTFail("expected 400")
        } catch let e as BackendError {
            XCTAssertEqual(e.status, 400)
            XCTAssertTrue(e.message.contains("sk-ant-"), e.message)
        }
        // a well-formed key the API refuses (the test server's upstream answers 401)
        do {
            try await client.setApiKey("sk-ant-api03-not-a-real-key-0123456789")
            XCTFail("expected 400")
        } catch let e as BackendError {
            XCTAssertEqual(e.message, "Claude rejected that key")
        }
        let health = try await client.health()
        XCTAssertTrue(health.apiKey, "the server's original key is kept")
    }

    /// The test server's Claude upstream refuses every call, so the Master can't plan: the loop must fail cleanly and stay resumable.
    func testLoopStartsStreamsAndFailsCleanlyWithoutClaude() async throws {
        let bot = Bot(name: "Looper", role: "Works in loops", mode: .fast)
        let chat = ChatInfo(title: "loop-it", botIds: [bot.id])
        try await client.putBot(bot)
        try await client.putChat(chat)
        do {
            _ = try await client.startLoop(chatId: chat.id, goal: "  ", maxLoops: 3, budgetUsd: 1)
            XCTFail("expected 400")
        } catch let e as BackendError { XCTAssertEqual(e.status, 400) }
        let runId = try await client.startLoop(chatId: chat.id, goal: "Write hello.txt", maxLoops: 3, budgetUsd: 1)
        var items: [RunItem] = []
        for try await item in client.streamRun(runId: runId) { items.append(item) }
        XCTAssertEqual(items.last?.status, "failed", "\(items)")
        let state = try await client.loop(runId: runId)
        XCTAssertEqual(state.goal, "Write hello.txt")
        XCTAssertEqual(state.maxLoops, 3)
        XCTAssertEqual(state.loop, 0)
        XCTAssertTrue(state.canResume)
        try await client.steerLoop(runId: runId, text: "Keep it short")
        let steered = try await client.loop(runId: runId)
        XCTAssertEqual(steered.pendingSteers, 1)
        let runs = try await client.runs(chatId: chat.id)
        XCTAssertEqual(runs.first?.kind, "loop")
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
}
