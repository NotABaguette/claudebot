import XCTest
@testable import ForgeCore

final class LoopTests: XCTestCase {
    func testDecodesLoopItemsFromTheRunStream() throws {
        let json = """
        {"id":"lp_1","kind":"loop","bot":"Master","text":"API works; Postgres next.","at":"2026-12-08T10:00:00Z",
         "loop":{"phase":"review","n":2,"maxLoops":10,"checklist":[{"item":"Tests pass","done":true,"evidence":"12 passed"},{"item":"Deployed","done":false,"evidence":""}],
                 "directions":[{"bot":"Engineer","task":"Deploy"},{"bot":"team","task":"Review"}],"achieved":false,"spentUsd":0.42,"budgetUsd":5}}
        """
        let item = try BackendClient.decoder.decode(RunItem.self, from: Data(json.utf8))
        let loop = try XCTUnwrap(item.loop)
        XCTAssertEqual(loop.phase, "review")
        XCTAssertEqual(loop.doneCount, 1)
        XCTAssertEqual(loop.headline, "Loop 2/10 · 1/2 checks")
        XCTAssertEqual(loop.directions?.map(\.isTeam), [false, true])
        XCTAssertEqual(loop.spentUsd, 0.42)

        let plain = try BackendClient.decoder.decode(RunItem.self, from: Data(#"{"id":"m","kind":"message","bot":"Lead","text":"hi"}"#.utf8))
        XCTAssertNil(plain.loop)
    }

    func testHeadlines() {
        XCTAssertEqual(LoopInfo(phase: "plan", n: 0, maxLoops: 5, checklist: [LoopCheck(item: "a", done: false)]).headline, "Plan · 0/1 checks")
        XCTAssertEqual(LoopInfo(phase: "start", n: 3, maxLoops: 5).headline, "Loop 3 of 5")
        let won = LoopInfo(phase: "review", n: 3, maxLoops: 5, checklist: [LoopCheck(item: "a", done: true)], achieved: true)
        XCTAssertEqual(LoopFormat.feedLine(won, text: " Done. "), "🔁 Loop 3/5 · 1/1 checks · goal achieved\nDone.")
    }

    func testLoopReviewsLandInTheChat() {
        let bots = TeamTemplate.build.make()
        let rows = [
            FeedRow(seq: 7, chatId: "c", kind: "loop", data: ["runId": "loop_1", "text": "Plan: build then verify.", "loop": ["phase": "plan", "n": 0, "maxLoops": 10, "checklist": [["item": "Tests pass", "done": false, "evidence": ""]]]], at: "2026-12-08T10:00:00Z"),
            FeedRow(seq: 8, chatId: "c", kind: "loop", data: ["runId": "loop_1", "text": "broken"], at: "x"),
        ]
        let fx = FeedMapper.map(rows, bots: bots)
        XCTAssertEqual(fx.count, 1)
        guard case .entry("c", let e) = fx[0] else { return XCTFail("\(fx)") }
        XCTAssertEqual(e.kind, .note)
        XCTAssertEqual(e.id, "feed-7")
        XCTAssertEqual(e.text, "🔁 Plan · 0/1 checks\nPlan: build then verify.")
    }

    func testLoopStateDecodesAndKnowsWhenItCanResume() throws {
        let json = """
        {"runId":"loop_1","chatId":"c1","status":"limit","goal":"Ship","maxLoops":3,"budgetUsd":5,"loop":3,"spentUsd":1.2,
         "checklist":[{"item":"x","done":true,"evidence":"e"}],"next":{"assign":"bots","directions":[{"bot":"Engineer","task":"t"}],"note":""},
         "paused":false,"pendingSteers":1,"active":false}
        """
        let s = try BackendClient.decoder.decode(LoopState.self, from: Data(json.utf8))
        XCTAssertTrue(s.isFinished)
        XCTAssertTrue(s.canResume)
        XCTAssertEqual(s.next?.directions.first?.bot, "Engineer")
        XCTAssertEqual(LoopFormat.statusText(s.status), "Loop cap reached")
        var done = s
        done.status = "done"
        XCTAssertFalse(done.canResume)
    }
}
