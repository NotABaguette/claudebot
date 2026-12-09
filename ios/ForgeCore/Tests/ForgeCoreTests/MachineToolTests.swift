import XCTest
@testable import ForgeCore

final class MachineToolTests: XCTestCase {
    let team = Team()
    var chat: ChatInfo { ChatInfo(title: "s", botIds: ["eng"]) }

    private func run(_ host: FakeHost, _ transport: FakeTransport, bots: [Bot]? = nil) async throws -> (thread: [ThreadEntry], updates: [StreamUpdate]) {
        let orch = Orchestrator(transport: transport, host: host)
        var thread = [userEntry("go")]
        var updates: [StreamUpdate] = []
        for try await ev in orch.respond(chat: chat, bots: bots ?? team.bots, entries: thread, digests: [:], spoken: false) {
            switch ev {
            case .turnFinished(let e), .added(let e): thread.append(e)
            case .update(_, let u): updates.append(u)
            default: break
            }
        }
        return (thread, updates)
    }

    private func results(_ thread: [ThreadEntry]) -> [JSONValue] {
        thread.last?.turn?.messages.first { $0["role"]?.string == "user" }?["content"]?.array ?? []
    }

    func testToolsOfferedOnlyWhenMachineAccessIsOn() async throws {
        let on = FakeTransport([SSE.reply(text: "hi")])
        _ = try await run(FakeHost(), on)
        let names = on.requests[0]["tools"]?.array?.compactMap { $0["name"]?.string } ?? []
        let i = try XCTUnwrap(names.firstIndex(of: "propose_skill"))
        XCTAssertEqual(Array(names[(i + 1)...(i + 4)]), ["bash", "read_file", "write_file", "edit_file"])
        XCTAssertTrue(on.requests[0]["system"]?.jsonString.contains("real Linux machine") == true)

        var eng = team.engineer
        eng.machine = .off
        let off = FakeTransport([SSE.reply(text: "hi")])
        _ = try await run(FakeHost(), off, bots: [team.lead, eng, team.critic])
        let offNames = off.requests[0]["tools"]?.array?.compactMap { $0["name"]?.string } ?? []
        XCTAssertFalse(offNames.contains("bash"))
        XCTAssertFalse(off.requests[0]["system"]?.jsonString.contains("real Linux machine") == true)
    }

    func testBashStreamsOutputAndReturnsExitCode() async throws {
        let host = FakeHost()
        host.commandScripts = [[.output("v22.13.0\n"), .finished(CommandResult(exitCode: 0, output: "v22.13.0\n"))]]
        let transport = FakeTransport([
            SSE.reply(tools: [("bash", ["command": "node --version", "timeout_s": 30])]),
            SSE.reply(text: "Node 22 is installed."),
        ])
        let (thread, updates) = try await run(host, transport)
        XCTAssertEqual(host.commands.first?.command, "node --version")
        XCTAssertEqual(host.commands.first?.timeoutS, 30)
        XCTAssertTrue(updates.contains(.commandStarted("node --version")))
        XCTAssertTrue(updates.contains(.commandOutput("v22.13.0\n")))
        XCTAssertTrue(updates.contains(.commandFinished(exitCode: 0)))
        let r = try XCTUnwrap(results(thread).first)
        XCTAssertEqual(r["content"]?.string, "Exit code 0.\nv22.13.0\n")
        XCTAssertNotEqual(r["is_error"]?.bool, true)
        XCTAssertEqual(thread.last?.text, "Node 22 is installed.")
    }

    func testRiskyCommandApprovedThenFailingExitIsAnError() async throws {
        let host = FakeHost()
        host.commandScripts = [[
            .approvalNeeded(id: "appr_1", reason: "pushes to a remote"),
            .approvalResolved(allowed: true),
            .output("rejected: non-fast-forward\n"),
            .finished(CommandResult(exitCode: 1, output: "rejected: non-fast-forward\n")),
        ]]
        let transport = FakeTransport([SSE.reply(tools: [("bash", ["command": "git push"])]), SSE.reply(text: "Push was rejected.")])
        let (thread, updates) = try await run(host, transport)
        XCTAssertTrue(updates.contains(.approvalNeeded(id: "appr_1", command: "git push", reason: "pushes to a remote")))
        XCTAssertTrue(updates.contains(.approvalResolved(id: "appr_1", allowed: true)))
        let r = try XCTUnwrap(results(thread).first)
        XCTAssertEqual(r["is_error"]?.bool, true)
        XCTAssertTrue(r["content"]?.string?.hasPrefix("Exit code 1.") == true)
    }

    func testDeniedCommandTellsTheBot() async throws {
        let host = FakeHost()
        host.commandScripts = [[
            .approvalNeeded(id: "appr_2", reason: "deletes a folder"),
            .approvalResolved(allowed: false),
            .finished(CommandResult(denied: "the user did not approve this command")),
        ]]
        let transport = FakeTransport([SSE.reply(tools: [("bash", ["command": "rm -rf src"])]), SSE.reply(text: "OK, I won't.")])
        let (thread, updates) = try await run(host, transport)
        XCTAssertTrue(updates.contains(.approvalResolved(id: "appr_2", allowed: false)))
        XCTAssertTrue(updates.contains(.commandFinished(exitCode: nil)))
        let r = try XCTUnwrap(results(thread).first)
        XCTAssertEqual(r["content"]?.string, "Not run: the user did not approve this command.")
        XCTAssertEqual(r["is_error"]?.bool, true)
    }

    func testBackgroundTaskReturnsAtOnceAndLeavesANote() async throws {
        let host = FakeHost()
        let transport = FakeTransport([
            SSE.reply(tools: [("start_background_task", ["task": "Build the signup page\nwith tests", "deliverable": true])]),
            SSE.reply(text: "Started it in the background. Anything else meanwhile?"),
        ])
        let (thread, _) = try await run(host, transport)
        let tools = transport.requests[0]["tools"]?.array ?? []
        let bg = try XCTUnwrap(tools.first { $0["name"]?.string == "start_background_task" })
        XCTAssertNil(bg["input_schema"]?["properties"]?["who"]) // a one-bot chat: always this bot
        XCTAssertTrue(transport.requests[0]["system"]?.jsonString.contains("start_background_task") == true)

        XCTAssertEqual(host.backgroundTasks.first?.task, "Build the signup page\nwith tests")
        XCTAssertEqual(host.backgroundTasks.first?.deliverable, true)
        let note = try XCTUnwrap(thread.first { $0.kind == .note })
        XCTAssertEqual(note.runId, "run_1")
        XCTAssertEqual(note.id, "run-run_1-start")
        XCTAssertEqual(note.text, "☁️ Working on it in the background: Build the signup page")
        let r = try XCTUnwrap(results(thread).first)
        XCTAssertTrue(r["content"]?.string?.hasPrefix("Started background run run_1.") == true)
        XCTAssertEqual(thread.last?.text, "Started it in the background. Anything else meanwhile?")
        XCTAssertEqual(MachineStep.steps(in: thread.last?.turn?.messages ?? []).first?.title, "☁️ background: Build the signup page\nwith tests")

        // in a group, the bot picks the team (default) or only itself
        let groupTransport = FakeTransport([SSE.reply(tools: [("start_background_task", ["task": "Research pricing", "who": "me"])]), SSE.reply(text: "ok")])
        let orch = Orchestrator(transport: groupTransport, host: host)
        for try await _ in orch.respond(chat: team.chat, bots: team.bots, entries: [userEntry("@Engineer go")], digests: [:], spoken: false) {}
        let groupTools = groupTransport.requests[0]["tools"]?.array ?? []
        XCTAssertNotNil(groupTools.first { $0["name"]?.string == "start_background_task" }?["input_schema"]?["properties"]?["who"])
        XCTAssertEqual(host.backgroundTasks.last?.onlyMe, true)
    }

    func testFileToolsAndErrors() async throws {
        let host = FakeHost()
        let transport = FakeTransport([
            SSE.reply(tools: [("write_file", ["path": "notes.md", "content": "hi"]), ("read_file", ["path": "/missing"])]),
            SSE.reply(text: "done"),
        ])
        let (thread, _) = try await run(host, transport)
        XCTAssertEqual(host.fileCalls.map(\.0), ["write_file", "read_file"])
        let rs = results(thread)
        XCTAssertEqual(rs[0]["content"]?.string, "write_file ok")
        XCTAssertEqual(rs[1]["content"]?.string, "file not found")
        XCTAssertEqual(rs[1]["is_error"]?.bool, true)
    }

    func testNoHostMeansMachineUnavailable() async throws {
        final class BareHost: ToolHost, @unchecked Sendable {
            func savePage(chat: ChatInfo, bot: Bot, title: String, markdown: String) async throws -> String { "" }
            func remember(chat: ChatInfo, bot: Bot, store: String, note: String) async throws -> String { "" }
            func loadSkill(name: String) async throws -> (content: String, versionId: String) { ("", "") }
            func proposeSkill(chat: ChatInfo, bot: Bot, name: String, description: String, whenToUse: String, body: String, reason: String) async throws -> String { "" }
        }
        let transport = FakeTransport([SSE.reply(tools: [("bash", ["command": "ls"])]), SSE.reply(text: "no machine")])
        let host = BareHost() // the orchestrator holds its host weakly
        let orch = Orchestrator(transport: transport, host: host)
        let thread = try await orch.collect(chat: chat, bots: team.bots, entries: [userEntry("go")])
        let r = thread.last?.turn?.messages[1]["content"]?.array?.first
        XCTAssertEqual(r?["content"]?.string, "the team machine is not available")
    }

    func testFormattingTrimsAndNumbers() {
        let long = String(repeating: "a", count: 10_000) + String(repeating: "b", count: 20_000)
        let t = MachineFormat.trim(long, logPath: "/workspace/.forge/logs/x.log")
        XCTAssertLessThan(t.count, 16_500)
        XCTAssertTrue(t.hasPrefix("aaaa"))
        XCTAssertTrue(t.hasSuffix("bbbb"))
        XCTAssertTrue(t.contains("/workspace/.forge/logs/x.log"))

        let timeout = MachineFormat.commandResult(CommandResult(exitCode: nil, timedOut: true, output: "partial"))
        XCTAssertTrue(timeout.isError)
        XCTAssertTrue(timeout.text.hasPrefix("Timed out"))
        let bg = MachineFormat.commandResult(CommandResult(exitCode: nil, logPath: "/tmp/dev.log", background: true))
        XCTAssertFalse(bg.isError)
        XCTAssertTrue(bg.text.contains("/tmp/dev.log"))

        XCTAssertEqual(MachineFormat.numbered("a\nb", startLine: 9, totalLines: 20), "     9\ta\n    10\tb\n[lines 9-10 of 20; use offset to read more]")
    }

    func testBotWithoutMachineFieldDecodesAsAskRisky() throws {
        guard case .object(var obj) = try JSONValue.parse(JSONEncoder().encode(Bot(name: "B", role: "r", mode: .fast))) else { return XCTFail() }
        obj["machine"] = nil
        let bot = try JSONDecoder().decode(Bot.self, from: JSONEncoder().encode(JSONValue.object(obj)))
        XCTAssertNil(bot.machine)
        XCTAssertEqual(bot.machinePolicy, .askRisky)
    }

    func testFeedMapsMachineApprovals() {
        let rows = [FeedRow(seq: 1, chatId: "c", kind: "box_approval", data: ["id": "appr_1", "bot": "Engineer", "command": "sudo apt install jq", "reason": "uses sudo", "status": "pending"], at: "2026-01-01T00:00:00Z")]
        XCTAssertEqual(FeedMapper.map(rows, bots: team.bots), [.machineApproval(chatId: "c", id: "appr_1", runId: nil, bot: "Engineer", command: "sudo apt install jq", reason: "uses sudo", status: "pending")])
    }
}

final class MachineStepTests: XCTestCase {
    func testStepsRebuildFromTurnMessages() {
        let messages: [JSONValue] = [
            ["role": "assistant", "content": [
                ["type": "text", "text": "Checking."],
                ["type": "tool_use", "id": "t1", "name": "bash", "input": ["command": "npm test"]],
                ["type": "tool_use", "id": "t2", "name": "write_file", "input": ["path": "a.txt", "content": "x"]],
                ["type": "tool_use", "id": "t3", "name": "remember", "input": ["store": "you", "note": "n"]],
            ]],
            ["role": "user", "content": [
                ["type": "tool_result", "tool_use_id": "t1", "content": "Exit code 1.\nfail", "is_error": true],
                ["type": "tool_result", "tool_use_id": "t2", "content": "Created a.txt (1 bytes)."],
                ["type": "tool_result", "tool_use_id": "t3", "content": "Saved."],
            ]],
        ]
        let steps = MachineStep.steps(in: messages)
        XCTAssertEqual(steps.map(\.title), ["$ npm test", "write a.txt"])
        XCTAssertEqual(steps[0].isError, true)
        XCTAssertEqual(steps[1].result, "Created a.txt (1 bytes).")
    }
}
