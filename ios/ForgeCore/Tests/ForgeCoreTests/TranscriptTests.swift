import XCTest
@testable import ForgeCore

final class TranscriptTests: XCTestCase {
    let team = Team()

    func testRouting() {
        let chat = team.chat, bots = team.bots
        XCTAssertEqual(Router.route("plan the launch", chat: chat, bots: bots).botIds, ["lead"])
        XCTAssertEqual(Router.route("@critic then @Engineer look", chat: chat, bots: bots).botIds, ["critic", "eng"])
        XCTAssertEqual(Router.route("hey @engineer, and @Engineer again", chat: chat, bots: bots).botIds, ["eng"])
        XCTAssertEqual(Router.route("@Engineers is not a bot", chat: chat, bots: bots).botIds, ["lead"])
        XCTAssertEqual(Router.route("mail me at a@lead.com", chat: chat, bots: bots).botIds, ["lead"])
        let all = Router.route("@everyone status?", chat: chat, bots: bots)
        XCTAssertTrue(all.everyone)
        XCTAssertEqual(all.botIds, ["lead", "eng", "critic"])
        let solo = ChatInfo(title: "1:1", botIds: ["eng"])
        XCTAssertEqual(Router.route("@Lead hi", chat: solo, bots: bots).botIds, ["eng"])
    }

    func testNewContextLabelsSpeakersAndAddsGoalOnce() {
        var chat = team.chat
        chat.goal = "Ship the landing page"
        let entries = [
            userEntry("Plan it"),
            ThreadEntry(kind: .bot, botId: "lead", text: "Plan ready."),
            ThreadEntry(kind: .handoff, botId: "lead", toBotId: "eng", text: "Build the hero"),
            ThreadEntry(kind: .handoff, botId: "lead", toBotId: "critic", text: "Review copy"),
        ]
        let ctx = Transcript.newContext(for: team.engineer, chat: chat, bots: team.bots, entries: entries)
        XCTAssertEqual(ctx.messages.count, 2)
        let texts = ctx.messages[0]["content"]?.array?.compactMap { $0["text"]?.string }
        XCTAssertEqual(texts, ["[You]: Plan it", "[Lead]: Plan ready.", "[Lead → you]: Build the hero", "[Lead → Critic]: Review copy"])
        XCTAssertEqual(ctx.messages[1]["role"]?.string, "system")
        XCTAssertTrue(ctx.messages[1]["content"]?.string?.contains("Ship the landing page") == true)
        XCTAssertEqual(ctx.goalSeen, "Ship the landing page")

        // after the bot has replied with this goal, the goal note isn't repeated
        var turn = BotTurn(context: ctx.messages, messages: [["role": "assistant", "content": [["type": "text", "text": "Done"]]]], model: "m", goalSeen: ctx.goalSeen)
        turn.stopReason = "end_turn"
        let later = entries + [ThreadEntry(kind: .bot, botId: "eng", text: "Done", turn: turn), userEntry("next")]
        let ctx2 = Transcript.newContext(for: team.engineer, chat: chat, bots: team.bots, entries: later)
        XCTAssertEqual(ctx2.messages.count, 1)
        XCTAssertEqual(ctx2.messages[0]["content"]?.array?.compactMap { $0["text"]?.string }, ["[You]: next"])
    }

    func testOneToOneChatHasNoLabels() {
        let chat = ChatInfo(title: "solo", botIds: ["eng"])
        let att = Attachment(kind: .image, name: "a.jpg", mediaType: "image/jpeg", data: "AAAA")
        let ctx = Transcript.newContext(for: team.engineer, chat: chat, bots: team.bots, entries: [ThreadEntry(kind: .user, text: "fix this", attachments: [att])])
        let blocks = ctx.messages[0]["content"]?.array ?? []
        XCTAssertEqual(blocks.first?["text"]?.string, "fix this")
        XCTAssertEqual(blocks.last?.type, "image")
    }

    func testHistoryIsAppendOnlyAcrossTurns() async throws {
        let transport = FakeTransport()
        let orch = Orchestrator(transport: transport, host: nil)
        let chat = ChatInfo(id: "solo", title: "solo", botIds: ["eng"])
        var thread = try await orch.collect(chat: chat, bots: team.bots, entries: [userEntry("one")])
        thread.append(userEntry("two"))
        thread = try await orch.collect(chat: chat, bots: team.bots, entries: thread)
        thread.append(userEntry("three"))
        _ = try await orch.collect(chat: chat, bots: team.bots, entries: thread)

        let msgs = transport.requests.map { $0["messages"]?.array ?? [] }
        XCTAssertEqual(msgs.map(\.count), [1, 3, 5])
        // every request's messages are a strict prefix of the next one's
        for i in 1..<msgs.count {
            XCTAssertEqual(Array(msgs[i].prefix(msgs[i - 1].count)), msgs[i - 1])
        }
        XCTAssertEqual(msgs[2].map { $0["role"]?.string }, ["user", "assistant", "user", "assistant", "user"])
        // system prompt is byte-identical between requests (cacheable prefix)
        XCTAssertEqual(transport.requests[0]["system"], transport.requests[2]["system"])
        XCTAssertEqual(transport.requests[0]["tools"], transport.requests[2]["tools"])
    }

    func testRequestBodyShape() {
        let body = RequestBuilder.body(bot: team.lead, chat: team.chat, bots: team.bots, digest: Digest(skillsIndex: "- ship-page: ..."), messages: [["role": "user", "content": "hi"]])
        XCTAssertEqual(body["model"]?.string, "claude-sonnet-5-5")
        XCTAssertEqual(body["max_tokens"]?.int, 32_000)
        XCTAssertEqual(body["output_config"]?["effort"]?.string, "medium")
        XCTAssertNil(body["thinking"])
        XCTAssertNil(body["temperature"])
        XCTAssertEqual(body["system"]?.array?.count, 2)
        XCTAssertEqual(body["system"]?.array?[0]["cache_control"]?["type"]?.string, "ephemeral")
        let sys = body["system"]?.array?[0]["text"]?.string ?? ""
        XCTAssertTrue(sys.hasPrefix(Prompts.builderCore))
        XCTAssertTrue(sys.contains("- Engineer: Writes code"))
        XCTAssertTrue(sys.contains(Prompts.leadGuide))
        XCTAssertTrue(body["system"]?.array?[1]["text"]?.string?.contains("<learned_knowledge>") == true)
        let tools = body["tools"]?.array ?? []
        XCTAssertEqual(tools.map { $0["name"]?.string }, ["handoff", "save_page", "remember", "start_background_task", "load_skill", "propose_skill", "bash", "read_file", "write_file", "edit_file", "web_search"])
        XCTAssertEqual(tools[0]["input_schema"]?["properties"]?["to"]?["enum"], ["Engineer", "Critic"])
        XCTAssertEqual(tools[0]["strict"], true)

        let deep = Bot(name: "Deep", role: "r", mode: .deep, webSearch: true)
        let solo = ChatInfo(title: "s", botIds: [deep.id])
        let b2 = RequestBuilder.body(bot: deep, chat: solo, bots: [deep], digest: Digest(), messages: [])
        XCTAssertEqual(b2["thinking"], ["type": "adaptive", "display": "summarized"])
        let names = b2["tools"]?.array?.map { $0["name"]?.string }
        XCTAssertEqual(names, ["save_page", "remember", "start_background_task", "load_skill", "propose_skill", "bash", "read_file", "write_file", "edit_file", "web_search"])
        XCTAssertEqual(b2["tools"]?.array?.last?["type"]?.string, "web_search_20260318")
        XCTAssertFalse((b2["system"]?.array?[0]["text"]?.string ?? "").contains(Prompts.groupRules))
    }

    func testNormalizeMergesConsecutiveUserMessages() {
        let out = Transcript.normalized([
            ["role": "user", "content": [["type": "tool_result", "tool_use_id": "t", "content": "ok"]]],
            ["role": "user", "content": "next"],
            ["role": "system", "content": "goal"],
        ])
        XCTAssertEqual(out.count, 2)
        XCTAssertEqual(out[0]["content"]?.array?.map(\.type), ["tool_result", "text"])
    }

    /// The fast-lane prompt must match the cloud-lane prompt in server/src/prompts.ts.
    func testPromptParityWithBackend() throws {
        let ts = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
            .deletingLastPathComponent().deletingLastPathComponent()
            .appendingPathComponent("server/src/prompts.ts")
        guard let src = try? String(contentsOf: ts, encoding: .utf8) else {
            throw XCTSkip("server not checked out next to ios/")
        }
        func constant(_ name: String) -> String? {
            guard let start = src.range(of: "export const \(name) = `") else { return nil }
            guard let end = src.range(of: "`;", range: start.upperBound..<src.endIndex) else { return nil }
            return String(src[start.upperBound..<end.lowerBound])
        }
        XCTAssertEqual(constant("BUILDER_CORE"), Prompts.builderCore)
        XCTAssertEqual(constant("GROUP_RULES"), Prompts.groupRules)
        XCTAssertEqual(constant("MACHINE_RULES"), Prompts.machineRules)
    }
}
