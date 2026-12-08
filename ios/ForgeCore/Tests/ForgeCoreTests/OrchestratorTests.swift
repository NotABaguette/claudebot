import XCTest
@testable import ForgeCore

final class OrchestratorTests: XCTestCase {
    let team = Team()

    func testLeadHandsOffAndGetsReportBack() async throws {
        let transport = FakeTransport([
            SSE.reply(text: "Engineer takes the schema.", tools: [("handoff", ["to": "Engineer", "task": "Design the schema", "report_back": true])]),
            SSE.reply(text: "Delegated."),
            SSE.reply(model: "claude-haiku-5-5", text: "Schema: users(id, email)."),
            SSE.reply(text: "Done. Next: you review."),
        ])
        let orch = Orchestrator(transport: transport, host: FakeHost())
        let thread = try await orch.collect(chat: team.chat, bots: team.bots, entries: [userEntry("Build the backend")])

        XCTAssertEqual(thread.map(\.kind), [.user, .bot, .handoff, .bot, .bot])
        XCTAssertEqual(thread.filter { $0.kind == .bot }.map { botName($0, team) }, ["Lead", "Engineer", "Lead"])
        XCTAssertEqual(thread[2].text, "Design the schema")
        XCTAssertEqual(thread[1].text, "Engineer takes the schema.Delegated.")

        // the Lead's turn holds the tool call and its result, so the next request replays it
        let leadTurn = try XCTUnwrap(thread[1].turn)
        XCTAssertEqual(leadTurn.messages.map { $0["role"]?.string }, ["assistant", "user", "assistant"])
        XCTAssertEqual(leadTurn.messages[1]["content"]?.array?.first?.type, "tool_result")

        // the Engineer sees the handoff addressed to it
        let engReq = transport.requests[2]
        let engText = engReq["messages"]?.array?.last?["content"]?.array?.compactMap { $0["text"]?.string } ?? []
        XCTAssertTrue(engText.contains("[Lead → you]: Design the schema"))
        XCTAssertEqual(engReq["model"]?.string, "claude-haiku-5-5")

        // the Lead's report-back request starts with its first turn verbatim, then the Engineer's reply
        let leadAgain = transport.requests[3]["messages"]?.array ?? []
        let firstLead = transport.requests[1]["messages"]?.array ?? []
        XCTAssertEqual(Array(leadAgain.prefix(firstLead.count)), firstLead)
        let tail = leadAgain.last?["content"]?.array?.compactMap { $0["text"]?.string } ?? []
        XCTAssertEqual(tail, ["[Engineer]: Schema: users(id, email)."])
    }

    func testHopLimitStopsLoopsAndLeadSummarizes() async throws {
        // every bot always hands off to the next, forever
        let transport = FakeTransport { body in
            let name = (body["system"]?.array?[0]["text"]?.string ?? "")
            let target = name.contains("Your name is Lead") ? "Engineer" : name.contains("Your name is Engineer") ? "Critic" : "Lead"
            let hasHandoffTool = (body["tools"]?.array ?? []).contains { $0["name"]?.string == "handoff" }
            let last = body["messages"]?.array?.last
            let answeringTool = last?["content"]?.array?.first?.type == "tool_result"
            if answeringTool || !hasHandoffTool { return SSE.reply(text: "ok") }
            return SSE.reply(text: "passing", tools: [("handoff", ["to": .string(target), "task": "keep going", "report_back": false])])
        }
        let orch = Orchestrator(transport: transport, host: FakeHost(), hopLimit: 3)
        let thread = try await orch.collect(chat: team.chat, bots: team.bots, entries: [userEntry("go")])
        let turns = thread.filter { $0.kind == .bot }
        XCTAssertEqual(turns.map { botName($0, team) }, ["Lead", "Engineer", "Critic", "Lead"], "3 hops + the Lead's summary")
        XCTAssertEqual(thread.filter { $0.kind == .handoff }.count, 2)
        // the last hop's hand-off is refused, so nothing dangles
        let criticResult = turns[2].turn?.messages[1]["content"]?.array?.first
        XCTAssertEqual(criticResult?["is_error"], true)
        // the summary turn is told to wrap up and can't hand off
        let summaryCtx = turns[3].turn?.context.first?["content"]?.array?.compactMap { $0["text"]?.string } ?? []
        XCTAssertEqual(summaryCtx.last, Orchestrator.hopLimitNote)
        XCTAssertEqual(transport.requests.count, 8, "tools stay identical (cache), so the summary turn can still try a hand-off and gets refused")
    }

    func testNoSummaryWhenLeadHadTheLastWord() async throws {
        let transport = FakeTransport([
            SSE.reply(tools: [("handoff", ["to": "Engineer", "task": "a", "report_back": true])]),
            SSE.reply(text: "sent"),
            SSE.reply(text: "built"),
            SSE.reply(text: "All done."),
        ])
        let orch = Orchestrator(transport: transport, host: FakeHost(), hopLimit: 3)
        let thread = try await orch.collect(chat: team.chat, bots: team.bots, entries: [userEntry("go")])
        XCTAssertEqual(thread.filter { $0.kind == .bot }.map { botName($0, team) }, ["Lead", "Engineer", "Lead"])
        XCTAssertEqual(transport.requests.count, 4)
    }

    func testHandoffRejectedAfterLimitAndUnknownTeammate() async throws {
        let transport = FakeTransport([
            SSE.reply(tools: [("handoff", ["to": "Nobody", "task": "x", "report_back": false])]),
            SSE.reply(text: "I'll do it myself."),
        ])
        let orch = Orchestrator(transport: transport, host: FakeHost())
        let thread = try await orch.collect(chat: team.chat, bots: team.bots, entries: [userEntry("go")])
        XCTAssertEqual(thread.map(\.kind), [.user, .bot])
        let result = thread[1].turn?.messages[1]["content"]?.array?.first
        XCTAssertEqual(result?["is_error"], true)
        XCTAssertTrue(result?["content"]?.string?.contains("no teammate") == true)
    }

    func testEveryoneAndMentions() async throws {
        let transport = FakeTransport()
        let orch = Orchestrator(transport: transport, host: nil)
        let all = try await orch.collect(chat: team.chat, bots: team.bots, entries: [userEntry("@everyone status")])
        XCTAssertEqual(all.filter { $0.kind == .bot }.map { botName($0, team) }, ["Lead", "Engineer", "Critic"])
        // the Critic, answering last, sees both earlier replies
        let criticCtx = transport.requests[2]["messages"]?.array?.last?["content"]?.array?.compactMap { $0["text"]?.string } ?? []
        XCTAssertEqual(criticCtx, ["[You]: @everyone status", "[Lead]: ok", "[Engineer]: ok"])

        let one = try await orch.collect(chat: team.chat, bots: team.bots, entries: [userEntry("@Critic thoughts?")])
        XCTAssertEqual(one.filter { $0.kind == .bot }.map { botName($0, team) }, ["Critic"])
    }

    func testClientToolsAndSkillTracking() async throws {
        let host = FakeHost()
        let transport = FakeTransport([
            SSE.reply(tools: [("load_skill", ["name": "ship-page"]), ("save_page", ["title": "Plan", "markdown": "- [ ] hero"]), ("remember", ["store": "you", "note": "Uses Tailwind"])]),
            SSE.reply(text: "Plan saved."),
        ])
        let orch = Orchestrator(transport: transport, host: host)
        let chat = ChatInfo(title: "s", botIds: ["eng"])
        let thread = try await orch.collect(chat: chat, bots: team.bots, entries: [userEntry("plan")])
        XCTAssertEqual(host.pages["Plan"], "- [ ] hero")
        XCTAssertEqual(host.remembered.first?.1, "Uses Tailwind")
        let turn = try XCTUnwrap(thread.last?.turn)
        XCTAssertEqual(turn.skillsUsed, [SkillUse(skill: "ship-page", versionId: "memver_1")])
        let results = turn.messages[1]["content"]?.array ?? []
        XCTAssertEqual(results.count, 3)
        XCTAssertTrue(results[0]["content"]?.string?.contains("# ship-page") == true)
        XCTAssertEqual(thread.last?.text, "Plan saved.")
    }

    func testPauseTurnIsResent() async throws {
        let transport = FakeTransport([
            SSE.reply(text: "Searching…", stop: "pause_turn"),
            SSE.reply(text: " Found it."),
        ])
        let orch = Orchestrator(transport: transport, host: nil)
        let thread = try await orch.collect(chat: ChatInfo(title: "s", botIds: ["eng"]), bots: team.bots, entries: [userEntry("find")])
        XCTAssertEqual(transport.requests.count, 2)
        XCTAssertEqual(transport.requests[1]["messages"]?.array?.last?["role"]?.string, "assistant")
        XCTAssertEqual(thread.last?.text, "Searching… Found it.")
    }

    func testStreamErrorKeepsPartialTextAndDropsTurn() async throws {
        var lines = Array(SSE.reply(text: "Half an ans").dropLast(6))
        lines += SSE.event(["type": "error", "error": ["type": "overloaded_error", "message": "Overloaded"]])
        let transport = FakeTransport([lines])
        let orch = Orchestrator(transport: transport, host: nil)
        let thread = try await orch.collect(chat: ChatInfo(title: "s", botIds: ["eng"]), bots: team.bots, entries: [userEntry("q")])
        XCTAssertNil(thread.last?.turn)
        XCTAssertTrue(thread.last?.text.contains("Overloaded") == true)
        // the next request carries the partial reply as context instead of a broken assistant turn
        var next = thread
        next.append(userEntry("retry"))
        _ = try await orch.collect(chat: ChatInfo(title: "s", botIds: ["eng"]), bots: team.bots, entries: next)
        let msgs = transport.requests.last?["messages"]?.array ?? []
        XCTAssertEqual(msgs.count, 1)
        let texts = msgs[0]["content"]?.array?.compactMap { $0["text"]?.string } ?? []
        XCTAssertEqual(texts.first, "q")
        XCTAssertTrue(texts.contains { $0.hasPrefix("[Engineer (you, earlier)]: Half an ans") })
    }

    func testToolRoundLimitAnswersDanglingCalls() async throws {
        let transport = FakeTransport { _ in SSE.reply(tools: [("load_skill", ["name": "loop"])]) }
        let orch = Orchestrator(transport: transport, host: FakeHost())
        orch.maxToolRounds = 3
        orch.machineToolRounds = 3
        let thread = try await orch.collect(chat: ChatInfo(title: "s", botIds: ["eng"]), bots: team.bots, entries: [userEntry("q")])
        let msgs = try XCTUnwrap(thread.last?.turn?.messages)
        XCTAssertEqual(msgs.count, 6)
        XCTAssertEqual(msgs.last?["role"]?.string, "user")
        XCTAssertEqual(transport.requests.count, 3)
    }
}
