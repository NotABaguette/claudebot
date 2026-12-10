import XCTest
@testable import ForgeCore
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

/// The team editor and the bot editor (server/web/src/screens/Teams.tsx), against the JSON the server sends
/// (server/src/index.ts: GET /bots, GET /chats/:id, PUT /bots/:id, PUT /chats/:id, DELETE /bots/:id).
final class TeamsAPITests: XCTestCase {
    // GET /chats/:id: the chat record as saved, plus updatedAt and the lane status
    let teamChat = """
    {"id":"chat_0123456789abcdef","title":"Launch team","botIds":["bot_a","bot_b","bot_c"],"leadId":"bot_b","goal":"Ship v2",
     "repo":{"url":"https://github.com/you/project","branch":"dev"},
     "layout":{"shape":"lead_and_specialists","shapeName":"Lead and specialists","why":"One owner, two helpers.","flow":[{"who":"Ada","does":"plans","then":"hands off"}],
       "checks":[],"state":[],"heartbeat":"off","heartbeatWhy":"","schedules":[],"risks":[{"risk":"drift","guard":"weekly review"}],"alternatives":[],"cost":"moderate","costWhy":""},
     "wake":false,"talk":"lead","yolo":true,"updatedAt":"2026-12-10T09:00:00.000Z","status":{"queued":[]}}
    """

    // GET /bots: each bot's saved JSON plus updatedAt
    let botsJSON = """
    [{"id":"bot_a","name":"Ada","emoji":"🛠","role":"Engineer","instructions":"Tests first.","mode":"deep","webSearch":false,"machine":"free",
      "learning":{"memory":"ask","skills":"off"},"voice":"com.apple.voice.Samantha","pinned":{"x":1},"updatedAt":"2026-12-10T09:00:00.000Z"},
     {"id":"bot_b","name":"Bo","role":"Researcher","updatedAt":"2026-12-09T09:00:00.000Z"}]
    """

    func testDecodesAChatIntoTheTeamEditor() throws {
        let chat = try BackendClient.decoder.decode(Chat.self, from: Data(teamChat.utf8))
        XCTAssertEqual(chat.layout?.shapeName, "Lead and specialists")
        XCTAssertEqual(chat.layout?.why, "One owner, two helpers.")
        XCTAssertNil(chat.status?.running)

        let d = TeamDraft(chat: chat)
        XCTAssertFalse(d.isNew)
        XCTAssertEqual(d.title, "Launch team")
        XCTAssertEqual(d.botIds, ["bot_a", "bot_b", "bot_c"])
        XCTAssertEqual(d.lead, "bot_b")
        XCTAssertEqual(d.goal, "Ship v2")
        XCTAssertEqual(d.repo, "https://github.com/you/project")
        XCTAssertEqual(d.branch, "dev")
        XCTAssertFalse(d.wake)
        XCTAssertEqual(d.talk, .lead)
        XCTAssertTrue(d.yolo)
        XCTAssertEqual(d.pickedText, "3 picked")
        XCTAssertEqual(d.titlePlaceholder, "e.g. Launch team")

        // a solo chat made before wake, talk and yolo existed: wake on, everyone may speak, YOLO off
        let solo = try BackendClient.decoder.decode(Chat.self, from: Data(#"{"id":"chat_1","title":"Ada","botIds":["bot_a"],"updatedAt":"2026-12-10T09:00:00.000Z","status":{"running":"t1","queued":["t2"]}}"#.utf8))
        let s = TeamDraft(chat: solo)
        XCTAssertNil(solo.layout)
        XCTAssertEqual(solo.status?.running, "t1")
        XCTAssertTrue(s.wake)
        XCTAssertEqual(s.talk, .all)
        XCTAssertFalse(s.yolo)
        XCTAssertEqual(s.repo, "")
        XCTAssertEqual(s.titlePlaceholder, "Optional")
        // an unknown talk value reads as "all"
        let odd = try BackendClient.decoder.decode(Chat.self, from: Data(#"{"id":"c","title":"t","botIds":["a","b"],"talk":"loud","yolo":1}"#.utf8))
        XCTAssertEqual(TeamDraft(chat: odd).talk, .all)
        XCTAssertFalse(TeamDraft(chat: odd).yolo)
    }

    func testPickingBotsAndTheLead() {
        var d = TeamDraft()
        XCTAssertTrue(d.isNew)
        XCTAssertTrue(d.wake)
        XCTAssertEqual(d.talk, .all)
        XCTAssertNil(d.lead)
        XCTAssertEqual(d.pickedText, "")
        d.toggle("bot_b"); d.toggle("bot_a")
        XCTAssertEqual(d.botIds, ["bot_b", "bot_a"], "kept in the order picked")
        XCTAssertEqual(d.lead, "bot_b", "the first picked leads until you pick one")
        d.leadId = "bot_a"
        XCTAssertEqual(d.lead, "bot_a")
        d.toggle("bot_a")
        XCTAssertEqual(d.lead, "bot_b", "a lead left out of the team is no longer the lead")
        d.set("bot_c", included: true); d.set("bot_c", included: true)
        XCTAssertEqual(d.botIds, ["bot_b", "bot_c"])
        d.set("bot_b", included: false)
        XCTAssertEqual(d.botIds, ["bot_c"])
        XCTAssertFalse(d.isTeam)
    }

    func testTeamBodyIsWhatTheWebAppSends() throws {
        let bots = try BackendClient.decoder.decode([Bot].self, from: Data(botsJSON.utf8))

        var d = TeamDraft()
        XCTAssertThrowsError(try d.body(id: "chat_x", bots: bots)) { XCTAssertEqual(($0 as? TeamFormError)?.message, "Pick at least one bot") }
        for id in ["a", "b", "c", "d", "e", "f"] { d.toggle(id) }
        XCTAssertThrowsError(try d.body(id: "chat_x", bots: bots)) { XCTAssertEqual($0.localizedDescription, "A team can have at most 5 bots") }

        // one bot: titled after it, no lead, blanks left out
        var solo = TeamDraft()
        solo.toggle("bot_a")
        solo.title = "   "; solo.goal = "  "; solo.repo = " "; solo.branch = "main"; solo.leadId = "bot_a"
        XCTAssertEqual(try solo.body(id: "chat_x", bots: bots),
                       ["id": "chat_x", "title": "Ada", "botIds": ["bot_a"], "wake": true, "talk": "all", "yolo": false])

        // a team: the lead, the trimmed goal and repo, the switches
        var team = TeamDraft()
        team.toggle("bot_a"); team.toggle("bot_b")
        team.goal = "  Ship v2 \n"; team.repo = " https://github.com/you/project "; team.branch = "  "
        team.talk = .lead; team.yolo = true; team.wake = false
        XCTAssertEqual(try team.body(id: "chat_x", bots: bots),
                       ["id": "chat_x", "title": "Team", "botIds": ["bot_a", "bot_b"], "leadId": "bot_a", "goal": "Ship v2",
                        "repo": ["url": "https://github.com/you/project"], "wake": false, "talk": "lead", "yolo": true])
        team.title = " Launch "; team.branch = " dev "
        let b = try team.body(id: "chat_x", bots: bots)
        XCTAssertEqual(b["title"], "Launch")
        XCTAssertEqual(b["repo"], ["url": "https://github.com/you/project", "branch": "dev"])
    }

    func testBotFormKeepsTheRecordAsTheServerSentIt() throws {
        let forms = try JSONValue.parse(botsJSON).array!.map(BotForm.init(record:))
        var ada = forms[0]
        XCTAssertEqual(ada.id, "bot_a")
        XCTAssertEqual(ada.name, "Ada")
        XCTAssertEqual(ada.emoji, "🛠")
        XCTAssertEqual(ada.instructions, "Tests first.")
        XCTAssertEqual(ada.mode, .deep)
        XCTAssertEqual(ada.machine, .free)
        XCTAssertFalse(ada.webSearch)
        XCTAssertEqual(ada.memory, .ask)
        XCTAssertEqual(ada.skills, .off)
        XCTAssertEqual(ada.voice, "com.apple.voice.Samantha")

        ada.name = "  Ada Lovelace "
        ada.role = " Engineer\n"
        ada.memory = .auto
        ada.voice = nil
        let body = try ada.body()
        XCTAssertEqual(body, [
            "id": "bot_a", "name": "Ada Lovelace", "emoji": "🛠", "role": "Engineer", "instructions": "Tests first.", "mode": "deep",
            "webSearch": false, "machine": "free", "learning": ["memory": "auto", "skills": "off"], "pinned": ["x": 1],
        ], "unknown fields go back as they came; updatedAt is left out")

        // a bare record reads with the web app's defaults, and only what you change is written
        var bo = forms[1]
        XCTAssertEqual(bo.emoji, "")
        XCTAssertEqual(bo.instructions, "")
        XCTAssertEqual(bo.mode, .build)
        XCTAssertEqual(bo.machine, .askRisky)
        XCTAssertTrue(bo.webSearch)
        XCTAssertEqual(bo.memory, .auto)
        XCTAssertEqual(bo.skills, .ask)
        XCTAssertNil(bo.voice)
        XCTAssertEqual(try bo.body(), ["id": "bot_b", "name": "Bo", "role": "Researcher"])
        bo.skills = .auto
        XCTAssertEqual(try bo.body()["learning"], ["skills": "auto"])

        bo.role = "  "
        XCTAssertThrowsError(try bo.body()) { XCTAssertEqual($0.localizedDescription, "A bot needs a name and a role") }
    }

    func testNewBotDefaultsAndPresets() throws {
        var b = BotForm.blank(id: "bot_new")
        XCTAssertEqual(b.record, [
            "id": "bot_new", "name": "", "emoji": "🤖", "role": "", "instructions": "", "mode": "build", "webSearch": true,
            "machine": "askRisky", "learning": ["memory": "auto", "skills": "ask"],
        ])
        XCTAssertThrowsError(try b.body())
        XCTAssertTrue(BotForm.blank().id.hasPrefix("bot_"))
        XCTAssertEqual(BotForm.blank().id.count, 4 + 16)

        XCTAssertEqual(BotFormPreset.all.map(\.name), ["Engineer", "Researcher", "Writer", "PM"])
        b.apply(BotFormPreset.all[3])
        XCTAssertEqual(b.emoji, "📋")
        XCTAssertEqual(b.role, "Product manager who plans, breaks down work and keeps the team on track")
        XCTAssertEqual(try b.body()["name"], "PM")
    }

    func testLimitsAndLabels() {
        XCTAssertEqual(BotForm.clip("🤖🤖🤖🤖🤖", BotForm.emojiLimit), "🤖🤖🤖🤖", "8 UTF-16 units, as the web input counts them")
        XCTAssertEqual(BotForm.clip("👨‍👩‍👧", BotForm.emojiLimit), "👨‍👩‍👧")
        XCTAssertEqual(BotForm.clip("👨‍👩‍👧‍👦", BotForm.emojiLimit), "", "a character is never split")
        XCTAssertEqual(BotForm.clip(String(repeating: "a", count: 45), BotForm.nameLimit).count, 40)
        XCTAssertEqual(BotForm.clip("abc", 40), "abc")

        XCTAssertEqual(BotForm.machineChoices.map(BotForm.label), ["Ask before risky commands", "Ask before every command", "Run freely", "No machine access"])
        XCTAssertEqual(BotForm.learningChoices.map(BotForm.label), ["Keep automatically", "Ask me first", "Off"])
        XCTAssertNil(BotForm.machinePill(.off))
        XCTAssertEqual(BotForm.machinePill(.free), "Runs freely")
        XCTAssertEqual(BotForm.machinePill(.askAlways), "Asks first")
        XCTAssertEqual(BotForm.machinePill(nil), "Asks first")
        XCTAssertEqual(BotForm.deleteQuestion("Ada"), "Delete Ada? Its memory and skills go with it.")
        XCTAssertEqual(TeamTalk.allCases.map(\.label), ["Everyone may speak", "The Lead first"])
        XCTAssertTrue(TeamTalk.lead.hint.hasPrefix("Only the Lead answers."))
    }

    func testRequests() async throws {
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [TeamsStubProtocol.self]
        let client = BackendClient(config: BackendConfig(baseURL: URL(string: "https://forge.test")!, token: "t"), session: URLSession(configuration: config))

        TeamsStubProtocol.reply = (200, Data(botsJSON.utf8))
        let forms = try await client.botForms()
        XCTAssertEqual(forms.map(\.id), ["bot_a", "bot_b"])
        XCTAssertEqual(TeamsStubProtocol.seen.last?.method, "GET")
        XCTAssertEqual(TeamsStubProtocol.seen.last?.path, "/bots")

        TeamsStubProtocol.reply = (200, Data(#"{"ok":true}"#.utf8))
        try await client.saveBotForm(forms[1])
        XCTAssertEqual(TeamsStubProtocol.seen.last?.method, "PUT")
        XCTAssertEqual(TeamsStubProtocol.seen.last?.path, "/bots/bot_b")
        XCTAssertEqual(TeamsStubProtocol.seen.last?.body, ["id": "bot_b", "name": "Bo", "role": "Researcher"])

        var d = TeamDraft()
        d.toggle("bot_b")
        let id = try await client.saveTeam(d, bots: [])
        XCTAssertTrue(id.hasPrefix("chat_"))
        XCTAssertEqual(TeamsStubProtocol.seen.last?.path, "/chats/\(id)")
        XCTAssertEqual(TeamsStubProtocol.seen.last?.body?["title"], "Team")
        XCTAssertEqual(TeamsStubProtocol.seen.last?.body?["id"], .string(id))

        let chat = try BackendClient.decoder.decode(Chat.self, from: Data(teamChat.utf8))
        let saved = try await client.saveTeam(TeamDraft(chat: chat), bots: [])
        XCTAssertEqual(saved, "chat_0123456789abcdef")
        XCTAssertEqual(TeamsStubProtocol.seen.last?.path, "/chats/chat_0123456789abcdef")

        let before = TeamsStubProtocol.seen.count
        do {
            _ = try await client.saveTeam(TeamDraft(), bots: [])
            XCTFail("expected the check to fail")
        } catch let e as TeamFormError {
            XCTAssertEqual(e.message, "Pick at least one bot")
        }
        XCTAssertEqual(TeamsStubProtocol.seen.count, before, "nothing is sent when a check fails")

        TeamsStubProtocol.reply = (409, Data(#"{"error":"remove it from \"Launch team\" first"}"#.utf8))
        do {
            try await client.deleteBot(id: "bot_a")
            XCTFail("expected 409")
        } catch let e as BackendError {
            XCTAssertEqual(e.status, 409)
            XCTAssertEqual(e.message, #"remove it from "Launch team" first"#)
        }
        XCTAssertEqual(TeamsStubProtocol.seen.last?.method, "DELETE")
        XCTAssertEqual(TeamsStubProtocol.seen.last?.path, "/bots/bot_a")

        TeamsStubProtocol.reply = (410, Data(#"{"error":"this bot was deleted"}"#.utf8))
        do {
            try await client.saveBotForm(forms[0])
            XCTFail("expected 410")
        } catch let e as BackendError {
            XCTAssertEqual(e.status, 410)
        }
    }
}

/// Answers every request with `reply` and remembers what was asked.
private final class TeamsStubProtocol: URLProtocol {
    struct Seen { var method: String; var path: String; var body: JSONValue? }
    nonisolated(unsafe) static var reply: (Int, Data) = (200, Data("{}".utf8))
    nonisolated(unsafe) static var seen: [Seen] = []

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

    override func startLoading() {
        var data = request.httpBody
        if data == nil, let stream = request.httpBodyStream {
            stream.open()
            var buf = Data()
            var chunk = [UInt8](repeating: 0, count: 4096)
            while stream.hasBytesAvailable {
                let n = stream.read(&chunk, maxLength: chunk.count)
                if n <= 0 { break }
                buf.append(chunk, count: n)
            }
            stream.close()
            data = buf
        }
        Self.seen.append(Seen(method: request.httpMethod ?? "GET", path: request.url?.path ?? "", body: data.flatMap { try? JSONValue.parse($0) }))
        let (status, body) = Self.reply
        let resp = HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: "HTTP/1.1", headerFields: ["Content-Type": "application/json"])!
        client?.urlProtocol(self, didReceive: resp, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: body)
        client?.urlProtocolDidFinishLoading(self)
    }

    override func stopLoading() {}
}
