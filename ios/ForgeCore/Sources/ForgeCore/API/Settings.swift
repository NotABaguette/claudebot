import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

// Settings, as the web app's Settings screen reads and changes it (server/web/src/screens/More.tsx, Approvals.tsx
// and Connections.tsx): Auto review and your rules, the Claude plan and web search status, Telegram, signed-in
// browsers and the MCP connections. Spend caps and the kill switch are in Safety.swift, the model provider in
// Provider.swift.

// MARK: - Approvals: Auto review and your rules

/// `GET /settings/review`: whether a reviewer checks a flagged action against your own words before you are asked.
public struct SettingsReview: Codable, Sendable, Equatable {
    /// "off" or "on".
    public var mode: String
    public var isOn: Bool { mode == "on" }

    public init(on: Bool) { mode = on ? "on" : "off" }
    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        mode = c.soft(.mode, "off") == "on" ? "on" : "off"
    }
}

/// What a rule looks at. The server also has "host" rules, which the app can show but not create.
public enum SettingsRuleKind: String, Codable, Sendable, CaseIterable, Identifiable {
    case command, tool
    public var id: String { rawValue }
    /// "Applies to"
    public var label: String { self == .command ? "A command" : "A tool" }
    /// The pattern field's label.
    public var fieldLabel: String { self == .command ? "Containing" : "Named" }
    public var placeholder: String { self == .command ? "git push --force" : "*send_email*" }
}

/// What a rule does: always ask you first, or refuse.
public enum SettingsRuleAction: String, Codable, Sendable, CaseIterable, Identifiable {
    case ask, block
    public var id: String { rawValue }
    /// "Then"
    public var label: String { self == .ask ? "Ask me first" : "Block it" }
}

/// One of your rules (`GET /rules`): a command or tool that is always blocked, or always asks you first.
public struct SettingsRule: Codable, Sendable, Identifiable, Hashable {
    public var id: String
    /// command | tool | host
    public var kind: String
    public var pattern: String
    /// block | ask
    public var action: String
    public var botId: String?
    public var note: String?
    public var createdAt: String

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        kind = c.soft(.kind, "command")
        pattern = c.soft(.pattern, "")
        action = c.soft(.action, "ask")
        botId = c.soft(.botId)
        note = c.soft(.note)
        createdAt = c.soft(.createdAt, "")
    }

    public var blocks: Bool { action == "block" }
    /// "Blocked" or "Asks first".
    public var actionLabel: String { blocks ? "Blocked" : "Asks first" }
    public var kindLabel: String { kind == "command" ? "Command" : kind == "tool" ? "Tool" : "Host" }
    /// "Command · why", as the web app's row says it.
    public var detail: String { kindLabel + ((note ?? "").isEmpty ? "" : " · \(note!)") }
    public var removeQuestion: String { "Remove the rule for \"\(pattern)\"?" }
}

// MARK: - Model: the Claude plan and web search

/// `GET /settings/plan`: background work runs on the Claude plan first and on the API key once the plan's usage
/// runs out.
public struct ProviderPlanStatus: Codable, Sendable, Equatable {
    public var subscription: Bool
    public var hasKey: Bool
    /// ISO time the plan's usage limit resets, while it is in force.
    public var limitedUntil: String?
    /// What background runs use right now: plan | api | none.
    public var using: String

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        subscription = c.flag(.subscription)
        hasKey = c.flag(.hasKey)
        let until: String? = c.soft(.limitedUntil)
        limitedUntil = until?.isEmpty == true ? nil : until
        using = c.soft(.using, "none")
    }

    public var isLimited: Bool { limitedUntil != nil }
    public var limitedUntilDate: Date? { Format.date(limitedUntil) }

    /// After "Claude plan: not connected.": what background runs use instead.
    public static func notConnectedNote(hasKey: Bool) -> String { hasKey ? "Background runs use the API key." : "" }

    /// The explanation under "Claude plan: Connected", as the web app words it.
    public static func explanation(hasKey: Bool, limited: Bool) -> String {
        let then = hasKey
            ? (limited ? "Until it resets they run on the API key." : "If the plan's usage runs out, they carry on with the API key until it resets.")
            : "Add an API key to keep working when the plan's usage runs out."
        return "Background runs, loops and schedules use your plan first. \(then) Chat replies and the team builder always use the API key."
    }
}

/// `GET /settings/websearch`: the server's own SearXNG and Crawl4AI, which bots use to search and read the web.
public struct SettingsWebSearchStatus: Codable, Sendable, Equatable {
    public var search: Bool
    public var reader: Bool
    /// false: the firewall rule that keeps the crawler off your network is missing; null: not checked here.
    public var firewall: Bool?

    public init(search: Bool, reader: Bool, firewall: Bool?) { self.search = search; self.reader = reader; self.firewall = firewall }
    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        search = c.flag(.search)
        reader = c.flag(.reader)
        firewall = c.soft(.firewall)
    }

    /// The text under the pills; `status` is nil while it is still being checked.
    public static func note(_ status: SettingsWebSearchStatus?) -> String {
        "Bots search with your own SearXNG and read pages with Crawl4AI, on this server: no per-search fees."
            + (status.map { $0.reader ? "" : " Without the page reader, pages are read with a plain download (no JavaScript)." } ?? "")
    }
}

// MARK: - Telegram

/// `GET /settings/telegram`, and the answer of connecting, pairing again and turning it off. Connecting and
/// pairing again also hand back a one-time pairing code.
public struct TelegramSettings: Codable, Sendable, Equatable {
    public var configured: Bool
    /// The BotFather bot's username, without @.
    public var bot: String?
    /// webhook | polling | off
    public var mode: String
    public var paired: Bool
    /// Telegram groups linked to a team.
    public var links: Int
    /// Send `/start <pairCode>` to the bot to pair (only right after connecting or pairing again).
    public var pairCode: String?
    /// https://t.me/<bot> (only right after connecting).
    public var link: String?

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        configured = c.flag(.configured)
        let b: String? = c.soft(.bot)
        bot = b?.isEmpty == true ? nil : b
        mode = c.soft(.mode, "off")
        paired = c.flag(.paired)
        links = c.soft(.links, 0)
        pairCode = c.soft(.pairCode)
        link = c.soft(.link)
    }

    /// "3 linked chats"
    public var linksLine: String { "\(links) linked chat\(links == 1 ? "" : "s")" }
    /// Where to send the pairing code: the link the server gave, or the bot's own.
    public var pairingLink: String? { link ?? bot.map { "https://t.me/\($0)" } }
}

// MARK: - Signed-in browsers

/// A web app sign-in (`GET /auth/sessions`). The app itself signs in with the app token, so none is "current" here.
public struct SettingsWebSession: Codable, Sendable, Identifiable, Hashable {
    public var id: String
    public var createdAt: String
    public var lastSeen: String
    public var expiresAt: String?
    public var userAgent: String?
    public var ip: String?
    public var current: Bool

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        createdAt = c.soft(.createdAt, "")
        lastSeen = c.soft(.lastSeen, "")
        expiresAt = c.soft(.expiresAt)
        userAgent = c.soft(.userAgent)
        ip = c.soft(.ip)
        current = c.flag(.current)
    }

    public var browser: String { Self.browserName(userAgent) }

    /// "Safari on iPhone", "Chrome on Mac", "Firefox", or "Unknown browser" (the web app's browserName).
    public static func browserName(_ ua: String?) -> String {
        guard let ua else { return "Unknown browser" }
        let os = ua.contains("iPhone") || ua.contains("iPad") ? "iPhone"
            : ua.contains("Android") ? "Android"
            : ua.contains("Mac OS X") ? "Mac"
            : ua.contains("Windows") ? "Windows"
            : ua.contains("Linux") ? "Linux" : ""
        let br = ua.contains("Edg/") ? "Edge"
            : ua.contains("Firefox/") ? "Firefox"
            : ua.contains("Chrome/") ? "Chrome"
            : ua.contains("Safari/") ? "Safari" : "Browser"
        return os.isEmpty ? br : "\(br) on \(os)"
    }
}

// MARK: - Connections: MCP servers the bots can use

/// What a connection's tool does when a bot calls it.
public enum ConnectionToolMode: String, Codable, Sendable, CaseIterable, Identifiable {
    case allow, ask, off
    public var id: String { rawValue }
    public var label: String {
        switch self {
        case .allow: return "Allow"
        case .ask: return "Ask"
        case .off: return "Off"
        }
    }
}

/// How a server at a URL signs in.
public enum ConnectionAuth: String, Codable, Sendable, CaseIterable, Identifiable {
    case oauth, bearer
    case nothing = "none"
    public var id: String { rawValue }
    public var label: String {
        switch self {
        case .oauth: return "Sign in"
        case .bearer: return "Key"
        case .nothing: return "Nothing"
        }
    }
}

/// Where a new connection runs: a service at a URL, or a command on a team's machine.
public enum ConnectionPlace: String, Sendable, CaseIterable, Identifiable {
    case remote, stdio
    public var id: String { rawValue }
    public var label: String { self == .remote ? "At a URL" : "On a team's machine" }
}

/// One tool a connection offers.
public struct ConnectionTool: Codable, Sendable, Identifiable, Hashable {
    public var name: String
    public var description: String
    public var mode: ConnectionToolMode
    /// false: new or changed on the server since you approved it; it stays off until you do.
    public var approved: Bool
    public var readOnly: Bool
    public var id: String { name }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        name = c.soft(.name, "")
        description = c.soft(.description, "")
        mode = ConnectionToolMode(rawValue: c.soft(.mode, "ask")) ?? .ask
        approved = c.flag(.approved, true)
        readOnly = c.flag(.readOnly)
    }
}

/// An MCP server the bots can use (`GET /connections`).
public struct Connection: Codable, Sendable, Identifiable, Hashable {
    public var id: String
    public var name: String
    /// remote | stdio
    public var kind: String
    /// The command line, for a server on the team machine.
    public var command: String?
    public var url: String
    /// none | bearer | oauth
    public var auth: String
    /// The one chat that may use it; nil: every chat.
    public var chatId: String?
    public var botIds: [String]?
    public var enabled: Bool
    /// connected | needs_auth | error | pending
    public var status: String
    public var lastError: String?
    /// user | skill
    public var origin: String
    public var tools: [ConnectionTool]
    /// Tools that are new or changed on the server since you approved them.
    public var needsReview: Int
    public var createdAt: String?

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        name = c.soft(.name, "")
        kind = c.soft(.kind, "remote")
        command = c.soft(.command)
        url = c.soft(.url, "")
        auth = c.soft(.auth, "none")
        chatId = c.soft(.chatId)
        botIds = c.soft(.botIds)
        enabled = c.flag(.enabled, true)
        status = c.soft(.status, "pending")
        lastError = c.soft(.lastError)
        origin = c.soft(.origin, "user")
        tools = c.soft(.tools, [])
        needsReview = c.soft(.needsReview, 0)
        createdAt = c.soft(.createdAt)
    }

    public var isStdio: Bool { kind == "stdio" }
    public var fromSkill: Bool { origin == "skill" }
    /// The command (on the team machine) or the URL.
    public var location: String { isStdio ? (command ?? "") : url }

    /// The status pill's text.
    public var statusLabel: String {
        if !enabled { return "Off" }
        switch status {
        case "connected": return "Connected"
        case "needs_auth": return "Needs sign-in"
        case "error": return isStdio ? "Didn't start" : "Can't connect"
        case "pending": return "Starts when first used"
        default: return status
        }
    }

    /// The status pill's colour.
    public var statusTone: Format.Tone {
        if !enabled { return .neutral }
        switch status {
        case "connected": return .ok
        case "needs_auth": return .warn
        case "error": return .bad
        default: return .neutral
        }
    }

    /// The error to show under the card, when it failed.
    public var errorLine: String? { status == "error" && !(lastError ?? "").isEmpty ? lastError : nil }

    /// "3 tools · only in Launch · signed in". `chatTitle` is the title of `chatId`'s chat, if the app knows it.
    public func summary(chatTitle: String?) -> String {
        let scope = chatId != nil ? "only in \(chatTitle ?? "one chat")" : "every chat"
        let how = isStdio ? " · runs on the team machine" : auth == "oauth" ? " · signed in" : auth == "bearer" ? " · key" : ""
        return "\(Self.toolCount(tools.count)) · \(scope)\(how)"
    }

    public var unapprovedTools: [ConnectionTool] { tools.filter { !$0.approved } }

    /// "2 tools are new or changed on the server and stay off until you approve: a, b"
    public var reviewText: String {
        "\(needsReview) tool\(needsReview == 1 ? " is" : "s are") new or changed on the server and stay off until you approve: "
            + unapprovedTools.map(\.name).joined(separator: ", ")
    }

    /// The reconnect button: "Sign in", "Restart" or "Refresh".
    public var refreshLabel: String { status == "needs_auth" ? "Sign in" : isStdio ? "Restart" : "Refresh" }
    public var toggleLabel: String { enabled ? "Turn off" : "Turn on" }
    public var removeQuestion: String { "Remove \(name)? Its key or sign-in is deleted." }

    public static func toolCount(_ n: Int) -> String { "\(n) tool\(n == 1 ? "" : "s")" }

    /// The name field as you type: lowercase, and anything outside a-z, 0-9 and _ becomes _ (per UTF-16 unit, as
    /// the web app does it).
    public static func cleanName(_ typed: String) -> String {
        let underscore = UInt16(UInt8(ascii: "_"))
        let units = typed.lowercased().utf16.map { u -> UInt16 in
            let ok = (u >= 0x61 && u <= 0x7A) || (u >= 0x30 && u <= 0x39) || u == underscore
            return ok ? u : underscore
        }
        return String(decoding: units, as: UTF16.self)
    }
}

/// `POST /connections` answers with the new connection and, for a sign-in, where to sign in.
public struct ConnectionAdded: Decodable, Sendable {
    public var connection: Connection
    public var authorizeUrl: String?

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        connection = try c.decode(Connection.self, forKey: .connection)
        let u: String? = c.soft(.authorizeUrl)
        authorizeUrl = u?.isEmpty == true ? nil : u
    }

    enum CodingKeys: String, CodingKey { case connection, authorizeUrl }

    /// The toast after adding: its tools when it connected, why when it didn't, nothing while it waits.
    public var toast: String? {
        let c = connection
        if c.status == "connected" { return "\(c.name): \(c.tools.count) tools" }
        if c.status == "error" { return "Added, but \(c.isStdio ? "it didn't start" : "can't connect"): \(c.lastError ?? "unknown error")" }
        return nil
    }
}

/// `POST /connections/:id/refresh`: connect again and list the tools.
public struct ConnectionRefresh: Decodable, Sendable {
    /// connected | needs_auth | error
    public var status: String
    public var authorizeUrl: String?
    public var connection: Connection?

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        status = c.soft(.status, "error")
        let u: String? = c.soft(.authorizeUrl)
        authorizeUrl = u?.isEmpty == true ? nil : u
        connection = c.soft(.connection)
    }

    enum CodingKeys: String, CodingKey { case status, authorizeUrl, connection }

    /// The toast when there is no sign-in to open.
    public var toast: String { status == "connected" ? "Connected" : "Still can't connect" }
}

// MARK: - Requests

extension BackendClient {
    // Auto review and rules

    public func settingsReview() async throws -> SettingsReview { try await send("GET", "settings/review") }

    @discardableResult
    public func setSettingsReview(on: Bool) async throws -> SettingsReview {
        try await send("PUT", "settings/review", json: ["mode": on ? "on" : "off"])
    }

    public func settingsRules() async throws -> [SettingsRule] { try await send("GET", "rules") }

    /// `POST /rules {kind, action, pattern, note?}`; the server answers 201 with the rule.
    @discardableResult
    public func addSettingsRule(kind: SettingsRuleKind, action: SettingsRuleAction, pattern: String, note: String = "") async throws -> SettingsRule {
        var body: [String: JSONValue] = [
            "kind": .string(kind.rawValue),
            "action": .string(action.rawValue),
            "pattern": .string(pattern.trimmingCharacters(in: .whitespacesAndNewlines)),
        ]
        let n = note.trimmingCharacters(in: .whitespacesAndNewlines)
        if !n.isEmpty { body["note"] = .string(n) }
        return try await send("POST", "rules", json: JSONValue.object(body))
    }

    public func deleteSettingsRule(id: String) async throws { _ = try await send("DELETE", "rules/\(id)") as JSONValue }

    // The Claude plan and web search

    public func providerPlan() async throws -> ProviderPlanStatus { try await send("GET", "settings/plan") }

    /// Try the plan again before its reset time (say, after upgrading it).
    @discardableResult
    public func retryProviderPlan() async throws -> ProviderPlanStatus { try await send("DELETE", "settings/plan/limit") }

    /// Takes a few seconds: the server checks its search and page reader.
    public func settingsWebSearch() async throws -> SettingsWebSearchStatus { try await send("GET", "settings/websearch") }

    // Telegram

    public func telegramSettings() async throws -> TelegramSettings { try await send("GET", "settings/telegram") }

    /// Checks a BotFather token with Telegram, keeps it on the server and hands back a pairing code (none when an
    /// account is already paired).
    @discardableResult
    public func connectTelegram(token: String) async throws -> TelegramSettings {
        try await send("PUT", "settings/telegram", json: ["token": token.trimmingCharacters(in: .whitespacesAndNewlines)])
    }

    /// Forgets the paired Telegram account and hands back a new pairing code.
    @discardableResult
    public func pairTelegramAgain() async throws -> TelegramSettings { try await send("POST", "settings/telegram/unpair", json: [String: String]()) }

    @discardableResult
    public func turnOffTelegram() async throws -> TelegramSettings { try await send("DELETE", "settings/telegram") }

    // Signed-in browsers

    public func settingsWebSessions() async throws -> [SettingsWebSession] { try await send("GET", "auth/sessions") }

    public func signOutWebSession(id: String) async throws { _ = try await send("DELETE", "auth/sessions/\(id)") as JSONValue }

    // Connections

    public func connections() async throws -> [Connection] { try await send("GET", "connections") }

    /// A server at a URL. `token` is the key for `.bearer` (stored encrypted on the server; bots never see it).
    public func addConnection(name: String, url: String, auth: ConnectionAuth, token: String? = nil) async throws -> ConnectionAdded {
        var body: [String: JSONValue] = [
            "name": .string(name),
            "url": .string(url.trimmingCharacters(in: .whitespacesAndNewlines)),
            "auth": .string(auth.rawValue),
        ]
        if auth == .bearer, let t = token?.trimmingCharacters(in: .whitespacesAndNewlines) { body["token"] = .string(t) }
        return try await send("POST", "connections", json: JSONValue.object(body))
    }

    /// A server that runs on a team's machine and talks over stdin/stdout; `chatId` is the team whose machine
    /// starts it (and, at first, the only chat that may use it).
    public func addConnection(name: String, command: String, chatId: String) async throws -> ConnectionAdded {
        let body: JSONValue = ["name": .string(name), "command": .string(command.trimmingCharacters(in: .whitespacesAndNewlines)), "chatId": .string(chatId)]
        return try await send("POST", "connections", json: body)
    }

    @discardableResult
    public func setConnection(id: String, enabled: Bool) async throws -> Connection {
        try await send("PATCH", "connections/\(id)", json: ["enabled": enabled])
    }

    /// Where bots can use it: one chat, or every chat (nil).
    @discardableResult
    public func setConnection(id: String, chatId: String?) async throws -> Connection {
        let body: JSONValue = ["chatId": chatId.map { JSONValue.string($0) } ?? .null]
        return try await send("PATCH", "connections/\(id)", json: body)
    }

    @discardableResult
    public func setConnectionTool(id: String, tool: String, mode: ConnectionToolMode) async throws -> Connection {
        let body: JSONValue = ["modes": .object([tool: .string(mode.rawValue)])]
        return try await send("PATCH", "connections/\(id)", json: body)
    }

    /// Connect again (restart a server on the team machine); the answer may say where to sign in.
    public func refreshConnection(id: String) async throws -> ConnectionRefresh {
        try await send("POST", "connections/\(id)/refresh", json: [String: String]())
    }

    /// Approve the tools as the server describes them now.
    @discardableResult
    public func approveConnectionTools(id: String) async throws -> Connection {
        try await send("POST", "connections/\(id)/approve", json: [String: String]())
    }

    /// Removes it, with its key or sign-in.
    public func removeConnection(id: String) async throws { _ = try await send("DELETE", "connections/\(id)") as JSONValue }
}
