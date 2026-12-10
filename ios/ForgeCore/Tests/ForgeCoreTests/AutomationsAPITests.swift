import XCTest
@testable import ForgeCore
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

/// Goals and automations (heartbeat, schedules, triggers): the JSON the server sends (server/src/goals.ts,
/// routines.ts, triggers.ts and their routes in index.ts) and the requests the web app's Automations.tsx makes.
final class AutomationsAPITests: XCTestCase {
    private func decode<T: Decodable>(_ type: T.Type, _ json: String) throws -> T {
        try BackendClient.decoder.decode(T.self, from: Data(json.utf8))
    }

    private func body<T: Encodable>(_ value: T) throws -> String {
        String(decoding: try BackendClient.encoder.encode(value), as: UTF8.self)
    }

    private let now = Format.date("2026-12-10T12:00:00.000Z")!

    // MARK: goals

    /// GET /goals?chatId= : goalView = the goals row plus history, newest first (ORDER BY id DESC).
    func testGoalsDecodeAsTheServerSendsThem() throws {
        let json = #"""
        [{"id":"goal_1a2b3c4d5e6f7a8b","chat_id":"chat_1","title":"Grow newsletter signups","outcome":"More readers for the launch","metric":"weekly signups","unit":"signups","target":200,"direction":"up","cadence":"0 9 * * 1","timezone":"Europe/Berlin","budget_usd":null,"value":140,"status":"active","routine_id":"rtn_9","created_at":"2026-11-01T09:00:00.000Z","updated_at":"2026-12-08T09:00:00.000Z",
          "history":[{"at":"2026-12-08T09:00:00.000Z","value":140,"evidence":"Mailchimp export: 140 new subscribers this week","run_id":"run_3","bot":"Grower"},
                     {"at":"2026-12-01T09:00:00.000Z","value":120,"evidence":"Mailchimp export: 120","run_id":"run_2","bot":"Grower"},
                     {"at":"2026-11-24T09:00:00.000Z","value":100,"evidence":"Mailchimp export: 100","run_id":null,"bot":null}]},
         {"id":"goal_2","chat_id":"chat_1","title":"Faster homepage","outcome":null,"metric":"p95 load","unit":"ms","target":800,"direction":"down","cadence":"0 9 * * *","timezone":"UTC","budget_usd":null,"value":null,"status":"paused","routine_id":"rtn_10","created_at":"2026-12-02T09:00:00.000Z","updated_at":"2026-12-02T09:00:00.000Z","history":[]}]
        """#
        let goals = try decode([Goal].self, json)
        XCTAssertEqual(goals.count, 2)
        let g = goals[0]
        XCTAssertEqual(g.id, "goal_1a2b3c4d5e6f7a8b")
        XCTAssertEqual(g.chatId, "chat_1")
        XCTAssertEqual(g.outcome, "More readers for the launch")
        XCTAssertEqual(g.direction, .up)
        XCTAssertEqual(g.status, .active)
        XCTAssertEqual(g.history.count, 3)
        XCTAssertEqual(g.history.first?.runId, "run_3", "newest first, as sent")
        XCTAssertNil(g.history.last?.bot)
        // the meter runs from the first measurement (100) to the target (200)
        XCTAssertEqual(g.progress ?? -1, 0.4, accuracy: 0.0001)
        XCTAssertEqual(g.valueText, "140")
        XCTAssertEqual(g.unitSuffix, " signups")
        XCTAssertEqual(g.targetText, "(target ≥ 200 signups)")

        let h = goals[1]
        XCTAssertEqual(h.status, .paused)
        XCTAssertEqual(h.direction, .down)
        XCTAssertNil(h.outcome)
        XCTAssertNil(h.progress, "no value, no history: no meter")
        XCTAssertEqual(h.valueText, "—")
        XCTAssertEqual(h.targetText, "(target ≤ 800 ms)")
    }

    func testGoalDecodingIsLenient() throws {
        let g = try decode(Goal.self, #"{"id":"goal_3","chat_id":"c","title":"T","metric":"m","cadence":null,"status":"someday","direction":"sideways","target":"x","extra":{"new":true}}"#)
        XCTAssertEqual(g.status, .active)
        XCTAssertEqual(g.direction, .up)
        XCTAssertEqual(g.cadence, "")
        XCTAssertNil(g.target)
        XCTAssertTrue(g.history.isEmpty)
        XCTAssertNil(g.targetText)
        XCTAssertEqual(g.unitSuffix, "")
    }

    func testGoalMeterLikeTheWeb() throws {
        func goal(target: Double?, value: Double?, history: [Double]) throws -> Goal {
            let h = history.enumerated().map { #"{"at":"2026-12-0\#($0.offset + 1)T00:00:00Z","value":\#($0.element),"evidence":"e"}"# }.joined(separator: ",")
            let t = target.map { String($0) } ?? "null"
            let v = value.map { String($0) } ?? "null"
            return try decode(Goal.self, #"{"id":"g","chat_id":"c","title":"T","metric":"m","target":\#(t),"value":\#(v),"direction":"down","status":"met","history":[\#(h)]}"#)
        }
        // history newest first: the first measurement is the last one
        XCTAssertEqual(try goal(target: 800, value: 900, history: [900, 1000, 1200]).progress ?? -1, 0.75, accuracy: 0.0001)
        XCTAssertEqual(try goal(target: 800, value: 800, history: [800]).progress, 1, "a target equal to the first value is full")
        XCTAssertEqual(try goal(target: 800, value: 1500, history: [1500, 1200]).progress, 0, "clamped at 0")
        XCTAssertEqual(try goal(target: 800, value: 500, history: [500, 1200]).progress, 1, "clamped at 1")
        XCTAssertNil(try goal(target: nil, value: 500, history: [500]).progress)
        XCTAssertNil(try goal(target: 800, value: 500, history: []).progress)
        XCTAssertEqual(Goal.number(12.75), "12.75")
        XCTAssertEqual(Goal.number(-3), "-3")
        XCTAssertEqual(Goal.number(0.5), "0.5")
    }

    /// The web app: {chatId, title, outcome?, metric, unit?, target: Number or null, direction, cadence?, timezone}.
    func testNewGoalBodyLikeTheWeb() throws {
        let full = NewGoal.fromForm(chatId: "chat_1", title: "  Grow newsletter signups ", outcome: " For the launch ", metric: "weekly signups", unit: " signups ",
                                    target: "1,5", direction: .down, cadence: " 0 9 * * 1 ", timezone: "Europe/Berlin")
        XCTAssertEqual(try body(full), #"{"cadence":"0 9 * * 1","chatId":"chat_1","direction":"down","metric":"weekly signups","outcome":"For the launch","target":1.5,"timezone":"Europe/Berlin","title":"Grow newsletter signups","unit":"signups"}"#)
        let bare = NewGoal.fromForm(chatId: "chat_1", title: "T", outcome: " ", metric: "m", unit: "", target: "", direction: .up, cadence: "", timezone: "UTC")
        XCTAssertEqual(try body(bare), #"{"chatId":"chat_1","direction":"up","metric":"m","timezone":"UTC","title":"T"}"#)
        XCTAssertNil(NewGoal.fromForm(chatId: "c", title: "T", outcome: "", metric: "m", unit: "", target: "lots", direction: .up, cadence: "", timezone: "UTC").target)
        XCTAssertEqual(try body(GoalPatch(status: .archived)), #"{"status":"archived"}"#)
    }

    // MARK: heartbeat

    func testHeartbeatDecodesOffAndOn() throws {
        let off = try decode(Heartbeat.self, ##"{"every":"off","upcoming":[],"file":"/workspace/HEARTBEAT.md","template":"# Heartbeat checklist\n"}"##)
        XCTAssertEqual(off.every, .off)
        XCTAssertFalse(off.daytimeOnly)
        XCTAssertNil(off.lastRun)
        XCTAssertEqual(off.statusLine(now: now), "")
        XCTAssertEqual(off.file, "/workspace/HEARTBEAT.md")

        let on = try decode(Heartbeat.self, ##"{"every":"30m","activeStart":8,"activeEnd":22,"timezone":"Europe/Berlin","budgetUsd":0.5,"botId":null,"routineId":"rtn_hb","upcoming":["2026-12-10T12:25:00.000Z","2026-12-10T12:55:00.000Z"],"lastRun":{"id":"run_7","status":"done","at":"2026-12-10T09:00:00.000Z","quiet":true},"file":"/workspace/HEARTBEAT.md","template":"# Heartbeat checklist\n"}"##)
        XCTAssertEqual(on.every, .halfHour)
        XCTAssertTrue(on.daytimeOnly)
        XCTAssertEqual(on.routineId, "rtn_hb")
        XCTAssertEqual(on.lastRun?.quiet, true)
        XCTAssertEqual(on.statusLine(now: now), "Next in 25m. Last: nothing needed 3h.")

        let busy = try decode(Heartbeat.self, #"{"every":"4h","activeStart":null,"activeEnd":null,"upcoming":[],"lastRun":{"id":"run_8","status":"running","at":"2026-12-10T11:30:00.000Z","quiet":false}}"#)
        XCTAssertEqual(busy.every, .fourHours)
        XCTAssertFalse(busy.daytimeOnly)
        XCTAssertEqual(busy.statusLine(now: now), "Last: running 30m.")

        XCTAssertEqual(try decode(Heartbeat.self, #"{"every":"2h"}"#).every, .off, "an unknown interval reads as off")
        XCTAssertEqual(HeartbeatEvery.allCases.map(\.short), ["Off", "30m", "1h", "4h"])
    }

    /// The web app: PUT {every, activeStart, activeEnd, timezone, ...change}, the hours null for around the clock.
    func testHeartbeatChangeBodyLikeTheWeb() throws {
        let on = try decode(Heartbeat.self, #"{"every":"1h","activeStart":8,"activeEnd":22,"timezone":"UTC","budgetUsd":0.5,"botId":null,"upcoming":["x"]}"#)
        XCTAssertEqual(try body(on.change(every: .fourHours, timezone: "Europe/Berlin")), #"{"activeEnd":22,"activeStart":8,"every":"4h","timezone":"Europe/Berlin"}"#)
        XCTAssertEqual(try body(on.change(daytimeOnly: false, timezone: "UTC")), #"{"activeEnd":null,"activeStart":null,"every":"1h","timezone":"UTC"}"#)
        let off = try decode(Heartbeat.self, #"{"every":"off","upcoming":[]}"#)
        XCTAssertEqual(try body(off.change(every: .halfHour, timezone: "UTC")), #"{"activeEnd":null,"activeStart":null,"every":"30m","timezone":"UTC"}"#)
        XCTAssertEqual(try body(off.change(daytimeOnly: true, timezone: "UTC")), #"{"activeEnd":22,"activeStart":8,"every":"off","timezone":"UTC"}"#)
    }

    // MARK: schedules

    /// GET /routines?chatId= : routine rows plus `upcoming` (empty while paused; [run_at] for a one-off).
    func testSchedulesDecodeAsTheServerSendsThem() throws {
        let json = #"""
        [{"id":"rtn_a","chat_id":"chat_1","bot_id":"bot_1","solo_bot_id":null,"name":"Heartbeat","cron":"7,37 8-21 * * *","timezone":"UTC","prompt":"Heartbeat check-in.","budget_usd":0.5,"paused":0,"last_fired":null,"created_at":"2026-12-10T08:00:00.000Z","run_at":null,"created_by":"heartbeat","continue_thread":1,"last_run_id":null,"source_run_id":null,"upcoming":["2026-12-10T12:07:00.000Z"]},
         {"id":"rtn_b","chat_id":"chat_1","bot_id":"bot_1","solo_bot_id":"bot_1","name":"Check the deploy","cron":"","timezone":"UTC","prompt":"Look at the deploy","budget_usd":null,"paused":0,"last_fired":null,"created_at":"2026-12-10T07:00:00.000Z","run_at":"2026-12-10T14:00:00.000Z","created_by":"agent","continue_thread":1,"last_run_id":null,"source_run_id":"run_1","upcoming":["2026-12-10T14:00:00.000Z"]},
         {"id":"rtn_c","chat_id":"chat_1","bot_id":"bot_1","solo_bot_id":null,"name":"Morning check","cron":"0 9 * * *","timezone":"Europe/Berlin","prompt":"Check the inbox","budget_usd":null,"paused":1,"last_fired":"2026-12-10 09:00","created_at":"2026-12-01T07:00:00.000Z","run_at":null,"created_by":"user","continue_thread":0,"last_run_id":"run_5","source_run_id":null,"upcoming":[]},
         {"id":"rtn_d","chat_id":"chat_1","bot_id":"bot_1","solo_bot_id":null,"name":"Goal: Grow signups","cron":"0 9 * * 1","timezone":"UTC","prompt":"Goal review","budget_usd":null,"paused":false,"created_by":"goal","continue_thread":true,"upcoming":["2026-12-14T09:00:00.000Z"]}]
        """#
        let rows = try decode([ScheduleRow].self, json)
        XCTAssertEqual(rows.map(\.id), ["rtn_a", "rtn_b", "rtn_c", "rtn_d"])
        XCTAssertEqual(rows.filter { !$0.isHeartbeat }.map(\.id), ["rtn_b", "rtn_c", "rtn_d"], "the web app hides the heartbeat's own schedule")

        let once = rows[1]
        XCTAssertEqual(once.runAt, "2026-12-10T14:00:00.000Z")
        XCTAssertEqual(once.cron, "")
        XCTAssertEqual(once.byText, "a bot")
        XCTAssertTrue(once.madeByBot)
        XCTAssertEqual(once.nextText(now: now), "next in 2h")

        let paused = rows[2]
        XCTAssertTrue(paused.isPaused)
        XCTAssertFalse(paused.continueThread)
        XCTAssertEqual(paused.byText, "you")
        XCTAssertNil(paused.nextText(now: now), "no next time while paused")

        XCTAssertFalse(rows[3].isPaused)
        XCTAssertTrue(rows[3].continueThread)
        XCTAssertEqual(rows[3].byText, "goal")

        let created = try decode(ScheduleCreated.self, #"{"id":"rtn_e","upcoming":["2026-12-11T08:00:00.000Z"]}"#)
        XCTAssertEqual(created.id, "rtn_e")
    }

    /// The web app: POST /routines {chatId, name, prompt, cron, timezone, continueThread}.
    func testNewScheduleBodyLikeTheWeb() throws {
        let s = NewSchedule(chatId: "chat_1", name: "Morning check", prompt: "Check the inbox", cron: "0 9 * * 1-5", timezone: "Europe/Berlin", continueThread: false)
        XCTAssertEqual(try body(s), #"{"chatId":"chat_1","continueThread":false,"cron":"0 9 * * 1-5","name":"Morning check","prompt":"Check the inbox","timezone":"Europe/Berlin"}"#)
        XCTAssertEqual(SchedulePreset.all.map(\.cron), ["0 9 * * *", "0 9 * * 1-5", "0 * * * *", "0 9 * * 1"])
        XCTAssertEqual(SchedulePreset.all.map(\.label), ["Every morning (9:00)", "Weekdays 9:00", "Every hour", "Mondays 9:00"])
    }

    // MARK: triggers

    /// GET /triggers: every chat's, without the secret, events parsed, the hook URL and the last day's count.
    func testTriggersDecodeAsTheServerSendsThem() throws {
        let json = #"""
        [{"id":"hook_1","chat_id":"chat_1","solo_bot_id":null,"name":"PR reviews","kind":"github","prompt":"Review the new pull request and comment on risks.","events":["pull_request","issues"],"enabled":1,"budget_usd":null,"rate_per_hour":30,"fired":4,"last_fired":"2026-12-10T10:00:00.000Z","created_at":"2026-12-01T00:00:00.000Z","url":"https://forge.example.com/hooks/hook_1","recent":3},
         {"id":"hook_2","chat_id":"chat_2","solo_bot_id":"bot_2","name":"Form","kind":"generic","prompt":"Answer the form","events":null,"enabled":0,"budget_usd":1.5,"rate_per_hour":10,"fired":0,"last_fired":null,"created_at":"2026-12-02T00:00:00.000Z","url":"https://forge.example.com/hooks/hook_2","recent":0}]
        """#
        let list = try decode([TriggerRow].self, json)
        let gh = list[0]
        XCTAssertTrue(gh.isEnabled)
        XCTAssertTrue(gh.isGitHub)
        XCTAssertEqual(gh.events, ["pull_request", "issues"])
        XCTAssertEqual(gh.activityLine, "GitHub · 3 in the last day")
        let form = list[1]
        XCTAssertFalse(form.isEnabled)
        XCTAssertNil(form.events)
        XCTAssertEqual(form.ratePerHour, 10)
        XCTAssertEqual(form.activityLine, "Any service · 0 in the last day")
        XCTAssertEqual(list.filter { $0.chatId == "chat_1" }.map(\.id), ["hook_1"])

        let lenient = try decode(TriggerRow.self, #"{"id":"hook_3","chat_id":"c","name":"N","enabled":true,"url":"u"}"#)
        XCTAssertTrue(lenient.isEnabled)
        XCTAssertEqual(lenient.recent, 0)
        XCTAssertEqual(lenient.kindLabel, "Any service")

        let created = try decode(TriggerCreated.self, #"{"trigger":{"id":"hook_4","chat_id":"chat_1","solo_bot_id":null,"name":"Alerts","kind":"generic","prompt":"Look into it","events":null,"enabled":1,"budget_usd":null,"rate_per_hour":30,"fired":0,"last_fired":null,"created_at":"x","url":"https://forge.example.com/hooks/hook_4","recent":0},"secret":"pX1_Yz-abcdefghijklmnopqrstuvwx"}"#)
        let shown = TriggerSecret(url: created.trigger.url, secret: created.secret)
        XCTAssertEqual(shown.url, "https://forge.example.com/hooks/hook_4")
        XCTAssertEqual(shown.secret, "pX1_Yz-abcdefghijklmnopqrstuvwx")
    }

    /// The web app: POST /triggers {chatId, name, kind, prompt, events?}, events split on commas.
    func testNewTriggerBodyLikeTheWeb() throws {
        let gh = NewTrigger(chatId: "chat_1", name: "PRs", kind: "github", prompt: "Review it", events: NewTrigger.parseEvents(" pull_request, issues ,"))
        XCTAssertEqual(try body(gh), #"{"chatId":"chat_1","events":["pull_request","issues"],"kind":"github","name":"PRs","prompt":"Review it"}"#)
        let any = NewTrigger(chatId: "chat_1", name: "Form", kind: "generic", prompt: "Answer", events: NewTrigger.parseEvents("  "))
        XCTAssertEqual(try body(any), #"{"chatId":"chat_1","kind":"generic","name":"Form","prompt":"Answer"}"#)
    }

    // MARK: requests

    /// Every request the two screens make: method, path, query and body, as the web app sends them.
    func testRequestsMatchTheWebApp() async throws {
        let cfg = URLSessionConfiguration.ephemeral
        cfg.protocolClasses = [AutomationsMockProtocol.self]
        let client = BackendClient(config: BackendConfig(baseURL: URL(string: "https://forge.test")!, token: "t"), session: URLSession(configuration: cfg))
        let goal = #"{"id":"goal_1","chat_id":"chat_1","title":"T","metric":"m","direction":"up","status":"active","history":[]}"#
        let trigger = #"{"id":"hook_1","chat_id":"chat_1","name":"N","kind":"generic","prompt":"p","events":null,"enabled":0,"url":"https://forge.test/hooks/hook_1","recent":0}"#
        AutomationsMockProtocol.reply = { req in
            switch (req.httpMethod ?? "", req.url?.path ?? "") {
            case ("GET", "/goals"): return "[\(goal)]"
            case ("POST", "/goals"), ("PATCH", "/goals/goal_1"): return goal
            case ("POST", "/goals/goal_1/review"), ("POST", "/routines/rtn_1/run"): return #"{"runId":"run_1"}"#
            case (_, "/chats/chat_1/heartbeat"): return #"{"every":"1h","activeStart":null,"activeEnd":null,"upcoming":[]}"#
            case ("GET", "/chats/chat_1/heartbeat/checklist"): return ##"{"content":"# Heartbeat checklist\n","exists":false}"##
            case ("GET", "/routines"): return "[]"
            case ("POST", "/routines"): return #"{"id":"rtn_1","upcoming":[]}"#
            case ("GET", "/triggers"): return "[\(trigger)]"
            case ("POST", "/triggers"): return #"{"trigger":\#(trigger),"secret":"s3cret"}"#
            case ("PATCH", "/triggers/hook_1"): return trigger
            case ("POST", "/triggers/hook_1/rotate"): return #"{"secret":"n3w"}"#
            case ("POST", "/triggers/hook_1/test"): return #"{"ok":true,"runId":"run_2","eventId":"evt_1"}"#
            default: return #"{"ok":true}"#
            }
        }
        defer { AutomationsMockProtocol.reply = nil }

        func last() -> AutomationsMockProtocol.Seen { AutomationsMockProtocol.seen.last! }

        _ = try await client.goals(chatId: "chat_1")
        XCTAssertEqual(last().line, "GET /goals?chatId=chat_1")
        _ = try await client.createGoal(NewGoal.fromForm(chatId: "chat_1", title: "T", outcome: "", metric: "m", unit: "", target: "10", direction: .up, cadence: "0 9 * * 1", timezone: "UTC"))
        XCTAssertEqual(last().line, "POST /goals")
        XCTAssertEqual(last().body, #"{"cadence":"0 9 * * 1","chatId":"chat_1","direction":"up","metric":"m","target":10,"timezone":"UTC","title":"T"}"#)
        try await client.updateGoal(id: "goal_1", GoalPatch(status: .paused))
        XCTAssertEqual(last().line, "PATCH /goals/goal_1")
        XCTAssertEqual(last().body, #"{"status":"paused"}"#)
        let review = try await client.reviewGoal(id: "goal_1")
        XCTAssertEqual(review, "run_1")
        XCTAssertEqual(last().line, "POST /goals/goal_1/review")

        let hb = try await client.heartbeat(chatId: "chat_1")
        XCTAssertEqual(last().line, "GET /chats/chat_1/heartbeat")
        try await client.setHeartbeat(chatId: "chat_1", hb.change(daytimeOnly: true, timezone: "Europe/Berlin"))
        XCTAssertEqual(last().line, "PUT /chats/chat_1/heartbeat")
        XCTAssertEqual(last().body, #"{"activeEnd":22,"activeStart":8,"every":"1h","timezone":"Europe/Berlin"}"#)
        let checklist = try await client.heartbeatChecklist(chatId: "chat_1")
        XCTAssertEqual(checklist, "# Heartbeat checklist\n")
        try await client.setHeartbeatChecklist(chatId: "chat_1", content: "- check backups")
        XCTAssertEqual(last().line, "PUT /chats/chat_1/heartbeat/checklist")
        XCTAssertEqual(last().body, #"{"content":"- check backups"}"#)

        _ = try await client.schedules(chatId: "chat_1")
        XCTAssertEqual(last().line, "GET /routines?chatId=chat_1")
        try await client.createSchedule(NewSchedule(chatId: "chat_1", name: "N", prompt: "P", cron: "0 9 * * *", timezone: "UTC", continueThread: true))
        XCTAssertEqual(last().line, "POST /routines")
        XCTAssertEqual(last().body, #"{"chatId":"chat_1","continueThread":true,"cron":"0 9 * * *","name":"N","prompt":"P","timezone":"UTC"}"#)
        try await client.setRoutine(id: "rtn_1", paused: true)
        XCTAssertEqual(last().line, "PATCH /routines/rtn_1")
        XCTAssertEqual(last().body, #"{"paused":true}"#)
        try await client.runRoutine(id: "rtn_1")
        XCTAssertEqual(last().line, "POST /routines/rtn_1/run")
        try await client.deleteRoutine(id: "rtn_1")
        XCTAssertEqual(last().line, "DELETE /routines/rtn_1")

        let triggers = try await client.triggers()
        XCTAssertEqual(triggers.map(\.id), ["hook_1"])
        XCTAssertEqual(last().line, "GET /triggers")
        let created = try await client.createTrigger(NewTrigger(chatId: "chat_1", name: "N", kind: "github", prompt: "p", events: NewTrigger.parseEvents("push")))
        XCTAssertEqual(created.secret, "s3cret")
        XCTAssertEqual(last().body, #"{"chatId":"chat_1","events":["push"],"kind":"github","name":"N","prompt":"p"}"#)
        let paused = try await client.setTrigger(id: "hook_1", enabled: false)
        XCTAssertFalse(paused.isEnabled)
        XCTAssertEqual(last().line, "PATCH /triggers/hook_1")
        XCTAssertEqual(last().body, #"{"enabled":false}"#)
        let secret = try await client.rotateTrigger(id: "hook_1")
        XCTAssertEqual(secret, "n3w")
        XCTAssertEqual(last().line, "POST /triggers/hook_1/rotate")
        let run = try await client.testTrigger(id: "hook_1")
        XCTAssertEqual(run, "run_2")
        XCTAssertEqual(last().line, "POST /triggers/hook_1/test")
        XCTAssertEqual(last().body, "{}", "the test event is the web app's empty body")
        try await client.deleteTrigger(id: "hook_1")
        XCTAssertEqual(last().line, "DELETE /triggers/hook_1")
        XCTAssertTrue(AutomationsMockProtocol.seen.allSatisfy { $0.auth == "Bearer t" })
    }

    func testServerErrorsAreToldVerbatim() async throws {
        let cfg = URLSessionConfiguration.ephemeral
        cfg.protocolClasses = [AutomationsMockProtocol.self]
        let client = BackendClient(config: BackendConfig(baseURL: URL(string: "https://forge.test")!, token: "t"), session: URLSession(configuration: cfg))
        AutomationsMockProtocol.status = 409
        AutomationsMockProtocol.reply = { _ in #"{"error":"this trigger is paused"}"# }
        defer { AutomationsMockProtocol.reply = nil; AutomationsMockProtocol.status = 200 }
        do {
            try await client.testTrigger(id: "hook_1")
            XCTFail("expected an error")
        } catch let e as BackendError {
            XCTAssertEqual(e.status, 409)
            XCTAssertEqual(e.errorDescription, "this trigger is paused")
        }
    }
}

/// Answers the client's requests in-process and records what was sent.
final class AutomationsMockProtocol: URLProtocol {
    struct Seen {
        var line: String
        var body: String
        var auth: String
    }
    private static let lock = NSLock()
    nonisolated(unsafe) private static var _seen: [Seen] = []
    nonisolated(unsafe) private static var _reply: ((URLRequest) -> String)?
    nonisolated(unsafe) private static var _status = 200

    static var seen: [Seen] { lock.withLock { _seen } }
    static var reply: ((URLRequest) -> String)? {
        get { lock.withLock { _reply } }
        set { lock.withLock { _reply = newValue; _seen = [] } }
    }
    static var status: Int {
        get { lock.withLock { _status } }
        set { lock.withLock { _status = newValue } }
    }

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

    override func startLoading() {
        var data = request.httpBody ?? Data()
        if data.isEmpty, let stream = request.httpBodyStream {
            stream.open()
            var buf = [UInt8](repeating: 0, count: 4096)
            while stream.hasBytesAvailable {
                let n = stream.read(&buf, maxLength: buf.count)
                if n <= 0 { break }
                data.append(buf, count: n)
            }
            stream.close()
        }
        let url = request.url!
        let line = "\(request.httpMethod ?? "GET") \(url.path)" + (url.query.map { "?\($0)" } ?? "")
        let seen = Seen(line: line, body: String(decoding: data, as: UTF8.self), auth: request.value(forHTTPHeaderField: "Authorization") ?? "")
        let reply = Self.reply
        let status = Self.status
        Self.lock.withLock { Self._seen.append(seen) }
        let json = reply?(request) ?? #"{"ok":true}"#
        let resp = HTTPURLResponse(url: url, statusCode: status, httpVersion: "HTTP/1.1", headerFields: ["Content-Type": "application/json"])!
        client?.urlProtocol(self, didReceive: resp, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: Data(json.utf8))
        client?.urlProtocolDidFinishLoading(self)
    }

    override func stopLoading() {}
}
