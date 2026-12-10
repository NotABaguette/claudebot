import XCTest
@testable import ForgeCore
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

/// The More area's records as the server sends them: Learning (learning.ts listLearning), Skills (skillsView),
/// packs (packs.ts), problems and the improve settings (improve.ts), "Practice now" (outcomes.ts practice).
final class SkillsAPITests: XCTestCase {
    private func decode<T: Decodable>(_ type: T.Type, _ json: String) throws -> T {
        try BackendClient.decoder.decode(T.self, from: Data(json.utf8))
    }

    private let now = Format.date("2026-12-10T12:00:00Z")!

    // MARK: learning

    func testLearningPendingSkillWithFolder() throws {
        // a pending skill change: the server keeps files_json while it waits, and adds the other files' names
        let json = #"""
        [{"id":"lrn_1","bot_id":"eng","chat_id":"c1","source":"practice","kind":"skill","action":"upsert","store":"skills",
          "path":"/deploy/SKILL.md","content":"# Deploy\nSteps","prev_content":null,"memory_id":null,"version_id":null,
          "reason":"Deploys failed twice the same way","status":"pending","created_at":"2026-12-10T11:00:00.000Z",
          "files_json":"{\"SKILL.md\":\"# Deploy\\nSteps\",\"scripts/run.sh\":\"#!/bin/sh\\necho hi\",\"CHANGELOG.md\":\"- v1\",\"server.mjs\":\"export {}\"}",
          "prev_version_id":null,"meta_json":"{\"tools\":[{\"name\":\"deploy_now\",\"description\":\"d\"},{\"name\":\"rollback\"}],\"check\":{\"ok\":true}}",
          "files":["scripts/run.sh","server.mjs"]},
         {"id":"lrn_2","bot_id":null,"chat_id":null,"source":"edit","kind":"memory","action":"delete","store":"you",
          "path":"/notes.md","content":null,"prev_content":"old","memory_id":"m1","version_id":"v1","reason":null,
          "status":"applied","created_at":"2026-12-10 11:58:00","files_json":null,"meta_json":null}]
        """#
        let rows = try decode([LearningEntry].self, json)
        XCTAssertEqual(rows.count, 2)

        let s = rows[0]
        XCTAssertEqual(s.botId, "eng")
        XCTAssertTrue(s.isSkill)
        XCTAssertTrue(s.isPending)
        XCTAssertEqual(s.kindLabel, "Skill")
        XCTAssertEqual(s.sourceLabel, "from a practice session")
        XCTAssertEqual(s.files, ["scripts/run.sh", "server.mjs"])
        XCTAssertEqual(s.tools, ["deploy_now", "rollback"])
        XCTAssertEqual(s.toolsNote, " · adds the tools deploy_now, rollback")
        XCTAssertTrue(s.hasContent)
        // SKILL.md and CHANGELOG.md are left out; the rest in the server's order
        XCTAssertEqual(s.folder.map(\.name), ["scripts/run.sh", "server.mjs"])
        XCTAssertEqual(s.folder.first?.text, "#!/bin/sh\necho hi")
        XCTAssertEqual(s.byline(botName: "Engineer", now: now), "Engineer · from a practice session · 1h")
        XCTAssertEqual(s.byline(botName: nil, now: now), "A bot · from a practice session · 1h")

        let m = rows[1]
        XCTAssertNil(m.botId)
        XCTAssertFalse(m.isSkill)
        XCTAssertTrue(m.isApplied)
        XCTAssertEqual(m.kindLabel, "Memory")
        XCTAssertFalse(m.hasContent)
        XCTAssertEqual(m.files, [])
        XCTAssertEqual(m.folder, [])
        XCTAssertEqual(m.tools, [])
        XCTAssertEqual(m.toolsNote, "")
        XCTAssertEqual(m.prevContent, "old")
        // a SQLite time, no bot, and a change that takes something away
        XCTAssertEqual(m.byline(botName: nil, now: now), "from your edit · 2m · removes this")
    }

    func testLearningOneToolAndSources() throws {
        let one = LearningEntry(id: "x", kind: "skill", metaJson: #"{"tools":[{"name":"lint"}]}"#)
        XCTAssertEqual(one.toolsNote, " · adds the tool lint")
        XCTAssertEqual(LearningEntry(id: "y", metaJson: "not json").tools, [])
        XCTAssertEqual(LearningEntry.sourceLabel("coach"), "from a conversation")
        XCTAssertEqual(LearningEntry.sourceLabel("outcome"), "from a run's result")
        XCTAssertEqual(LearningEntry.sourceLabel("dream"), "overnight review")
        XCTAssertEqual(LearningEntry.sourceLabel("cloud"), "written during a run")
        XCTAssertEqual(LearningEntry.sourceLabel("rollback"), "put back: the newer version did worse")
        XCTAssertEqual(LearningEntry.sourceLabel("feedback"), "from your rating")
        XCTAssertEqual(LearningEntry.sourceLabel("bot"), "the bot proposed it")
        XCTAssertEqual(LearningEntry.sourceLabel("something_new"), "something_new")
    }

    func testLearningLenientAndActionAnswer() throws {
        // a newer server's fields, and missing ones, don't break the list
        let rows = try decode([LearningEntry].self, #"[{"id":"l9","status":"rejected","extra":{"a":1}}]"#)
        XCTAssertEqual(rows[0].id, "l9")
        XCTAssertEqual(rows[0].kind, "memory")
        XCTAssertEqual(rows[0].status, "rejected")
        // POST /learning/:id/forget answers with the row, content redacted
        let forgot = try decode(LearningEntry.self, #"{"id":"l1","bot_id":"eng","chat_id":null,"source":"coach","kind":"skill","action":"upsert","store":"skills","path":"/a/SKILL.md","content":null,"prev_content":null,"files_json":null,"reason":"r","status":"forgotten","created_at":"2026-12-01T00:00:00Z"}"#)
        XCTAssertEqual(forgot.status, "forgotten")
        XCTAssertNil(forgot.content)
    }

    func testLearningRequests() {
        let client = BackendClient(config: BackendConfig(baseURL: URL(string: "https://w.dev")!, token: "t"))
        XCTAssertEqual(client.request("GET", "learning", query: ["status": "pending"]).url?.absoluteString, "https://w.dev/learning?status=pending")
        XCTAssertEqual(client.request("GET", "learning", query: ["status": nil]).url?.absoluteString, "https://w.dev/learning")
        XCTAssertEqual(LearningDecision.allCases.map(\.rawValue), ["approve", "reject", "undo", "forget"])
    }

    // MARK: skills

    func testSkillsLibrary() throws {
        let json = #"""
        [{"name":"deploy","description":"Ship the app","whenToUse":"When asked to deploy","origin":"learned","files":["scripts/run.sh"],
          "hasScripts":true,"hasServer":true,"builtIn":false,"versions":3,"uses":5,"ups":2,"downs":1},
         {"name":"research","description":"Look things up","whenToUse":"","origin":"learned","files":[],"hasScripts":false,
          "hasServer":false,"builtIn":true,"versions":1,"uses":1,"ups":0,"downs":0},
         {"name":"pdf","description":"Read PDFs","whenToUse":"","origin":"pack","packId":"pack_0123456789abcdef","files":[],
          "hasScripts":false,"hasServer":false,"builtIn":false,"versions":0,"uses":0,"ups":0,"downs":0}]
        """#
        let skills = try decode([SkillSummary].self, json)
        XCTAssertEqual(skills.map(\.originLabel), ["Learned", "Built in", "Installed"])
        XCTAssertTrue(skills[0].hasScripts)
        XCTAssertTrue(skills[0].hasServer)
        XCTAssertTrue(skills[0].isLearned)
        XCTAssertEqual(skills[0].fileTabs, ["SKILL.md", "scripts/run.sh"])
        XCTAssertEqual(skills[0].statsLine(packName: nil), "Used 5 times · 2 👍 1 👎 · 3 versions")
        XCTAssertEqual(skills[1].statsLine(packName: nil), "Used 1 time")
        XCTAssertEqual(skills[2].statsLine(packName: "skills"), "Not used yet · from skills")
        XCTAssertEqual(skills[2].packId, "pack_0123456789abcdef")
        XCTAssertTrue(skills[2].isFromPack)
        XCTAssertEqual(skills[0].removeQuestion, "Remove deploy? Its versions and its tools go with it.")
        XCTAssertEqual(skills[1].removeQuestion, "Remove research? Its versions go with it.")

        // counts that come back null (a SUM over nothing) or as strings
        let odd = try decode(SkillSummary.self, #"{"name":"x","uses":null,"ups":"2","downs":1.0}"#)
        XCTAssertEqual(odd.uses, 0)
        XCTAssertEqual(odd.ups, 2)
        XCTAssertEqual(odd.downs, 1)
        XCTAssertEqual(odd.origin, "learned")
    }

    func testSkillDocument() throws {
        let doc = try decode(SkillDocument.self, ##"{"name":"deploy","content":"#!/bin/sh","versionId":"9f2c","files":["scripts/run.sh"],"origin":"learned"}"##)
        XCTAssertEqual(doc.content, "#!/bin/sh")
        XCTAssertEqual(doc.versionId, "9f2c")
        let client = BackendClient(config: BackendConfig(baseURL: URL(string: "https://w.dev")!, token: "t"))
        XCTAssertEqual(client.request("GET", "skills/deploy", query: ["file": "scripts/run.sh"]).url?.absoluteString,
                       "https://w.dev/skills/deploy?file=scripts/run.sh")
    }

    // MARK: packs

    func testPacks() throws {
        let json = #"""
        [{"id":"pack_0123456789abcdef","name":"anthropics/skills","url":"https://github.com/anthropics/skills","commit":"a1b2c3d4e5f6",
          "skills":[{"name":"pdf","description":"Read PDFs","path":"document-skills/pdf","files":4},{"name":"xlsx","description":"Sheets","path":"xlsx","files":2}],
          "servers":[{"name":"github","kind":"remote","url":"https://api.githubcopilot.com/mcp/"},
                     {"name":"local_tool","kind":"stdio","command":"node ${CLAUDE_PLUGIN_ROOT}/server.js","note":"It runs files from the plugin itself, which isn't supported yet."}],
          "replaced":["xlsx"],"createdAt":"2026-12-01T00:00:00.000Z","updatedAt":"2026-12-08T12:00:00.000Z"},
         {"id":"pack_1","name":"me/one","url":"https://github.com/me/one/tree/main/a","skills":[{"name":"a","description":"","path":".","files":1}],
          "servers":[],"replaced":[],"createdAt":"2026-12-10T11:00:00.000Z","updatedAt":"2026-12-10T11:00:00.000Z"}]
        """#
        let packs = try decode([SkillPack].self, json)
        XCTAssertEqual(packs[0].summary(now: now), "2 skills: pdf, xlsx · updated 2d · a1b2c3d")
        XCTAssertEqual(packs[0].replacedNote, "Replaced by your team's own version: xlsx")
        XCTAssertEqual(packs[0].servers[0].target, "https://api.githubcopilot.com/mcp/")
        XCTAssertEqual(packs[0].servers[1].target, "node ${CLAUDE_PLUGIN_ROOT}/server.js")
        XCTAssertNotNil(packs[0].servers[1].note)
        XCTAssertEqual(packs[0].removeQuestion, "Remove anthropics/skills and its skills?")
        XCTAssertEqual(packs[1].summary(now: now), "1 skill: a · updated 1h")
        XCTAssertNil(packs[1].replacedNote)
        XCTAssertNil(packs[1].commit)
    }

    func testPackPreviewAndInstall() throws {
        let preview = try decode(SkillPackPreview.self, #"""
        {"name":"anthropics/skills","url":"https://github.com/anthropics/skills","commit":"abc","skills":[
          {"name":"pdf","description":"Read PDFs","path":"pdf","files":3},{"name":"xlsx","description":"Sheets","path":"xlsx","files":1}],"servers":[]}
        """#)
        XCTAssertEqual(preview.summary, "anthropics/skills: 2 skills. Your bots will read what you install, so pick what you trust and need.")
        XCTAssertEqual(preview.initiallyPicked, ["pdf", "xlsx"])
        let many = SkillPackPreview(name: "big", url: "u", skills: (1...13).map { SkillPackSkill(name: "s\($0)") })
        XCTAssertEqual(many.initiallyPicked, [])
        XCTAssertEqual(SkillPackPreview(name: "one", url: "u", skills: [SkillPackSkill(name: "a")]).summary,
                       "one: 1 skill. Your bots will read what you install, so pick what you trust and need.")

        let installed = try decode(SkillPackInstall.self, #"""
        {"pack":{"id":"pack_2","name":"anthropics/skills","url":"https://github.com/anthropics/skills","commit":"abc",
          "skills":[{"name":"pdf","description":"Read PDFs","path":"pdf","files":3}],"servers":[],"replaced":[],
          "createdAt":"2026-12-10T11:00:00.000Z","updatedAt":"2026-12-10T11:00:00.000Z"},"skipped":["xlsx","docx"]}
        """#)
        XCTAssertEqual(installed.toast, "Installed 1 skill (xlsx, docx already installed)")
        let clean = try decode(SkillPackInstall.self, #"{"pack":{"id":"p","name":"n","url":"u","skills":[{"name":"a"},{"name":"b"}],"servers":[],"replaced":[],"createdAt":"","updatedAt":""},"skipped":[]}"#)
        XCTAssertEqual(clean.toast, "Installed 2 skills")
    }

    // MARK: problems, improve, practice

    func testProblems() throws {
        let json = #"""
        [{"id":"prob_1","chat_id":"c1","run_id":"run_1","bot":"Engineer","what":"npm install fails behind the proxy",
          "details":"ERR! 407","status":"open","created_at":"2026-12-10T09:00:00.000Z"},
         {"id":"prob_2","chat_id":null,"run_id":null,"bot":null,"what":"No key","details":null,"status":"open","created_at":"2026-12-10T11:59:50.000Z"}]
        """#
        let problems = try decode([SkillProblem].self, json)
        XCTAssertEqual(problems[0].runId, "run_1")
        XCTAssertEqual(problems[0].details, "ERR! 407")
        XCTAssertEqual(problems[0].byline(chatTitle: "Shop", now: now), "Engineer in Shop · 3h")
        XCTAssertEqual(problems[0].byline(chatTitle: nil, now: now), "Engineer in a chat · 3h")
        XCTAssertEqual(problems[1].byline(chatTitle: nil, now: now), "A bot · now")
        XCTAssertNil(problems[1].details)
    }

    func testImproveSettings() throws {
        let s = try decode(SkillImproveSettings.self, #"{"mode":"coach","budgetUsd":2.5,"autoSkills":true,"autoTools":false}"#)
        XCTAssertEqual(s.mode, .coach)
        XCTAssertEqual(s.budgetUsd, 2.5)
        XCTAssertTrue(s.autoSkills)
        XCTAssertFalse(s.autoTools)
        XCTAssertEqual(s.budgetText, "2.5")
        XCTAssertEqual(SkillImproveSettings.budgetText(1), "1")
        XCTAssertEqual(SkillImproveSettings.budgetText(0.1), "0.1")
        XCTAssertEqual(SkillImproveSettings.budgetText(20), "20")
        XCTAssertEqual(SkillImproveSettings.parseBudget("0,5"), 0.5)
        XCTAssertEqual(SkillImproveSettings.parseBudget(" 3 "), 3)
        XCTAssertNil(SkillImproveSettings.parseBudget("0"))
        XCTAssertNil(SkillImproveSettings.parseBudget("abc"))
        // the server's default, and an unknown mode
        let d = try decode(SkillImproveSettings.self, #"{"mode":"later"}"#)
        XCTAssertEqual(d.mode, .practice)
        XCTAssertEqual(d.budgetUsd, 1)
        XCTAssertEqual(SkillImproveMode.allCases.map(\.label), ["Practice session", "Quick review", "Off"])

        // only the fields changed are sent
        let body = try JSONValue.parse(BackendClient.encoder.encode(SkillImprovePatch(mode: .off)))
        XCTAssertEqual(body, ["mode": "off"])
        let budget = try JSONValue.parse(BackendClient.encoder.encode(SkillImprovePatch(budgetUsd: 0.5)))
        XCTAssertEqual(budget, ["budgetUsd": 0.5])
        let tools = try JSONValue.parse(BackendClient.encoder.encode(SkillImprovePatch(autoTools: true)))
        XCTAssertEqual(tools, ["autoTools": true])
    }

    func testPracticeResult() throws {
        // the server also sends what it gathered (evidence); only runId and skipped matter here
        let started = try decode(SkillPracticeResult.self, #"{"runId":"run_9","evidence":{"runs":2,"replies":5,"signals":1,"problems":0}}"#)
        XCTAssertEqual(started.toast, "Practice session started. Its report will show up in the chat.")
        let skipped = try decode(SkillPracticeResult.self, #"{"skipped":"nothing happened since the last session","evidence":{"runs":0}}"#)
        XCTAssertEqual(skipped.toast, "Not started: nothing happened since the last session")
    }
}
