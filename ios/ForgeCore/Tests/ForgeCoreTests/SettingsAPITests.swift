import XCTest
@testable import ForgeCore
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

/// Settings as the server sends it (server/src/index.ts, meter.ts, plan.ts, websearch.ts, reviewer.ts, rules.ts,
/// telegram.ts, websession.ts, mcphub.ts), and the requests the Settings screen makes.
final class SettingsAPITests: XCTestCase {
    private func decode<T: Decodable>(_ type: T.Type, _ json: String) throws -> T {
        try BackendClient.decoder.decode(T.self, from: Data(json.utf8))
    }

    // MARK: spending and safety

    func testHealthSpendAndHalt() throws {
        let json = #"""
        {"ok":true,"apiKey":true,"provider":{"kind":"anthropic","host":"api.anthropic.com","models":{"fast":"claude-haiku-4-5","build":"claude-sonnet-4-5","deep":"claude-opus-4-1"}},
         "subscription":true,"halted":false,
         "spend":{"hourUsd":0.0123,"dayUsd":15,"subscriptionDayUsd":2.25,"limits":{"dailyUsd":20,"hourlyUsd":0,"maxConcurrentRuns":3},"blocked":null},
         "push":true,"selfHosted":true,"machine":{"runtime":"docker","ok":true,"teams":2,"running":1}}
        """#
        let h = try decode(Health.self, json)
        XCTAssertEqual(h.halted, false)
        XCTAssertTrue(h.push)
        let s = try XCTUnwrap(h.spend)
        XCTAssertEqual(s.dayUsd, 15)
        XCTAssertEqual(s.subscriptionDayUsd, 2.25)
        XCTAssertEqual(s.limits, SpendLimits(dailyUsd: 20, hourlyUsd: 0, maxConcurrentRuns: 3))
        XCTAssertNil(s.blocked)
        XCTAssertEqual(s.dayFraction, 0.75, accuracy: 0.0001)
        XCTAssertEqual(s.hourFraction, 0, "no hourly cap: an empty meter")
        XCTAssertEqual(SpendStatus.fraction(30, of: 20), 1)
        XCTAssertEqual(h.provider?.summary, "Claude · claude-haiku-4-5, claude-sonnet-4-5, claude-opus-4-1")
    }

    func testSpendBlockedAsTextOrFalse() throws {
        let capped = try decode(SpendStatus.self, #"{"hourUsd":5.2,"dayUsd":9,"subscriptionDayUsd":0,"limits":{"dailyUsd":50,"hourlyUsd":5,"maxConcurrentRuns":2},"blocked":"The hourly spend cap ($5) is reached. Work resumes when the last hour's spend drops, or raise the cap in Settings → Safety."}"#)
        XCTAssertEqual(capped.blocked?.hasPrefix("The hourly spend cap ($5)"), true)
        // the web app's type allows false as well
        let off = try decode(SpendStatus.self, #"{"hourUsd":0,"dayUsd":0,"subscriptionDayUsd":0,"limits":{"dailyUsd":0,"hourlyUsd":0,"maxConcurrentRuns":1},"blocked":false}"#)
        XCTAssertNil(off.blocked)
        // older servers leave fields out
        let old = try decode(SpendStatus.self, #"{"hourUsd":1,"dayUsd":2,"limits":{"dailyUsd":10}}"#)
        XCTAssertEqual(old.subscriptionDayUsd, 0)
        XCTAssertEqual(old.limits.maxConcurrentRuns, 1)
        XCTAssertEqual(try decode(Health.self, #"{"ok":true,"apiKey":false,"push":false,"halted":true,"spend":{"blocked":false}}"#).halted, true)
    }

    // MARK: approvals

    func testReviewAndRules() throws {
        XCTAssertTrue(try decode(SettingsReview.self, #"{"mode":"on"}"#).isOn)
        XCTAssertFalse(try decode(SettingsReview.self, #"{"mode":"off"}"#).isOn)
        XCTAssertFalse(try decode(SettingsReview.self, #"{}"#).isOn)

        let json = #"""
        [{"id":"rule_0123456789abcdef","kind":"command","pattern":"git push --force","action":"block","botId":null,"note":null,"createdAt":"2026-12-10T10:00:00.000Z"},
         {"id":"rule_1123456789abcdef","kind":"tool","pattern":"*send_email*","action":"ask","botId":null,"note":"mail goes out","createdAt":"2026-12-10T10:01:00.000Z"},
         {"id":"rule_2123456789abcdef","kind":"host","pattern":"*.example.com","action":"block","botId":"bot_1","note":"","createdAt":"2026-12-10T10:02:00.000Z"}]
        """#
        let rules = try decode([SettingsRule].self, json)
        XCTAssertEqual(rules.map(\.actionLabel), ["Blocked", "Asks first", "Blocked"])
        XCTAssertEqual(rules.map(\.detail), ["Command", "Tool · mail goes out", "Host"])
        XCTAssertEqual(rules[0].removeQuestion, #"Remove the rule for "git push --force"?"#)
        XCTAssertEqual(rules[2].botId, "bot_1")
        XCTAssertEqual(SettingsRuleKind.allCases.map(\.label), ["A command", "A tool"])
        XCTAssertEqual(SettingsRuleKind.tool.fieldLabel, "Named")
        XCTAssertEqual(SettingsRuleAction.allCases.map(\.label), ["Ask me first", "Block it"])
    }

    // MARK: model

    func testProviderPlanAndWebSearch() throws {
        let p = try decode(ProviderSettings.self, #"{"kind":"anthropic","baseUrl":"https://api.anthropic.com","models":{"fast":"claude-haiku-4-5","build":"","deep":"claude-opus-4-1"},"hasKey":false,"subscription":true,"allowPrivate":false}"#)
        XCTAssertEqual(p.kind.label, "Anthropic")
        XCTAssertEqual(ProviderKind.openai.label, "OpenAI-compatible")
        XCTAssertEqual(p.models.line, "Fast claude-haiku-4-5 · Build default · Deep claude-opus-4-1")
        XCTAssertFalse(p.hasKey)
        XCTAssertTrue(p.subscription)
        XCTAssertEqual(ProviderKind.anthropic.defaultBaseUrl, "https://api.anthropic.com")
        XCTAssertEqual(ProviderKind.openai.defaultBaseUrl, "")
        XCTAssertEqual(ProviderKind.openai.modelPlaceholder, "required")
        // an unknown kind or missing fields don't break the screen
        let odd = try decode(ProviderSettings.self, #"{"kind":"gemini","baseUrl":"https://x.dev"}"#)
        XCTAssertEqual(odd.kind, .anthropic)
        XCTAssertEqual(odd.models, TierModels())

        let limited = try decode(ProviderPlanStatus.self, #"{"subscription":true,"hasKey":true,"limitedUntil":"2026-12-11T15:00:00.000Z","using":"api"}"#)
        XCTAssertTrue(limited.isLimited)
        XCTAssertEqual(limited.limitedUntilDate, ISO8601DateFormatter().date(from: "2026-12-11T15:00:00Z"))
        XCTAssertEqual(limited.using, "api")
        let fresh = try decode(ProviderPlanStatus.self, #"{"subscription":true,"hasKey":false,"limitedUntil":null,"using":"plan"}"#)
        XCTAssertFalse(fresh.isLimited)
        XCTAssertEqual(ProviderPlanStatus.explanation(hasKey: true, limited: true),
                       "Background runs, loops and schedules use your plan first. Until it resets they run on the API key. Chat replies and the team builder always use the API key.")
        XCTAssertEqual(ProviderPlanStatus.explanation(hasKey: true, limited: false),
                       "Background runs, loops and schedules use your plan first. If the plan's usage runs out, they carry on with the API key until it resets. Chat replies and the team builder always use the API key.")
        XCTAssertEqual(ProviderPlanStatus.explanation(hasKey: false, limited: false),
                       "Background runs, loops and schedules use your plan first. Add an API key to keep working when the plan's usage runs out. Chat replies and the team builder always use the API key.")
        XCTAssertEqual(ProviderPlanStatus.notConnectedNote(hasKey: true), "Background runs use the API key.")

        let web = try decode(SettingsWebSearchStatus.self, #"{"search":true,"reader":false,"firewall":null}"#)
        XCTAssertTrue(web.search)
        XCTAssertNil(web.firewall)
        XCTAssertEqual(try decode(SettingsWebSearchStatus.self, #"{"search":false,"reader":true,"firewall":false}"#).firewall, false)
        XCTAssertEqual(SettingsWebSearchStatus.note(web), "Bots search with your own SearXNG and read pages with Crawl4AI, on this server: no per-search fees. Without the page reader, pages are read with a plain download (no JavaScript).")
        XCTAssertEqual(SettingsWebSearchStatus.note(nil), "Bots search with your own SearXNG and read pages with Crawl4AI, on this server: no per-search fees.")
    }

    // MARK: Telegram

    func testTelegram() throws {
        let off = try decode(TelegramSettings.self, #"{"configured":false,"bot":null,"mode":"off","paired":false,"links":0}"#)
        XCTAssertFalse(off.configured)
        XCTAssertNil(off.pairingLink)
        let on = try decode(TelegramSettings.self, #"{"configured":true,"bot":"forge_bot","mode":"webhook","paired":true,"links":1}"#)
        XCTAssertEqual(on.linksLine, "1 linked chat")
        XCTAssertNil(on.pairCode)
        let connected = try decode(TelegramSettings.self, #"{"configured":true,"bot":"forge_bot","mode":"polling","paired":false,"links":3,"pairCode":"A1B2C3D4E5","link":"https://t.me/forge_bot"}"#)
        XCTAssertEqual(connected.pairCode, "A1B2C3D4E5")
        XCTAssertEqual(connected.pairingLink, "https://t.me/forge_bot")
        XCTAssertEqual(connected.linksLine, "3 linked chats")
        // pairing again sends no link: the bot's own
        let again = try decode(TelegramSettings.self, #"{"configured":true,"bot":"forge_bot","mode":"webhook","paired":false,"links":0,"pairCode":"0F0F0F0F0F"}"#)
        XCTAssertEqual(again.pairingLink, "https://t.me/forge_bot")
    }

    // MARK: signed-in browsers

    func testWebSessionsAndBrowserNames() throws {
        let json = #"""
        [{"id":"0123456789abcdef","createdAt":"2026-12-01T10:00:00.000Z","lastSeen":"2026-12-10T09:00:00.000Z","expiresAt":"2027-01-01T10:00:00.000Z",
          "userAgent":"Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1","ip":"203.0.113.5","current":false},
         {"id":"fedcba9876543210","createdAt":"2026-12-01T10:00:00.000Z","lastSeen":"2026-12-02T09:00:00.000Z","expiresAt":"2027-01-01T10:00:00.000Z","userAgent":null,"ip":null,"current":true}]
        """#
        let s = try decode([SettingsWebSession].self, json)
        XCTAssertEqual(s[0].browser, "Safari on iPhone")
        XCTAssertEqual(s[0].ip, "203.0.113.5")
        XCTAssertFalse(s[0].current)
        XCTAssertEqual(s[1].browser, "Unknown browser")
        XCTAssertTrue(s[1].current)

        let name = SettingsWebSession.browserName
        XCTAssertEqual(name("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"), "Chrome on Mac")
        XCTAssertEqual(name("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36 Edg/131.0.0.0"), "Edge on Windows")
        XCTAssertEqual(name("Mozilla/5.0 (X11; Linux x86_64; rv:133.0) Gecko/20100101 Firefox/133.0"), "Firefox on Linux")
        XCTAssertEqual(name("Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36"), "Chrome on Android")
        XCTAssertEqual(name("Mozilla/5.0 (iPad; CPU OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Safari/604.1"), "Safari on iPhone")
        XCTAssertEqual(name("curl/8.5.0"), "Browser")
    }

    // MARK: connections

    func testConnections() throws {
        let json = #"""
        [{"id":"conn_0123456789abcdef","name":"github","url":"https://api.githubcopilot.com/mcp/","auth":"oauth","chatId":null,"botIds":null,"enabled":true,
          "status":"connected","lastError":null,"origin":"user","kind":"remote",
          "tools":[{"name":"list_issues","description":"List issues in a repository","mode":"allow","approved":true,"readOnly":true},
                   {"name":"create_issue","description":"","mode":"ask","approved":false,"readOnly":false},
                   {"name":"delete_repo","description":"Deletes it","mode":"off","approved":false,"readOnly":false}],
          "needsReview":2,"createdAt":"2026-12-10T10:00:00.000Z"},
         {"id":"conn_1123456789abcdef","name":"memory","url":"stdio:memory","auth":"none","chatId":"chat_1","botIds":null,"enabled":true,
          "status":"error","lastError":"spawn npx ENOENT","origin":"skill","kind":"stdio","command":"npx -y @modelcontextprotocol/server-memory",
          "tools":[{"name":"remember","description":"Keep a note","mode":"allow","approved":true,"readOnly":false}],"needsReview":0,"createdAt":"2026-12-10T10:00:00.000Z"},
         {"id":"conn_2123456789abcdef","name":"linear","url":"https://mcp.linear.app/mcp","auth":"bearer","chatId":"chat_gone","botIds":["bot_1"],"enabled":false,
          "status":"needs_auth","lastError":null,"origin":"user","kind":"remote","tools":[],"needsReview":0,"createdAt":"2026-12-10T10:00:00.000Z"},
         {"id":"conn_3123456789abcdef","name":"notes","url":"https://notes.example.com/mcp","auth":"none","chatId":null,"botIds":null,"enabled":true,
          "status":"pending","lastError":null,"origin":"user","kind":"remote","tools":[],"needsReview":0,"createdAt":"2026-12-10T10:00:00.000Z"},
         {"id":"conn_4123456789abcdef","name":"odd","url":"https://odd.example.com/mcp","auth":"none","chatId":null,"enabled":true,"status":"sleeping","tools":[{"name":"x","mode":"later"}]}]
        """#
        let c = try decode([Connection].self, json)
        XCTAssertEqual(c.map(\.statusLabel), ["Connected", "Didn't start", "Off", "Starts when first used", "sleeping"])
        XCTAssertEqual(c.map(\.statusTone), [.ok, .bad, .neutral, .neutral, .neutral])
        XCTAssertEqual(c.map(\.refreshLabel), ["Refresh", "Restart", "Sign in", "Refresh", "Refresh"])
        XCTAssertEqual(c.map(\.toggleLabel), ["Turn off", "Turn off", "Turn on", "Turn off", "Turn off"])

        let gh = c[0]
        XCTAssertEqual(gh.location, "https://api.githubcopilot.com/mcp/")
        XCTAssertEqual(gh.summary(chatTitle: nil), "3 tools · every chat · signed in")
        XCTAssertEqual(gh.tools.map(\.mode), [.allow, .ask, .off])
        XCTAssertEqual(gh.tools[0].readOnly, true)
        XCTAssertEqual(gh.reviewText, "2 tools are new or changed on the server and stay off until you approve: create_issue, delete_repo")
        XCTAssertNil(gh.errorLine)
        XCTAssertFalse(gh.fromSkill)

        let mem = c[1]
        XCTAssertTrue(mem.isStdio)
        XCTAssertTrue(mem.fromSkill)
        XCTAssertEqual(mem.location, "npx -y @modelcontextprotocol/server-memory")
        XCTAssertEqual(mem.summary(chatTitle: "Launch"), "1 tool · only in Launch · runs on the team machine")
        XCTAssertEqual(mem.errorLine, "spawn npx ENOENT")

        let linear = c[2]
        XCTAssertEqual(linear.summary(chatTitle: nil), "0 tools · only in one chat · key")
        XCTAssertEqual(linear.botIds, ["bot_1"])
        XCTAssertEqual(linear.removeQuestion, "Remove linear? Its key or sign-in is deleted.")
        XCTAssertEqual(c[3].summary(chatTitle: nil), "0 tools · every chat")
        XCTAssertEqual(c[4].tools.first?.mode, .ask, "an unknown mode reads as ask")

        var one = gh
        one.needsReview = 1
        one.tools = [gh.tools[1]]
        XCTAssertEqual(one.reviewText, "1 tool is new or changed on the server and stay off until you approve: create_issue")

        XCTAssertEqual(Connection.cleanName("My Server!"), "my_server_")
        XCTAssertEqual(Connection.cleanName("github"), "github")
        XCTAssertEqual(Connection.cleanName("Linear-2"), "linear_2")
        XCTAssertEqual(Connection.cleanName("é"), "_")
        XCTAssertEqual(ConnectionAuth.allCases.map(\.label), ["Sign in", "Key", "Nothing"])
        XCTAssertEqual(ConnectionAuth.nothing.rawValue, "none")
        XCTAssertEqual(ConnectionPlace.allCases.map(\.label), ["At a URL", "On a team's machine"])
        XCTAssertEqual(ConnectionToolMode.allCases.map(\.label), ["Allow", "Ask", "Off"])
    }

    func testConnectionAddAndRefreshAnswers() throws {
        let conn = #"{"id":"conn_0123456789abcdef","name":"github","url":"https://api.githubcopilot.com/mcp/","auth":"oauth","chatId":null,"botIds":null,"enabled":true,"status":"needs_auth","lastError":null,"origin":"user","kind":"remote","tools":[],"needsReview":0,"createdAt":"2026-12-10T10:00:00.000Z"}"#
        let added = try decode(ConnectionAdded.self, #"{"connection":\#(conn),"authorizeUrl":"https://github.com/login/oauth/authorize?client_id=x&state=y"}"#)
        XCTAssertEqual(added.authorizeUrl, "https://github.com/login/oauth/authorize?client_id=x&state=y")
        XCTAssertNil(added.toast, "waiting for a sign-in: no toast, the banner says it")

        let ok = try decode(ConnectionAdded.self, #"{"connection":{"id":"conn_1","name":"notes","url":"https://n.dev/mcp","auth":"none","chatId":null,"botIds":null,"enabled":true,"status":"connected","lastError":null,"origin":"user","kind":"remote","tools":[{"name":"a","description":"","mode":"allow","approved":true,"readOnly":true}],"needsReview":0,"createdAt":"x"}}"#)
        XCTAssertNil(ok.authorizeUrl)
        XCTAssertEqual(ok.toast, "notes: 1 tools")

        let broken = try decode(ConnectionAdded.self, #"{"connection":{"id":"conn_2","name":"memory","url":"stdio:memory","auth":"none","chatId":"c1","botIds":null,"enabled":true,"status":"error","lastError":null,"origin":"user","kind":"stdio","command":"npx x","tools":[],"needsReview":0,"createdAt":"x"}}"#)
        XCTAssertEqual(broken.toast, "Added, but it didn't start: unknown error")
        let remote = try decode(ConnectionAdded.self, #"{"connection":{"id":"conn_3","name":"api","url":"https://a.dev/mcp","auth":"bearer","status":"error","lastError":"HTTP 401","kind":"remote","tools":[]}}"#)
        XCTAssertEqual(remote.toast, "Added, but can't connect: HTTP 401")

        let signIn = try decode(ConnectionRefresh.self, #"{"status":"needs_auth","authorizeUrl":"https://auth.example.com/a","connection":\#(conn)}"#)
        XCTAssertEqual(signIn.authorizeUrl, "https://auth.example.com/a")
        XCTAssertEqual(signIn.connection?.name, "github")
        XCTAssertEqual(try decode(ConnectionRefresh.self, #"{"status":"connected","connection":\#(conn)}"#).toast, "Connected")
        XCTAssertEqual(try decode(ConnectionRefresh.self, #"{"status":"error","connection":\#(conn)}"#).toast, "Still can't connect")
    }

    // MARK: requests

    private func stubbed(_ reply: String = "{}") -> BackendClient {
        SettingsStubProtocol.reset(reply: reply)
        let cfg = URLSessionConfiguration.ephemeral
        cfg.protocolClasses = [SettingsStubProtocol.self]
        return BackendClient(config: BackendConfig(baseURL: URL(string: "https://forge.test")!, token: "t"), session: URLSession(configuration: cfg))
    }

    private let connJSON = #"{"id":"conn_1","name":"notes","url":"https://n.dev/mcp","auth":"none","chatId":null,"botIds":null,"enabled":true,"status":"connected","lastError":null,"origin":"user","kind":"remote","tools":[],"needsReview":0,"createdAt":"x"}"#

    func testConnectionRequests() async throws {
        var api = stubbed(connJSON)
        try await api.setConnection(id: "conn_1", chatId: nil)
        XCTAssertEqual(SettingsStubProtocol.last?.method, "PATCH")
        XCTAssertEqual(SettingsStubProtocol.last?.path, "/connections/conn_1")
        XCTAssertEqual(SettingsStubProtocol.last?.body, ["chatId": nil])

        try await api.setConnection(id: "conn_1", chatId: "chat_9")
        XCTAssertEqual(SettingsStubProtocol.last?.body, ["chatId": "chat_9"])
        try await api.setConnection(id: "conn_1", enabled: false)
        XCTAssertEqual(SettingsStubProtocol.last?.body, ["enabled": false])
        try await api.setConnectionTool(id: "conn_1", tool: "create_issue", mode: .allow)
        XCTAssertEqual(SettingsStubProtocol.last?.body, ["modes": ["create_issue": "allow"]])
        try await api.approveConnectionTools(id: "conn_1")
        XCTAssertEqual(SettingsStubProtocol.last?.method, "POST")
        XCTAssertEqual(SettingsStubProtocol.last?.path, "/connections/conn_1/approve")

        api = stubbed(#"{"connection":\#(connJSON)}"#)
        _ = try await api.addConnection(name: "linear", url: " https://mcp.linear.app/mcp ", auth: .bearer, token: " key ")
        XCTAssertEqual(SettingsStubProtocol.last?.path, "/connections")
        XCTAssertEqual(SettingsStubProtocol.last?.body, ["name": "linear", "url": "https://mcp.linear.app/mcp", "auth": "bearer", "token": "key"])
        _ = try await api.addConnection(name: "github", url: "https://api.githubcopilot.com/mcp/", auth: .oauth, token: "ignored")
        XCTAssertEqual(SettingsStubProtocol.last?.body, ["name": "github", "url": "https://api.githubcopilot.com/mcp/", "auth": "oauth"])
        _ = try await api.addConnection(name: "notes", url: "https://n.dev/mcp", auth: .nothing)
        XCTAssertEqual(SettingsStubProtocol.last?.body?["auth"], "none")
        _ = try await api.addConnection(name: "memory", command: " npx -y @modelcontextprotocol/server-memory ", chatId: "chat_1")
        XCTAssertEqual(SettingsStubProtocol.last?.body, ["name": "memory", "command": "npx -y @modelcontextprotocol/server-memory", "chatId": "chat_1"])

        api = stubbed(#"{"status":"connected","connection":\#(connJSON)}"#)
        let r = try await api.refreshConnection(id: "conn_1")
        XCTAssertEqual(r.status, "connected")
        XCTAssertEqual(SettingsStubProtocol.last?.path, "/connections/conn_1/refresh")

        api = stubbed(#"{"ok":true}"#)
        try await api.removeConnection(id: "conn_1")
        XCTAssertEqual(SettingsStubProtocol.last?.method, "DELETE")
        XCTAssertEqual(SettingsStubProtocol.last?.path, "/connections/conn_1")
    }

    func testSettingsRequests() async throws {
        var api = stubbed(#"{"id":"rule_1","kind":"command","pattern":"rm -rf","action":"ask","botId":null,"note":null,"createdAt":"x"}"#)
        let rule = try await api.addSettingsRule(kind: .command, action: .ask, pattern: "  rm -rf ", note: "  ")
        XCTAssertEqual(rule.pattern, "rm -rf")
        XCTAssertEqual(SettingsStubProtocol.last?.method, "POST")
        XCTAssertEqual(SettingsStubProtocol.last?.path, "/rules")
        XCTAssertEqual(SettingsStubProtocol.last?.body, ["kind": "command", "action": "ask", "pattern": "rm -rf"])
        _ = try await api.addSettingsRule(kind: .tool, action: .block, pattern: "*send_email*", note: " why ")
        XCTAssertEqual(SettingsStubProtocol.last?.body, ["kind": "tool", "action": "block", "pattern": "*send_email*", "note": "why"])

        api = stubbed(#"{"mode":"on"}"#)
        let review = try await api.setSettingsReview(on: true)
        XCTAssertTrue(review.isOn)
        XCTAssertEqual(SettingsStubProtocol.last?.method, "PUT")
        XCTAssertEqual(SettingsStubProtocol.last?.body, ["mode": "on"])

        api = stubbed(#"{"hourUsd":0,"dayUsd":0,"subscriptionDayUsd":0,"limits":{"dailyUsd":12.5,"hourlyUsd":0,"maxConcurrentRuns":4},"blocked":null}"#)
        let spend = try await api.setLimits(SpendLimits(dailyUsd: 12.5, hourlyUsd: 0, maxConcurrentRuns: 4))
        XCTAssertEqual(spend.limits.maxConcurrentRuns, 4)
        XCTAssertEqual(SettingsStubProtocol.last?.path, "/settings/limits")
        XCTAssertEqual(SettingsStubProtocol.last?.body, ["dailyUsd": 12.5, "hourlyUsd": 0, "maxConcurrentRuns": 4])

        api = stubbed(#"{"kind":"openai","baseUrl":"https://api.openai.com/v1","models":{"fast":"a","build":"b","deep":"c"},"hasKey":true,"subscription":false,"allowPrivate":false}"#)
        try await api.setProvider(kind: .openai, baseUrl: "https://api.openai.com/v1", apiKey: "", models: TierModels(fast: "a", build: "b", deep: "c"))
        XCTAssertEqual(SettingsStubProtocol.last?.body, ["kind": "openai", "baseUrl": "https://api.openai.com/v1", "models": ["fast": "a", "build": "b", "deep": "c"]], "an empty key keeps the saved one")

        api = stubbed(#"{"configured":true,"bot":"forge_bot","mode":"polling","paired":false,"links":0,"pairCode":"A1B2C3D4E5","link":"https://t.me/forge_bot"}"#)
        let tg = try await api.connectTelegram(token: " 123456789:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA ")
        XCTAssertEqual(tg.pairCode, "A1B2C3D4E5")
        XCTAssertEqual(SettingsStubProtocol.last?.body, ["token": "123456789:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"])
        try await api.pairTelegramAgain()
        XCTAssertEqual(SettingsStubProtocol.last?.path, "/settings/telegram/unpair")
        try await api.turnOffTelegram()
        XCTAssertEqual(SettingsStubProtocol.last?.method, "DELETE")

        api = stubbed(#"{"subscription":true,"hasKey":true,"limitedUntil":null,"using":"plan"}"#)
        let plan = try await api.retryProviderPlan()
        XCTAssertFalse(plan.isLimited)
        XCTAssertEqual(SettingsStubProtocol.last?.method, "DELETE")
        XCTAssertEqual(SettingsStubProtocol.last?.path, "/settings/plan/limit")

        api = stubbed(#"{"ok":true}"#)
        try await api.signOutWebSession(id: "0123456789abcdef")
        XCTAssertEqual(SettingsStubProtocol.last?.path, "/auth/sessions/0123456789abcdef")
        try await api.deleteSettingsRule(id: "rule_1")
        XCTAssertEqual(SettingsStubProtocol.last?.path, "/rules/rule_1")

        api = stubbed("id,at,actor,action,target,detail,run_id\n1,2026-12-10,app,kill_switch.on,,,\n")
        let csv = try await api.auditCSV()
        XCTAssertTrue(String(decoding: csv, as: UTF8.self).hasPrefix("id,at,actor,action"))
        XCTAssertEqual(SettingsStubProtocol.last?.path, "/audit")
        XCTAssertEqual(SettingsStubProtocol.last?.query, "format=csv&limit=50000")
    }

    func testServerErrorsReadAsTheirMessage() async throws {
        let api = stubbed(#"{"error":"that doesn't look like a BotFather token (123456789:AA...)"}"#)
        SettingsStubProtocol.status = 400
        do {
            try await api.connectTelegram(token: "nope")
            XCTFail("expected 400")
        } catch let e as BackendError {
            XCTAssertEqual(e.status, 400)
            XCTAssertEqual(e.message, "that doesn't look like a BotFather token (123456789:AA...)")
        }
    }
}

/// Answers every request with a canned reply and remembers what was asked.
final class SettingsStubProtocol: URLProtocol {
    struct Seen {
        var method: String
        var path: String
        var query: String?
        var body: JSONValue?
    }

    private static let lock = NSLock()
    private static var _seen: [Seen] = []
    private static var _reply = "{}"
    private static var _status = 200

    static var last: Seen? { lock.lock(); defer { lock.unlock() }; return _seen.last }
    static var status: Int {
        get { lock.lock(); defer { lock.unlock() }; return _status }
        set { lock.lock(); _status = newValue; lock.unlock() }
    }

    static func reset(reply: String) {
        lock.lock()
        _seen = []
        _reply = reply
        _status = 200
        lock.unlock()
    }

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

    override func startLoading() {
        var data = request.httpBody
        if data == nil, let stream = request.httpBodyStream {
            var all = Data()
            stream.open()
            var buf = [UInt8](repeating: 0, count: 4096)
            while stream.hasBytesAvailable {
                let n = stream.read(&buf, maxLength: buf.count)
                if n <= 0 { break }
                all.append(buf, count: n)
            }
            stream.close()
            data = all
        }
        let url = request.url!
        let comps = URLComponents(url: url, resolvingAgainstBaseURL: false)
        let seen = Seen(method: request.httpMethod ?? "GET", path: url.path, query: comps?.query,
                        body: data.flatMap { $0.isEmpty ? nil : try? JSONValue.parse($0) })
        Self.lock.lock()
        Self._seen.append(seen)
        let reply = Self._reply, status = Self._status
        Self.lock.unlock()
        let resp = HTTPURLResponse(url: url, statusCode: status, httpVersion: "HTTP/1.1", headerFields: ["Content-Type": "application/json"])!
        client?.urlProtocol(self, didReceive: resp, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: Data(reply.utf8))
        client?.urlProtocolDidFinishLoading(self)
    }

    override func stopLoading() {}
}
