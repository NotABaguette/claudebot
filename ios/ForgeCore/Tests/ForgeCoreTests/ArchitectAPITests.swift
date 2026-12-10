import XCTest
@testable import ForgeCore

/// The team architect's records, shaped as server/src/architect.ts sends them (normalizeStep, applyDesign).
final class ArchitectAPITests: XCTestCase {
    // normalizeStep with questions: the design is null
    static let questionsJSON = """
    {"kind":"questions","note":"Two things would change how I split this.","questions":[
      {"id":"cadence","question":"How often do prices need checking?","why":"whether it runs on a schedule","options":["Every week","Every day","When I ask"]},
      {"id":"q2","question":"Who sees the numbers?","why":"","options":[]}],"design":null}
    """

    // normalizeStep with a design: camelCase layout (normalizeLayout), members with existingId, changes only when set
    static let designJSON = """
    {"kind":"design","note":"I kept your researcher and added a checker, because prices go to customers.","questions":[],
     "design":{"title":"Price Watch","goal":"A checked weekly price sheet with what to change","summary":"The collector gathers prices; the checker checks them.",
      "kickoff":"Collect this week's prices for my ten products.",
      "layout":{"shape":"maker_and_checker","shapeName":"One collector, one checker","why":"Prices are costly to get wrong.",
        "flow":[{"who":"Researcher","does":"Collects prices from three competitors","then":"hands the sheet to Checker"},{"who":"checker ","does":"Checks every number","then":"done"},{"who":"","does":"Reviews the week","then":""}],
        "checks":[{"what":"Every price","by":"Checker","when":"before you see it"}],
        "state":[{"path":"prices.md","purpose":"The weekly price sheet","owner":"Researcher","startsAs":"| product | ours | a | b | c |"},{"path":"decisions.md","purpose":"Why prices changed","owner":"","startsAs":""}],
        "heartbeat":"1h","heartbeatWhy":"","schedules":[{"title":"Weekly prices","cron":"0 9 * * 1","task":"Collect and check this week's prices."}],
        "risks":[{"risk":"Stale prices","guard":"Every row has its date and source"}],
        "alternatives":[{"option":"One bot that checks its own work","tradeoff":"Cheaper, but nobody else checks the numbers"}],
        "cost":"moderate","costWhy":"One run a week, two bots"},
      "charter":"# How we work\\n\\n1. The researcher collects.\\n2. The checker checks.",
      "metric":{"name":"Products checked","unit":"products","target":10,"direction":"higher"},
      "members":[
        {"existingId":"bot_aa11","name":"Researcher","emoji":"🔎","role":"Finds prices","instructions":"You collect prices.","mode":"deep","webSearch":true,"machine":"off","owns":"the sources","why":"Kept: it knows the sources.","lead":true,"changes":["instructions","mode"]},
        {"existingId":null,"name":"Checker","emoji":"✅","role":"Checks every number","instructions":"You check numbers.","mode":"build","webSearch":false,"machine":"askRisky","owns":"the criteria","why":"Prices go out.","lead":false}]}}
    """

    func testDecodesQuestions() throws {
        let step = try BackendClient.decoder.decode(ArchitectStep.self, from: Data(Self.questionsJSON.utf8))
        XCTAssertEqual(step.kind, "questions")
        XCTAssertFalse(step.isDesign)
        XCTAssertNil(step.design)
        XCTAssertEqual(step.questions.map(\.id), ["cadence", "q2"])
        XCTAssertEqual(step.questions[0].options.count, 3)
        XCTAssertEqual(step.questions[0].why, "whether it runs on a schedule")
        XCTAssertEqual(step.note, "Two things would change how I split this.")
    }

    func testDecodesDesign() throws {
        let step = try BackendClient.decoder.decode(ArchitectStep.self, from: Data(Self.designJSON.utf8))
        XCTAssertTrue(step.isDesign)
        let d = try XCTUnwrap(step.design)
        XCTAssertEqual(d.title, "Price Watch")
        XCTAssertEqual(d.layout.shapeName, "One collector, one checker")
        XCTAssertEqual(d.layout.flow.count, 3)
        XCTAssertEqual(d.layout.state[0].startsAs, "| product | ours | a | b | c |")
        XCTAssertEqual(d.layout.risks[0].guard_, "Every row has its date and source")
        XCTAssertEqual(d.layout.heartbeat, "1h")
        XCTAssertEqual(d.metric?.target, 10)
        XCTAssertEqual(d.charter, "# How we work\n\n1. The researcher collects.\n2. The checker checks.")

        let (mine, new) = (d.members[0], d.members[1])
        XCTAssertEqual(mine.key, "bot_aa11", "one of your bots is keyed by its id")
        XCTAssertEqual(mine.mode, .deep)
        XCTAssertEqual(mine.machine, .off)
        XCTAssertTrue(mine.isChanged)
        XCTAssertEqual(mine.changeNames, "instructions, thinking")
        XCTAssertNil(new.existingId)
        XCTAssertTrue(new.key.hasPrefix("draft_"), new.key)
        XCTAssertEqual(new.key.count, "draft_".count + 16)
        XCTAssertNil(new.changes)
        XCTAssertFalse(new.webSearch)

        XCTAssertEqual(d.reused, 1)
        XCTAssertEqual(d.subtitle, "One collector, one checker · 2 bots (1 yours, 1 new)")
        XCTAssertEqual(d.member(named: "checker ")?.name, "Checker", "flow names match members whatever the case")
        XCTAssertNil(d.member(named: ""))
        XCTAssertTrue(d.hasExtras)
        XCTAssertFalse(d.newMemberIncomplete)
    }

    func testDecodesLeniently() throws {
        let odd = #"{"kind":"design","note":null,"design":{"title":"T","layout":{"shape":"pipeline"},"metric":null,"members":[{"name":"X","mode":"turbo","machine":"root","lead":1,"extra":true}],"future":1}}"#
        let step = try BackendClient.decoder.decode(ArchitectStep.self, from: Data(odd.utf8))
        let d = try XCTUnwrap(step.design)
        XCTAssertEqual(step.note, "")
        XCTAssertEqual(step.questions, [])
        XCTAssertEqual(d.layout.shape, "pipeline")
        XCTAssertEqual(d.layout.flow, [])
        XCTAssertEqual(d.layout.heartbeat, "off")
        XCTAssertNil(d.metric)
        XCTAssertFalse(d.hasExtras)
        XCTAssertEqual(d.members[0].mode, .build)
        XCTAssertEqual(d.members[0].machine, .askRisky)
        XCTAssertEqual(d.members[0].emoji, "🤖")
        XCTAssertTrue(d.members[0].lead)
        XCTAssertTrue(d.newMemberIncomplete, "a new bot with no role can't be created")

        let bare = try BackendClient.decoder.decode(ArchitectStep.self, from: Data("{}".utf8))
        XCTAssertEqual(bare.kind, "questions")
        XCTAssertFalse(bare.isDesign)
    }

    func testDecodesApplied() throws {
        // applyDesign's answer (201)
        let json = #"{"chatId":"chat_0123456789abcdef","botIds":["bot_aa11","bot_ffee"],"created":["bot_ffee"],"updated":["bot_aa11"],"seeded":["charter.md","prices.md"],"goalId":"goal_1","schedules":["rtn_1"],"heartbeat":true}"#
        let a = try BackendClient.decoder.decode(ArchitectApplied.self, from: Data(json.utf8))
        XCTAssertEqual(a.chatId, "chat_0123456789abcdef")
        XCTAssertEqual(a.created, ["bot_ffee"])
        XCTAssertEqual(a.seeded, ["charter.md", "prices.md"])
        XCTAssertTrue(a.heartbeat)
        let noGoal = try BackendClient.decoder.decode(ArchitectApplied.self, from: Data(#"{"chatId":"c","botIds":["b"],"created":[],"updated":[],"seeded":[],"schedules":[],"heartbeat":false}"#.utf8))
        XCTAssertNil(noGoal.goalId)
    }

    /// The request bodies use the server's own (camelCase) names: `wire()` and `applyDesign` read
    /// existingId, shapeName, startsAs, heartbeatWhy and costWhy as they are.
    func testEncodesRequests() throws {
        let step = try BackendClient.decoder.decode(ArchitectStep.self, from: Data(Self.designJSON.utf8))
        let turn = ArchitectTurn(step: step, message: "Fewer bots")
        let body = try JSONValue.parse(BackendClient.encoder.encode(ArchitectRequest(need: "Track my prices", turns: [turn])))
        XCTAssertEqual(body["need"]?.string, "Track my prices")
        XCTAssertNil(body["goal"], "no goal: left out, as the web app sends undefined")
        XCTAssertNil(body["chatId"])
        XCTAssertNil(body["designNow"])
        let sent = try XCTUnwrap(body["turns"]?.array?.first)
        XCTAssertEqual(sent["message"]?.string, "Fewer bots")
        XCTAssertNil(sent["answers"])
        let design = try XCTUnwrap(sent["step"]?["design"])
        XCTAssertEqual(design["layout"]?["shapeName"]?.string, "One collector, one checker")
        XCTAssertEqual(design["layout"]?["costWhy"]?.string, "One run a week, two bots")
        XCTAssertEqual(design["layout"]?["state"]?.array?.first?["startsAs"]?.string, "| product | ours | a | b | c |")
        XCTAssertEqual(design["layout"]?["risks"]?.array?.first?["guard"]?.string, "Every row has its date and source")
        let members = try XCTUnwrap(design["members"]?.array)
        XCTAssertEqual(members[0]["existingId"]?.string, "bot_aa11")
        XCTAssertEqual(members[0]["changes"]?.array?.count, 2)
        XCTAssertEqual(members[1]["existingId"], .null, "a new bot is sent with existingId null")
        XCTAssertNil(members[1]["changes"])
        XCTAssertEqual(members[1]["webSearch"]?.bool, false)
        XCTAssertEqual(members[1]["machine"]?.string, "askRisky")

        let questions = try BackendClient.decoder.decode(ArchitectStep.self, from: Data(Self.questionsJSON.utf8))
        let skip = try JSONValue.parse(BackendClient.encoder.encode(ArchitectRequest(need: "n", goal: "g", chatId: "chat_1", turns: [ArchitectTurn(step: questions, answers: [:])], designNow: true)))
        XCTAssertEqual(skip["designNow"]?.bool, true)
        XCTAssertEqual(skip["chatId"]?.string, "chat_1")
        XCTAssertEqual(skip["goal"]?.string, "g")
        XCTAssertEqual(skip["turns"]?.array?.first?["answers"], .object([:]))
        XCTAssertEqual(skip["turns"]?.array?.first?["step"]?["design"], .null)

        let apply = try JSONValue.parse(BackendClient.encoder.encode(ArchitectApplyRequest(chatId: nil, design: step.design!, enable: ArchitectEnable(metric: true, schedules: [0]), timezone: "Europe/Berlin")))
        XCTAssertNil(apply["chatId"])
        XCTAssertEqual(apply["timezone"]?.string, "Europe/Berlin")
        XCTAssertEqual(apply["enable"], ["metric": true, "heartbeat": false, "schedules": [0]])
        XCTAssertEqual(apply["design"]?["metric"]?["target"]?.int, 10)
        XCTAssertEqual(apply["design"]?["title"]?.string, "Price Watch")
    }

    func testConversation() throws {
        var s = ArchitectSession(need: "Track my prices every week", goal: "")
        XCTAssertEqual(s.stage, .brief)
        XCTAssertTrue(s.kickoff)
        XCTAssertEqual(s.turns(after: nil), [], "the opening brief sends no turns")
        XCTAssertEqual(s.turns(after: .message("x")), [], "nothing to answer yet")

        s.begin(at: Date(timeIntervalSince1970: 100))
        XCTAssertTrue(s.thinking)
        let questions = try BackendClient.decoder.decode(ArchitectStep.self, from: Data(Self.questionsJSON.utf8))
        s.receive(questions, turns: [], redesign: false)
        XCTAssertEqual(s.stage, .questions)
        XCTAssertFalse(s.thinking)
        XCTAssertEqual(s.answeredCount, 0)
        s.answers = ["cadence": "Every week", "q2": "  "]
        XCTAssertEqual(s.answeredCount, 1, "a blank answer doesn't count")

        let answered = s.turns(after: .answers(s.answers))
        XCTAssertEqual(answered.count, 1)
        XCTAssertEqual(answered[0].answers?["cadence"], "Every week")
        XCTAssertEqual(answered[0].step.kind, "questions")

        let design = try BackendClient.decoder.decode(ArchitectStep.self, from: Data(Self.designJSON.utf8))
        s.enable = ArchitectEnable(metric: true)
        s.receive(design, turns: answered, redesign: false)
        XCTAssertEqual(s.stage, .design)
        XCTAssertEqual(s.turns.count, 1)
        XCTAssertEqual(s.answers, [:])
        XCTAssertEqual(s.enable, ArchitectEnable(), "the extras start off with every design")
        XCTAssertTrue(s.kickoff, "a new team sends a first message by default")
        XCTAssertEqual(s.design?.members.first?.key, "bot_aa11")

        // your edits go back with the change you ask for
        s.design?.title = "Prices"
        s.design?.removeMember("bot_aa11")
        let revise = s.turns(after: .message("Make it cheaper to run"))
        XCTAssertEqual(revise.count, 2)
        XCTAssertEqual(revise[1].step.design?.title, "Prices")
        XCTAssertEqual(revise[1].step.design?.members.count, 1)
        XCTAssertEqual(revise[1].message, "Make it cheaper to run")
        XCTAssertNil(revise[1].answers)
        XCTAssertEqual(s.step?.design?.title, "Price Watch", "the step keeps what the architect wrote")

        s.receive(design, turns: revise, redesign: true)
        XCTAssertFalse(s.kickoff, "a redesign sends no first message by default")
        XCTAssertEqual(s.turns.count, 2)

        // the session is saved without what is only true while it runs
        s.begin()
        s.failed("boom")
        XCTAssertEqual(s.error, "boom")
        s.begin()
        let saved = try JSONDecoder().decode(ArchitectSession.self, from: JSONEncoder().encode(s))
        XCTAssertFalse(saved.thinking)
        XCTAssertNil(saved.since)
        XCTAssertEqual(saved.error, "")
        XCTAssertEqual(saved.stage, .design)
        XCTAssertEqual(saved.turns, s.turns)
        XCTAssertEqual(saved.design, s.design)
        XCTAssertFalse(saved.kickoff)

        let answersSaved = try JSONDecoder().decode(ArchitectSession.self, from: JSONEncoder().encode(ArchitectSession(need: "n")))
        XCTAssertTrue(answersSaved.kickoff)
        XCTAssertEqual(answersSaved.stage, .brief)
    }

    func testEditingMembers() throws {
        var d = try XCTUnwrap(try BackendClient.decoder.decode(ArchitectStep.self, from: Data(Self.designJSON.utf8)).design)
        let checker = d.members[1].key
        d.makeLead(checker)
        XCTAssertEqual(d.members.map(\.lead), [false, true])
        d.removeMember(checker)
        XCTAssertEqual(d.members.map(\.lead), [true], "with the lead gone, the first one leads")
        d.removeMember("bot_aa11")
        XCTAssertTrue(d.members.isEmpty)

        let key = try XCTUnwrap(d.addNewMember())
        XCTAssertTrue(d.members[0].lead, "the first member of an empty team leads")
        XCTAssertEqual(d.members[0].why, "Added by you.")
        XCTAssertTrue(d.members[0].webSearch)
        XCTAssertEqual(d.members[0].mode, .build)
        XCTAssertEqual(d.members[0].machine, .askRisky)
        XCTAssertTrue(d.newMemberIncomplete)
        d.updateMember(key) { $0.name = "Writer"; $0.role = "Writes the issues" }
        XCTAssertFalse(d.newMemberIncomplete)

        let bot = Bot(id: "bot_x", name: "Scout", emoji: "🧭", role: "Finds stories", instructions: "You find stories.", mode: .fast, webSearch: false, machine: .off)
        XCTAssertEqual(d.available(from: [bot]).map(\.id), ["bot_x"])
        d.addExisting(bot)
        d.addExisting(bot)
        XCTAssertEqual(d.members.count, 2, "a bot joins once")
        XCTAssertEqual(d.available(from: [bot]), [])
        let scout = d.members[1]
        XCTAssertEqual(scout.key, "bot_x")
        XCTAssertEqual(scout.existingId, "bot_x")
        XCTAssertFalse(scout.lead)
        XCTAssertEqual(scout.mode, .fast)
        XCTAssertEqual(scout.machine, .off)
        XCTAssertEqual(scout.owns, "")
        XCTAssertEqual(d.reused, 1)

        while d.canAddMember { d.addNewMember() }
        XCTAssertEqual(d.members.count, ArchitectDesign.maxMembers)
        XCTAssertNil(d.addNewMember())

        let draft = d.asDraft()
        XCTAssertEqual(draft.members[1].key, "bot_x")
        XCTAssertNotEqual(draft.members[0].key, d.members[0].key, "new bots get a fresh draft key")
    }

    func testWords() {
        XCTAssertEqual(ArchitectText.cronInWords("5 * * * *"), "Every hour")
        XCTAssertEqual(ArchitectText.cronInWords("0 */4 * * *"), "Every 4 hours")
        XCTAssertEqual(ArchitectText.cronInWords("0 9 * * *"), "Every day at 09:00")
        XCTAssertEqual(ArchitectText.cronInWords(" 30 17 * * 1-5 "), "Weekdays at 17:30")
        XCTAssertEqual(ArchitectText.cronInWords("0 8 * * 1,3"), "Mondays and Wednesdays at 08:00")
        XCTAssertEqual(ArchitectText.cronInWords("0 8 * * 7"), "Sundays at 08:00")
        XCTAssertEqual(ArchitectText.cronInWords("15 6 1 * *"), "Day 1 of each month at 06:15")
        XCTAssertEqual(ArchitectText.cronInWords("0 9 * 1 *"), "0 9 * 1 *", "a month: as written")
        XCTAssertEqual(ArchitectText.cronInWords("0 9-17 * * *"), "0 9-17 * * *")
        XCTAssertEqual(ArchitectText.cronInWords("0 9 * * 1,,3"), "0 9 * * 1,,3")
        XCTAssertEqual(ArchitectText.cronInWords("0 9 * * 8"), "0 9 * * 8")
        XCTAssertEqual(ArchitectText.cronInWords("0 9 1 * 1"), "0 9 1 * 1")
        XCTAssertEqual(ArchitectText.cronInWords("@daily"), "@daily")

        XCTAssertEqual(ArchitectText.thinkingLine(seconds: 0), "Reading what you need")
        XCTAssertEqual(ArchitectText.thinkingLine(seconds: 9), "Tracing one piece of work from start to finish")
        XCTAssertEqual(ArchitectText.thinkingLine(seconds: 600), "Weighing other layouts")
        XCTAssertEqual(ArchitectText.clock(seconds: 65), "1:05")
        XCTAssertEqual(ArchitectText.clock(seconds: 0), "0:00")

        XCTAssertEqual(ArchitectText.cost("light"), "Light to run")
        XCTAssertEqual(ArchitectText.cost("heavy"), "Heavy to run")
        XCTAssertEqual(ArchitectText.heartbeat("30m"), "every 30 minutes")
        XCTAssertEqual(ArchitectText.changeName("webSearch"), "web search")
        XCTAssertEqual(ArchitectText.changeName("machine"), "machine access")

        XCTAssertEqual(ArchitectText.metricDetail(ArchitectMetric(name: "Issues closed", unit: "issues", target: 10, direction: "higher")),
                       "Target: at least 10 issues. The team reports the number with evidence and reviews it weekly.")
        XCTAssertEqual(ArchitectText.metricDetail(ArchitectMetric(name: "Cost", unit: "USD", target: 2.5, direction: "lower")),
                       "Target: at most 2.5 USD. The team reports the number with evidence and reviews it weekly.")
        XCTAssertEqual(ArchitectText.metricDetail(ArchitectMetric(name: "Readers")), "The team reports the number with evidence and reviews it weekly.")

        var e = ArchitectEnable()
        e.toggle(schedule: 1)
        e.toggle(schedule: 0)
        XCTAssertEqual(e.schedules, [1, 0])
        e.toggle(schedule: 1)
        XCTAssertEqual(e.schedules, [0])
        XCTAssertTrue(e.has(schedule: 0))
    }
}
