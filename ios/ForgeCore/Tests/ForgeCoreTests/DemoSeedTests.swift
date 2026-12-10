import XCTest
@testable import ForgeCore

/// Reads everything the app shows from a demo server (server/scripts/demo-server.sh) and checks it decodes and has
/// content. Read-only: it never changes the server. Skipped unless FORGE_DEMO_URL and FORGE_DEMO_TOKEN are set.
final class DemoSeedTests: XCTestCase {
    var api: BackendClient!

    override func setUpWithError() throws {
        let env = ProcessInfo.processInfo.environment
        guard let u = env["FORGE_DEMO_URL"], let url = URL(string: u), let token = env["FORGE_DEMO_TOKEN"] else {
            throw XCTSkip("set FORGE_DEMO_URL and FORGE_DEMO_TOKEN (server/scripts/demo-server.sh prints them) to run")
        }
        api = BackendClient(config: BackendConfig(baseURL: url, token: token))
    }

    func testEveryScreenHasContent() async throws {
        let bots = try await api.bots()
        XCTAssertGreaterThanOrEqual(bots.count, 5)
        let chats = try await api.chats()
        let team = try XCTUnwrap(chats.first { $0.isTeam && $0.leadId != nil && $0.botIds.count >= 3 })
        XCTAssertNotNil(chats.first { !$0.isTeam })
        XCTAssertGreaterThanOrEqual(chats.filter(\.isTeam).count, 2)
        XCTAssertNotNil(team.layout)
        _ = try await api.chat(id: team.id)

        // the thread: user and bot messages, steps with exit codes, a handoff, run notes, a question with options
        let thread = try await api.thread(chatId: team.id)
        let kinds = Set(thread.entries.map(\.kind))
        XCTAssertTrue(kinds.isSuperset(of: ["user", "bot", "handoff", "note", "goal"]), "\(kinds)")
        XCTAssertTrue(thread.entries.contains { ($0.steps ?? []).contains { $0.exit == 1 } })
        XCTAssertTrue(thread.entries.contains { $0.runId != nil && $0.report != nil })
        XCTAssertEqual(thread.entries.last?.ask?.options.count, 3)
        let todos = try await api.todos(chatId: team.id)
        XCTAssertFalse(todos.isEmpty)

        // runs, a loop, approvals
        let runs = try await api.runDetails()
        XCTAssertTrue(Set(runs.map(\.status)).isSuperset(of: ["running", "done", "failed", "waiting"]))
        let loop = try XCTUnwrap(runs.first { $0.kind == "loop" })
        let loopState = try await api.loop(runId: loop.id)
        XCTAssertFalse(loopState.checklist.isEmpty)
        let approvals = try await api.approvals(status: "pending")
        XCTAssertGreaterThanOrEqual(approvals.count, 2)

        // goals and automations
        let goals = try await api.goals(chatId: team.id)
        XCTAssertGreaterThanOrEqual(goals.count, 2)
        XCTAssertNotNil(goals.first?.value)
        let schedules = try await api.schedules(chatId: team.id)
        XCTAssertGreaterThanOrEqual(schedules.count, 3)
        let heartbeat = try await api.heartbeat(chatId: team.id)
        XCTAssertEqual(heartbeat.every, .fourHours)
        let checklist = try await api.heartbeatChecklist(chatId: team.id)
        XCTAssertFalse(checklist.isEmpty)
        let triggers = try await api.triggers()
        XCTAssertFalse(triggers.isEmpty)
        let deliveries = try await api.triggerEvents(id: triggers[0].id)
        XCTAssertFalse(deliveries.isEmpty)

        // memory, library, machine
        let memory = try await api.memory(chatId: team.id)
        XCTAssertTrue(memory.scopes.contains { $0.scope == "shared" && !$0.files.isEmpty })
        XCTAssertTrue(memory.scopes.contains { $0.scope == "user" && !$0.files.isEmpty })
        let pages = try await api.libraryPages(chatId: team.id)
        XCTAssertGreaterThanOrEqual(pages.count, 2)
        let page = try await api.libraryPage(chatId: team.id, title: pages[0].title)
        XCTAssertFalse(page.markdown.isEmpty)
        let files = try await api.machineList(chatId: team.id, path: "/workspace")
        XCTAssertFalse(files.isEmpty)

        // learning, skills, settings
        let learning = try await api.learningEntries()
        XCTAssertTrue(learning.contains { $0.status == "pending" })
        XCTAssertTrue(learning.contains { $0.status == "applied" })
        let skills = try await api.skillLibrary()
        XCTAssertGreaterThanOrEqual(skills.count, 2)
        _ = try await api.skillPacks()
        _ = try await api.skillProblems()
        _ = try await api.skillImprove()
        _ = try await api.botForms()
        _ = try await api.health()
        _ = try await api.providerSettings()
        _ = try await api.providerPlan()
        _ = try await api.settingsWebSearch()
        _ = try await api.telegramSettings()
        _ = try await api.settingsWebSessions()
        let connections = try await api.connections()
        XCTAssertFalse(connections.isEmpty)
        let rules = try await api.settingsRules()
        XCTAssertGreaterThanOrEqual(rules.count, 2)
        let review = try await api.settingsReview()
        XCTAssertTrue(review.isOn)
        let spend = try await api.spend()
        XCTAssertEqual(spend.limits.dailyUsd, 15)
    }
}
