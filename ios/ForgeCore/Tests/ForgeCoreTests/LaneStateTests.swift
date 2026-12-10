import Foundation
import XCTest
@testable import ForgeCore

/// The chat as the app shows it is built the same way as in the web app (server/web/src/lane/store.ts).
final class LaneStateTests: XCTestCase {
    func ev(_ json: String) -> HubEvent { HubEvent(json: try! JSONValue.parse(Data(json.utf8))) }
    func entry(_ id: String, _ kind: String = "bot", text: String = "", seq: Int? = nil, extra: String = "") -> String {
        "{\"id\":\"\(id)\",\"kind\":\"\(kind)\",\"botId\":\"eng\",\"text\":\"\(text)\",\"at\":\"2026-12-10T10:00:00.000Z\",\"canRate\":true\(seq.map { ",\"seq\":\($0)" } ?? "")\(extra)}"
    }
    let bot = "{\"id\":\"eng\",\"name\":\"Engineer\",\"emoji\":\"🛠\"}"

    func testTheFirstHelloLoadsTheThreadAndTheRestDoNot() {
        var s = LaneState()
        XCTAssertEqual(s.apply(ev(#"{"type":"hello","epoch":"e1","status":{"running":"t1","queued":["t2","t3"]}}"#)), [.loadThread])
        XCTAssertEqual(s.connection, .live)
        XCTAssertEqual(s.running, "t1")
        XCTAssertEqual(s.queued, 2)
        s.loaded(ThreadPage(entries: [], hasMore: false))
        XCTAssertEqual(s.apply(ev(#"{"type":"hello","epoch":"e1"}"#)), [])
    }

    func testYourMessageShowsAtOnceAndTheServerConfirmsIt() {
        var s = LaneState()
        let att = OutgoingAttachment(kind: .text, mediaType: "text/plain", name: "a.txt", data: "aGk=")
        let id = s.sending(clientId: "m-0123456789abcdef", text: "hello", attachments: [att])
        XCTAssertEqual(id, "web-m-0123456789abcdef")
        XCTAssertTrue(s.items[0].pending)
        XCTAssertEqual(s.items[0].entry.attachments?.first?.name, "a.txt")
        _ = s.apply(ev("{\"type\":\"queued\",\"turnId\":\"t1\",\"origin\":\"web\",\"position\":0,\"user\":\(entry(id, "user", text: "hello", seq: 4))}"))
        XCTAssertEqual(s.items.count, 1)
        XCTAssertFalse(s.items[0].pending)
        XCTAssertEqual(s.items[0].entry.seq, 4)
        XCTAssertEqual(s.queued, 1)
        _ = s.apply(ev(#"{"type":"started","turnId":"t1"}"#))
        XCTAssertEqual(s.queued, 0)
        XCTAssertEqual(s.running, "t1")
        // a wake turn was never queued
        s.queued = 1
        _ = s.apply(ev(#"{"type":"started","turnId":"t2","wake":true}"#))
        XCTAssertEqual(s.queued, 1)

        s.sendFailed(id, "offline")
        XCTAssertEqual(s.items[0].failed, "offline")
        XCTAssertFalse(s.items[0].isReal)
    }

    func testAReplyStreamsWithItsStepsAndApprovals() {
        var s = LaneState()
        _ = s.apply(ev("{\"type\":\"lane\",\"turnId\":\"t1\",\"event\":{\"type\":\"turn_started\",\"entry\":\(entry("b1")),\"bot\":\(bot)}}"))
        XCTAssertEqual(s.items[0].status, "thinking")
        XCTAssertTrue(s.items[0].live)
        _ = s.apply(ev(#"{"type":"lane","turnId":"t1","event":{"type":"text","entryId":"b1","text":"Hel"}}"#))
        _ = s.apply(ev(#"{"type":"lane","turnId":"t1","event":{"type":"text","entryId":"b1","text":"lo"}}"#))
        XCTAssertEqual(s.items[0].entry.text, "Hello")
        XCTAssertNil(s.items[0].status)

        _ = s.apply(ev(#"{"type":"lane","turnId":"t1","event":{"type":"command","entryId":"b1","command":"ls -la\necho two"}}"#))
        XCTAssertEqual(s.items[0].steps.last?.label, "$ ls -la")
        XCTAssertEqual(s.items[0].status, "running a command")
        _ = s.apply(ev(#"{"type":"lane","turnId":"t1","event":{"type":"command_output","entryId":"b1","data":"a\n"}}"#))
        _ = s.apply(ev(#"{"type":"lane","turnId":"t1","event":{"type":"command_done","entryId":"b1","exitCode":0}}"#))
        XCTAssertEqual(s.items[0].steps.last?.output, "a\n")
        XCTAssertEqual(s.items[0].steps.last?.exit, 0)
        XCTAssertEqual(s.items[0].steps.last?.running, false)

        // its own command step stands for bash; other tools get their label
        _ = s.apply(ev(#"{"type":"lane","turnId":"t1","event":{"type":"tool","entryId":"b1","name":"bash"}}"#))
        _ = s.apply(ev(#"{"type":"lane","turnId":"t1","event":{"type":"tool","entryId":"b1","name":"web_search"}}"#))
        XCTAssertEqual(s.items[0].steps.map(\.label), ["$ ls -la", "Searched the web"])

        _ = s.apply(ev(#"{"type":"lane","turnId":"t1","event":{"type":"approval","entryId":"b1","id":"ap1","command":"rm -rf x","reason":"deletes"}}"#))
        XCTAssertEqual(s.items[0].approvals.first?.state, .pending)
        XCTAssertEqual(s.items[0].status, "waiting for your approval")
        s.setApproval("ap1", .allowed)
        XCTAssertEqual(s.items[0].approvals.first?.state, .allowed)

        _ = s.apply(ev("{\"type\":\"lane\",\"turnId\":\"t1\",\"event\":{\"type\":\"turn_finished\",\"entry\":\(entry("b1", text: "Hello, done.", extra: ",\"steps\":[{\"label\":\"$ ls -la\",\"exit\":0}]")),\"bot\":\(bot)}}"))
        XCTAssertFalse(s.items[0].live)
        XCTAssertEqual(s.items[0].entry.text, "Hello, done.")
        // the live steps (with output) win over the saved ones
        XCTAssertEqual(s.items[0].shownSteps.first?.output, "a\n")
    }

    func testCommandOutputIsCappedLikeTheWeb() {
        var s = LaneState()
        _ = s.apply(ev("{\"type\":\"lane\",\"turnId\":\"t1\",\"event\":{\"type\":\"turn_started\",\"entry\":\(entry("b1")),\"bot\":\(bot)}}"))
        _ = s.apply(ev(#"{"type":"lane","turnId":"t1","event":{"type":"command","entryId":"b1","command":"yes"}}"#))
        let chunk = String(repeating: "y", count: 40_000)
        for _ in 0..<3 { _ = s.apply(ev("{\"type\":\"lane\",\"turnId\":\"t1\",\"event\":{\"type\":\"command_output\",\"entryId\":\"b1\",\"data\":\"\(chunk)\"}}")) }
        XCTAssertEqual(s.items[0].steps[0].output?.count, 80_000)
    }

    func testASilentTeammateLeavesNothing() {
        var s = LaneState()
        // a quiet turn is out of sight until it says something
        _ = s.apply(ev("{\"type\":\"lane\",\"turnId\":\"t1\",\"event\":{\"type\":\"turn_started\",\"entry\":\(entry("q1")),\"bot\":\(bot),\"quiet\":true}}"))
        XCTAssertEqual(s.visibleItems.count, 0)
        // and at the end of the round, one that never spoke is gone
        _ = s.apply(ev(#"{"type":"done","turnId":"t1","added":[],"aborted":false}"#))
        XCTAssertTrue(s.items.isEmpty)
        // a reply the server marks silent is removed, wherever it comes from
        _ = s.apply(ev("{\"type\":\"lane\",\"turnId\":\"t2\",\"event\":{\"type\":\"turn_started\",\"entry\":\(entry("w1")),\"bot\":\(bot)}}"))
        _ = s.apply(ev("{\"type\":\"lane\",\"turnId\":\"t2\",\"event\":{\"type\":\"turn_finished\",\"entry\":\(entry("w1", extra: ",\"silent\":true")),\"bot\":\(bot)}}"))
        XCTAssertTrue(s.items.isEmpty)
        s.items.append(LaneItem(entry: Entry(id: "w2", kind: "bot", text: "x", at: "")))
        _ = s.apply(ev("{\"type\":\"done\",\"turnId\":\"t3\",\"added\":[\(entry("w2", extra: ",\"silent\":true"))],\"aborted\":false}"))
        XCTAssertTrue(s.items.isEmpty)
        // a finished reply with nothing in it is hidden
        s.items.append(LaneItem(entry: Entry(id: "e1", kind: "bot", text: "", at: "")))
        XCTAssertEqual(s.visibleItems.count, 0)
    }

    func testTheEndOfARoundSettlesEverything() {
        var s = LaneState()
        _ = s.apply(ev(#"{"type":"started","turnId":"t1"}"#))
        _ = s.apply(ev("{\"type\":\"lane\",\"turnId\":\"t1\",\"event\":{\"type\":\"turn_started\",\"entry\":\(entry("b1")),\"bot\":\(bot)}}"))
        _ = s.apply(ev(#"{"type":"lane","turnId":"t1","event":{"type":"text","entryId":"b1","text":"partial"}}"#))
        _ = s.apply(ev("{\"type\":\"done\",\"turnId\":\"t1\",\"added\":[\(entry("b1", text: "partial", seq: 9)),\(entry("n1", "note", text: "☁️ Started"))],\"aborted\":true,\"error\":\"Stopped by you\"}"))
        XCTAssertNil(s.running)
        XCTAssertFalse(s.items[0].live)
        XCTAssertTrue(s.items[0].stopped)
        XCTAssertEqual(s.items[0].entry.seq, 9)
        XCTAssertEqual(s.items.map(\.key), ["b1", "n1", "err-t1"])
        XCTAssertEqual(s.items[2].system?.tone, .error)
    }

    func testFeedNotesAndApprovals() {
        var s = LaneState()
        _ = s.apply(ev(#"{"type":"feed","kind":"message","data":{"runId":"run_1","bot":"Engineer","text":"Found 3 issues"}}"#), eventId: "e.1")
        XCTAssertEqual(s.items[0].system?.tone, .cloud)
        XCTAssertEqual(s.items[0].bot?.name, "Engineer")
        // the same event replayed (same id) doesn't double
        _ = s.apply(ev(#"{"type":"feed","kind":"message","data":{"runId":"run_1","bot":"Engineer","text":"Found 3 issues"}}"#), eventId: "e.1")
        XCTAssertEqual(s.items.count, 1)
        // the run's end note with the same report replaces the live message
        _ = s.apply(ev("{\"type\":\"lane\",\"turnId\":\"t1\",\"event\":{\"type\":\"added\",\"entry\":\(entry("end1", "note", text: "☁️ Finished", extra: ",\"runId\":\"run_1\",\"report\":\"Found 3 issues\""))}}"))
        XCTAssertEqual(s.items.map(\.key), ["end1"])

        _ = s.apply(ev(#"{"type":"feed","kind":"box_approval","data":{"id":"ap9","status":"pending","bot":"Ops","tool":"bash","command":"sudo x","reason":"root"}}"#), eventId: "e.2")
        XCTAssertEqual(s.items.last?.entry.text, "Ops wants to run this")
        XCTAssertEqual(s.items.last?.system?.approval?.id, "ap9")
        _ = s.apply(ev(#"{"type":"feed","kind":"box_approval","data":{"id":"ap9","status":"pending"}}"#), eventId: "e.3")
        XCTAssertEqual(s.items.count, 2)
        s.setApproval("ap9", .denied)
        XCTAssertEqual(s.items.last?.system?.approval?.state, .denied)

        _ = s.apply(ev(#"{"type":"feed","kind":"notice","data":{"title":"Goal met","body":"p95 is 640 ms"}}"#), eventId: "e.4")
        XCTAssertEqual(s.items.last?.entry.text, "Goal met\np95 is 640 ms")
        _ = s.apply(ev(#"{"type":"feed","kind":"loop","data":{"runId":"r","loop":{"phase":"review","n":2,"maxLoops":5}}}"#), eventId: "e.5")
        XCTAssertEqual(s.items.last?.entry.text, "Loop 2/5 reviewed")
        _ = s.apply(ev(#"{"type":"feed","kind":"status","data":{"runId":"r","status":"done"}}"#), eventId: "e.6")
        XCTAssertEqual(s.items.count, 4)
    }

    func testClearedDeletedRewoundAndResync() {
        var s = LaneState()
        s.loaded(ThreadPage(entries: [Entry(id: "u1", kind: "user", text: "hi", at: "", seq: 1)], hasMore: true))
        _ = s.sending(clientId: "m-aaaaaaaaaaaaaaaa", text: "again", attachments: [])
        XCTAssertEqual(s.apply(ev(#"{"type":"rewound","fromSeq":1}"#)), [.loadThread])
        XCTAssertEqual(s.items.map(\.key), ["web-m-aaaaaaaaaaaaaaaa"])
        // a page that loads keeps the message still on its way, after the server's entries
        s.loaded(ThreadPage(entries: [Entry(id: "u1", kind: "user", text: "hi", at: "", seq: 1)], hasMore: false))
        XCTAssertEqual(s.items.map(\.key), ["u1", "web-m-aaaaaaaaaaaaaaaa"])
        XCTAssertEqual(s.apply(ev(#"{"type":"resync"}"#)), [.loadThread])
        _ = s.apply(ev(#"{"type":"cleared"}"#))
        XCTAssertTrue(s.items.isEmpty)
        _ = s.apply(ev(#"{"type":"deleted"}"#))
        XCTAssertEqual(s.error, "This chat was deleted.")
        // an event this app doesn't know changes nothing
        XCTAssertEqual(s.apply(ev(#"{"type":"something_new","x":1}"#)), [])
    }

    func testOlderPagesGoInFront() {
        var s = LaneState()
        s.loaded(ThreadPage(entries: [Entry(id: "e5", kind: "user", text: "", at: "", seq: 5)], hasMore: true))
        XCTAssertEqual(s.oldestSeq, 5)
        s.prepend(ThreadPage(entries: [Entry(id: "e3", kind: "user", text: "", at: "", seq: 3), Entry(id: "e5", kind: "user", text: "", at: "", seq: 5)], hasMore: false))
        XCTAssertEqual(s.items.map(\.key), ["e3", "e5"])
        XCTAssertFalse(s.hasMore)
    }

    func testRetryEditAndAnswerAgainControls() {
        var s = LaneState()
        var wake = Entry(id: "b2", kind: "bot", text: "the run ended", at: "")
        wake.wake = true
        var reply = Entry(id: "b1", kind: "bot", text: "sure", at: "")
        reply.ask = AskUser(question: "Which?", options: ["A", "B"], other: true)
        s.loaded(ThreadPage(entries: [Entry(id: "u1", kind: "user", text: "hi", at: ""), reply], hasMore: false))
        var c = s.controls(s.visibleItems)
        XCTAssertEqual(c[1], LaneState.Control(busy: false, latest: true, lastUserId: "u1", after: 0, answerable: true))
        XCTAssertEqual(c[0].after, 1)
        XCTAssertFalse(c[0].latest)
        // a wake reply can't be asked again, but its questions can be answered
        s.items.append(LaneItem(entry: wake))
        c = s.controls(s.visibleItems)
        XCTAssertFalse(c[2].latest)
        XCTAssertTrue(c[2].answerable)
        XCTAssertFalse(c[1].answerable)
        // while a reply runs, nothing is offered
        s.running = "t9"
        XCTAssertTrue(s.controls(s.visibleItems).allSatisfy(\.busy))
    }
}

final class ServerShapesTests: XCTestCase {
    func testChatsAndBotsDecodeFromTheServersShape() throws {
        let chats: [Chat] = try ServerJSON.decode(Data(#"""
        [{"id":"c1","title":"Launch","botIds":["a","b"],"leadId":"a","yolo":true,"talk":"lead","wake":false,"updatedAt":"2026-12-10 10:00:00",
          "last":{"text":"done","at":"2026-12-10T10:00:00Z","botId":null},"telegram":true,"busy":false,
          "layout":{"shape":"pipeline","shapeName":"Pipeline","why":"w","flow":[{"who":"a","does":"x","then":"y"}],"checks":[],"state":[{"path":"shared/x.md","purpose":"p","startsAs":"s"}],
                    "heartbeat":"1h","heartbeatWhy":"","schedules":[],"risks":[{"risk":"r","guard":"g"}],"alternatives":[],"cost":"light","costWhy":""}},
         {"id":"c2","botIds":["a"]}]
        """#.utf8))
        XCTAssertTrue(chats[0].isTeam)
        XCTAssertTrue(chats[0].yoloOn)
        XCTAssertFalse(chats[0].wakeOn)
        XCTAssertEqual(chats[0].talkMode, "lead")
        XCTAssertNil(chats[0].last?.botId)
        XCTAssertEqual(chats[0].layout?.risks.first?.guard_, "g")
        XCTAssertEqual(chats[1].title, "Chat")
        XCTAssertTrue(chats[1].wakeOn)

        let bots: [Bot] = try ServerJSON.decode(Data(#"[{"id":"eng","name":"Engineer","role":"Writes code"},{"id":"x","name":"X","emoji":"🧪","role":"r","mode":"deep","webSearch":false,"machine":"off","learning":{"memory":"off"}}]"#.utf8))
        XCTAssertEqual(bots[0].emoji, "🤖")
        XCTAssertEqual(bots[0].mode, .build)
        XCTAssertEqual(bots[1].mode, .deep)
        XCTAssertEqual(bots[1].machinePolicy, .off)
        XCTAssertEqual(bots[1].learning.memory, .off)
        XCTAssertEqual(bots[1].learning.skills, .ask)
    }

    func testThreadPagesAndTodos() throws {
        let page: ThreadPage = try ServerJSON.decode(Data(#"""
        {"entries":[{"seq":3,"id":"e1","kind":"bot","botId":"eng","text":"Pick one","at":"x","canRate":true,"steps":[{"label":"web_search"}],
                     "ask":{"question":"Which?","options":["A","B"],"other":false}},
                    {"seq":4,"id":"e2","kind":"user","text":"A","at":"x","canRate":false,"attachments":[{"type":"image","mediaType":"image/png","name":"s.png","bytes":10}]}],
         "hasMore":true,"status":{"queued":[]}}
        """#.utf8))
        XCTAssertEqual(page.entries[0].ask?.options, ["A", "B"])
        XCTAssertEqual(page.entries[0].ask?.other, false)
        XCTAssertEqual(page.entries[1].attachments?.first?.type, "image")
        XCTAssertTrue(page.hasMore)
        XCTAssertNil(page.status.running)
        let todos: [Todo] = try ServerJSON.decode(Data(#"[{"n":1,"title":"Report","status":"open","owner":"eng","runId":"r1","note":null,"createdBy":"bot","runStatus":"waiting"}]"#.utf8))
        XCTAssertTrue(todos[0].waitingOnYou)
    }

    func testSSEKeepsEventIds() {
        var p = SSEParser()
        XCTAssertNil(p.message(": connected"))
        XCTAssertNil(p.message("id: e1.4"))
        XCTAssertNil(p.message(#"data: {"type":"cleared"}"#))
        let m = p.message("")
        XCTAssertEqual(m?.id, "e1.4")
        XCTAssertEqual(m?.hubEvent, .cleared)
        XCTAssertNil(p.message("event: resync"))
        XCTAssertNil(p.message(#"data: {"type":"resync","reason":"slow"}"#))
        let r = p.message("")
        XCTAssertEqual(r?.hubEvent, .resync)
        // an event without an id keeps the last one, as EventSource does
        XCTAssertEqual(r?.id, "e1.4")
    }
}

final class FormatTests: XCTestCase {
    func testBotColoursMatchTheWebApp() {
        // computed with the web app's own hueOf (server/web/src/ui/Avatar.tsx)
        for (id, i) in [("eng", 4), ("lead", 6), ("bot_1a2b3c4d5e6f7a8b", 6), ("Designer", 5), ("ربات-۱", 6), ("🤖x", 6)] {
            XCTAssertEqual(Format.hueIndex(id), i, id)
        }
    }

    func testTimesAndMoney() {
        let now = Format.date("2026-12-10T12:00:00Z")!
        XCTAssertEqual(Format.ago("2026-12-10T11:59:30Z", now: now), "now")
        XCTAssertEqual(Format.ago("2026-12-10T11:55:00.000Z", now: now), "5m")
        XCTAssertEqual(Format.ago("2026-12-10 09:00:00", now: now), "3h")
        XCTAssertEqual(Format.ago("2026-12-08T12:00:00Z", now: now), "2d")
        XCTAssertEqual(Format.ago("2026-12-10T12:30:00Z", now: now), "in 30m")
        XCTAssertEqual(Format.usd(nil), "—")
        XCTAssertEqual(Format.usd(0.004), "<$0.01")
        XCTAssertEqual(Format.usd(1.5), "$1.50")
        XCTAssertEqual(Format.tone("running"), .ember)
        XCTAssertEqual(Format.stripLeadingEmoji("📄 Read a file"), "Read a file")
        XCTAssertEqual(Format.stripLeadingEmoji("Read 2 files"), "Read 2 files")
        XCTAssertTrue(Format.clientId().range(of: #"^m-[0-9a-f]{16}$"#, options: .regularExpression) != nil)
    }

    func testAttachmentsFollowTheServersRules() throws {
        XCTAssertThrowsError(try OutgoingAttachment.image(name: "a.bmp", mediaType: "image/bmp", data: Data([1]))) { XCTAssertEqual($0 as? OutgoingAttachment.Problem, .imageType("a.bmp")) }
        let t = try OutgoingAttachment.file(name: "notes.md", mediaType: "text/markdown", data: Data("hi".utf8))
        XCTAssertEqual(t.kind, .text)
        XCTAssertEqual(t.data, "aGk=")
        XCTAssertThrowsError(try OutgoingAttachment.file(name: "bin.dat", mediaType: "application/octet-stream", data: Data([0, 1, 2])))
        XCTAssertThrowsError(try OutgoingAttachment.file(name: "big.txt", mediaType: "text/plain", data: Data(repeating: 65, count: 300_001)))
        XCTAssertEqual(try OutgoingAttachment.file(name: "a.pdf", mediaType: "application/pdf", data: Data([1])).kind, .pdf)
    }
}
