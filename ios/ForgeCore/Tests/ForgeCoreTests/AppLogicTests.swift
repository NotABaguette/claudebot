import XCTest
@testable import ForgeCore

final class AppLogicTests: XCTestCase {
    func testTemplatesHaveALeadAndUniqueNames() {
        for t in TeamTemplate.all {
            let (chat, bots) = t.chat()
            XCTAssertEqual(chat.leadId, bots.first?.id)
            XCTAssertTrue(chat.isGroup)
            XCTAssertLessThanOrEqual(bots.count, 5, "backend caps groups at 5 bots")
            XCTAssertEqual(Set(bots.map { $0.name.lowercased() }).count, bots.count)
            XCTAssertFalse(bots.contains { $0.name.contains(" ") }, "names must be @-mentionable")
        }
        // each call makes fresh bots
        XCTAssertNotEqual(TeamTemplate.build.make().first?.id, TeamTemplate.build.make().first?.id)
    }

    func testMentionAutocomplete() {
        let bots = TeamTemplate.build.make()
        XCTAssertEqual(Mentions.query(in: "hey @Eng"), "Eng")
        XCTAssertNil(Mentions.query(in: "mail a@b"))
        XCTAssertNil(Mentions.query(in: "@Engineer done"))
        XCTAssertEqual(Mentions.suggestions(for: "hey @e", bots: bots), ["Engineer", "everyone"])
        XCTAssertEqual(Mentions.suggestions(for: "@", bots: bots).count, 5)
        XCTAssertEqual(Mentions.complete("hey @Eng", with: "Engineer"), "hey @Engineer ")
    }

    func testSentenceChunker() {
        var c = SentenceChunker()
        var out: [String] = []
        for piece in ["**Plan:** first", " step. Then the", " next!\n```swift\nlet x = 1\n```\n- Ship it", " today"] {
            out += c.feed(piece)
        }
        out += c.flush()
        XCTAssertEqual(out, ["Plan: first step.", "Then the next!", "Ship it today"])
    }

    func testFeedMapping() {
        let bots = TeamTemplate.build.make()
        let rows: [FeedRow] = [
            FeedRow(seq: 1, chatId: "c", kind: "status", data: ["runId": "s1", "status": "running", "title": "Build it"], at: "2026-12-01T10:00:00Z"),
            FeedRow(seq: 2, chatId: "c", kind: "handoff", data: ["runId": "s1", "bot": "Lead", "to": "Engineer", "text": "do X"], at: "2026-12-01T10:00:01.500Z"),
            FeedRow(seq: 3, chatId: "c", kind: "message", data: ["runId": "s1", "bot": "Engineer", "text": "Done X"], at: "2026-12-01T10:01:00Z"),
            FeedRow(seq: 4, chatId: "c", kind: "approval", data: ["runId": "s1", "toolUseId": "tu", "text": "bash: rm -rf build"], at: "x"),
            FeedRow(seq: 5, chatId: nil, kind: "learning", data: ["id": "l1", "status": "pending"], at: "x"),
            FeedRow(seq: 6, chatId: "c", kind: "message", data: ["text": ""], at: "x"),
        ]
        let fx = FeedMapper.map(rows, bots: bots)
        XCTAssertEqual(fx.count, 5)
        guard case .runStatus(_, "s1", "running", "Build it") = fx[0] else { return XCTFail("\(fx[0])") }
        guard case .entry(_, let h) = fx[1] else { return XCTFail() }
        XCTAssertEqual(h.kind, .handoff)
        XCTAssertEqual(h.botId, bots[0].id)
        XCTAssertEqual(h.toBotId, bots[1].id)
        guard case .entry(_, let m) = fx[2] else { return XCTFail() }
        XCTAssertEqual(m.id, "feed-3", "stable ids make re-syncs idempotent")
        XCTAssertEqual(m.botId, bots[1].id)
        guard case .approval(_, "s1", "tu", _) = fx[3] else { return XCTFail() }
        XCTAssertEqual(fx[4], .learning(id: "l1", status: "pending"))
    }

    func testDiskStoreRoundTrip() throws {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("forge-\(UUID().uuidString)")
        defer { try? FileManager.default.removeItem(at: dir) }
        let store = DiskStore(root: dir)
        let (chat, bots) = TeamTemplate.build.chat()
        let turn = BotTurn(context: [["role": "user", "content": "hi"]], messages: [["role": "assistant", "content": [["type": "text", "text": "yo"]]]], model: "m")
        let entries = [userEntry("hi"), ThreadEntry(kind: .bot, botId: bots[0].id, text: "yo", turn: turn)]
        store.save(bots, "bots.json")
        store.save([ChatMeta(info: chat)], "chats.json")
        store.saveThread(entries, chatId: chat.id)
        store.flush()
        XCTAssertEqual(store.load([Bot].self, "bots.json"), bots)
        XCTAssertEqual(store.load([ChatMeta].self, "chats.json")?.first?.info, chat)
        let back = store.thread(chat.id)
        XCTAssertEqual(back.count, 2)
        XCTAssertEqual(back[1].turn, turn, "turn content must survive byte-for-byte so the cache keeps hitting")
        store.deleteThread(chat.id)
        store.flush()
        XCTAssertTrue(store.thread(chat.id).isEmpty)
    }

    func testPlainTranscript() {
        let bots = TeamTemplate.research.make()
        let t = Transcript.plainText([userEntry("q"), ThreadEntry(kind: .handoff, botId: bots[0].id, toBotId: bots[1].id, text: "find"), ThreadEntry(kind: .note, text: "x")], bots: bots)
        XCTAssertEqual(t, "[User]: q\n\n[Lead -> Scout]: find")
    }
}
