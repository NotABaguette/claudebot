import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

public struct BackendConfig: Codable, Hashable, Sendable {
    public var baseURL: URL
    public var token: String
    public init(baseURL: URL, token: String) { self.baseURL = baseURL; self.token = token }

    /// Pairing string shown by the setup script / QR code: `forge://pair?url=<worker>&token=<APP_TOKEN>`.
    public static func fromPairing(_ text: String) -> BackendConfig? {
        guard let comps = URLComponents(string: text.trimmingCharacters(in: .whitespacesAndNewlines)),
              comps.scheme == "forge", comps.host == "pair",
              let u = comps.queryItems?.first(where: { $0.name == "url" })?.value, let url = URL(string: u),
              url.scheme == "https" || url.host == "localhost" || url.host == "127.0.0.1",
              let token = comps.queryItems?.first(where: { $0.name == "token" })?.value, token.count >= 24
        else { return nil }
        return BackendConfig(baseURL: url, token: token)
    }
}

public struct BackendError: Error, LocalizedError, Equatable, Sendable {
    public var status: Int
    public var message: String
    /// True when the error came from the Claude API through the proxy, not from the backend itself.
    public var upstream: Bool
    public init(status: Int, message: String, upstream: Bool = false) { self.status = status; self.message = message; self.upstream = upstream }
    public var errorDescription: String? {
        switch status {
        case 401 where upstream: return "Claude rejected the backend's API key. Check the ANTHROPIC_API_KEY secret."
        case 401: return "The backend rejected the app token. Pair again in Settings."
        case 400 where upstream: return "Claude couldn't process that request: \(message)"
        case 429: return "Rate limited. Try again in a moment."
        case 529: return "Claude is overloaded right now. Try again in a moment."
        default: return message
        }
    }
}

// MARK: - DTOs

public struct FeedRow: Decodable, Sendable, Identifiable {
    public var seq: Int
    public var chatId: String?
    public var kind: String
    public var data: JSONValue
    public var at: String
    public var id: Int { seq }
}

public struct RunItem: Decodable, Sendable, Identifiable, Hashable {
    public var id: String
    public var kind: String // message | handoff | activity | approval | status | loop
    public var bot: String?
    public var to: String?
    public var text: String?
    public var status: String?
    public var toolUseId: String?
    public var at: String?
    /// Loop mode items only.
    public var loop: LoopInfo?
}

public struct RunRow: Decodable, Sendable, Identifiable, Hashable {
    public var id: String
    public var chatId: String
    public var kind: String
    public var status: String
    public var title: String?
    public var createdAt: String
    public var finishedAt: String?
}

public struct RoutineRow: Decodable, Sendable, Identifiable, Hashable {
    public var id: String
    public var chatId: String
    public var botId: String?
    public var name: String
    public var cron: String
    public var timezone: String
    public var prompt: String
    public var paused: Int
    public var isPaused: Bool { paused != 0 }
    /// A one-off time (ISO); the routine is removed after it fires.
    public var runAt: String?
    /// "user", "agent" (a bot scheduled it for itself), "heartbeat" or "goal".
    public var createdBy: String?
    public var continueThread: Int?
    public var upcoming: [String]?
    public var lastRunId: String?
    public var madeByBot: Bool { createdBy == "agent" }
}

public struct LearningRow: Decodable, Sendable, Identifiable, Hashable {
    public var id: String
    public var botId: String?
    public var chatId: String?
    public var source: String
    public var kind: String
    public var action: String
    public var store: String
    public var path: String
    public var content: String?
    public var prevContent: String?
    public var reason: String?
    public var status: String
    public var createdAt: String
}

public struct Health: Decodable, Sendable {
    public var ok: Bool
    public var apiKey: Bool
    public var push: Bool
    public var selfHosted: Bool?
    /// Where model calls go (older servers don't say: Claude).
    public var provider: ProviderInfo?
    /// Claude Code on the team machines uses your Claude subscription.
    public var subscription: Bool?
    /// The kill switch is on: background work is stopped until you resume it.
    public var halted: Bool?
    /// Model spend against the caps.
    public var spend: SpendStatus?
    /// The machine runtime as the server reports it, e.g. `{runtime: "docker", ok: true, teams: 2, running: 1}`.
    public var machine: JSONValue?

    public var machineSummary: String {
        guard let m = machine else { return "Unknown" }
        guard m["ok"]?.bool == true else { return "Not working: \(m["error"]?.string ?? "check the server")" }
        switch m["runtime"]?.string {
        case "docker":
            let teams = m["teams"]?.int ?? 0, running = m["running"]?.int ?? 0
            return "Docker \(m["docker"]?.string ?? ""), \(running) of \(teams) team machines running"
        case "local": return "Local folders (no container isolation)"
        default: return m["runtime"]?.string ?? "Unknown"
        }
    }
}

/// A risky step waiting for the user's Allow/Deny (from chat commands or cloud runs).
public struct ApprovalRow: Decodable, Sendable, Identifiable, Hashable {
    public var id: String
    public var chatId: String
    public var runId: String?
    public var botId: String?
    public var tool: String
    public var command: String
    public var reason: String
    public var status: String // pending | allowed | denied | expired
    public var createdAt: String
    public var decidedAt: String?
    public var isPending: Bool { status == "pending" }
}

public struct DirEntry: Decodable, Sendable, Hashable {
    public var name: String
    public var type: String // file | dir | link
    public var size: Int
}

// MARK: - Client

public final class BackendClient: @unchecked Sendable {
    public let config: BackendConfig
    let session: URLSession

    public init(config: BackendConfig, session: URLSession? = nil) {
        self.config = config
        if let session {
            self.session = session
        } else {
            let c = URLSessionConfiguration.default
            c.timeoutIntervalForRequest = 300
            c.httpMaximumConnectionsPerHost = 6
            c.requestCachePolicy = .reloadIgnoringLocalCacheData
            self.session = URLSession(configuration: c)
        }
    }

    static let decoder: JSONDecoder = {
        let d = JSONDecoder()
        d.keyDecodingStrategy = .convertFromSnakeCase
        return d
    }()

    static let encoder: JSONEncoder = {
        let e = JSONEncoder()
        e.outputFormatting = [.sortedKeys, .withoutEscapingSlashes]
        return e
    }()

    public func request(_ method: String, _ path: String, query: [String: String?] = [:], body: Data? = nil) -> URLRequest {
        var comps = URLComponents(url: config.baseURL.appendingPathComponent(path), resolvingAgainstBaseURL: false)!
        let items = query.compactMap { k, v in v.map { URLQueryItem(name: k, value: $0) } }.sorted { $0.name < $1.name }
        if !items.isEmpty { comps.queryItems = items }
        var r = URLRequest(url: comps.url!)
        r.httpMethod = method
        r.setValue("Bearer \(config.token)", forHTTPHeaderField: "Authorization")
        if let body {
            r.httpBody = body
            r.setValue("application/json", forHTTPHeaderField: "Content-Type")
        }
        return r
    }

    static func check(_ data: Data, _ response: URLResponse) throws {
        guard let http = response as? HTTPURLResponse else { return }
        guard (200..<300).contains(http.statusCode) else {
            let body = try? JSONValue.parse(data)
            let msg = body?["error"]?.string ?? HTTPURLResponse.localizedString(forStatusCode: http.statusCode)
            throw BackendError(status: http.statusCode, message: msg, upstream: body?["upstream"]?.bool ?? false)
        }
    }

    func send<T: Decodable>(_ method: String, _ path: String, query: [String: String?] = [:], json: (any Encodable)? = nil, as: T.Type = T.self) async throws -> T {
        let body = try json.map { try Self.encoder.encode($0) }
        let (data, resp) = try await session.data(for: request(method, path, query: query, body: body))
        try Self.check(data, resp)
        return try Self.decoder.decode(T.self, from: data)
    }

    // MARK: setup & sync
    public func health() async throws -> Health { try await send("GET", "health") }
    @discardableResult public func syncBot(_ bot: Bot) async throws -> JSONValue { try await send("PUT", "bots/\(bot.id)", json: bot) }
    @discardableResult public func syncChat(_ chat: ChatInfo) async throws -> JSONValue { try await send("PUT", "chats/\(chat.id)", json: chat) }
    public func registerDevice(token: String) async throws { _ = try await send("POST", "devices", json: ["token": token]) as JSONValue }
    /// Sends the Claude API key to the server once. The server checks it with Claude and keeps it only in its config file.
    public func setApiKey(_ key: String) async throws {
        _ = try await send("PUT", "settings/api-key", json: ["key": key.trimmingCharacters(in: .whitespacesAndNewlines)]) as JSONValue
    }

    // MARK: cloud runs
    public func startRun(chatId: String, botId: String?, prompt: String, deliverable: Bool = false, budgetUsd: Double? = nil) async throws -> String {
        var body: [String: JSONValue] = ["chatId": .string(chatId), "prompt": .string(prompt), "deliverable": .bool(deliverable)]
        if let botId { body["botId"] = .string(botId) }
        if let budgetUsd { body["budgetUsd"] = .number(budgetUsd) }
        let r: JSONValue = try await send("POST", "runs", json: JSONValue.object(body))
        guard let id = r["runId"]?.string else { throw BackendError(status: 500, message: "no run id") }
        return id
    }
    public func runs(chatId: String?) async throws -> [RunRow] { try await send("GET", "runs", query: ["chat": chatId]) }
    public func reply(runId: String, text: String) async throws { _ = try await send("POST", "runs/\(runId)/reply", json: ["text": text]) as JSONValue }
    public func confirm(runId: String, toolUseId: String, allow: Bool) async throws {
        _ = try await send("POST", "runs/\(runId)/confirm", json: ["toolUseId": JSONValue.string(toolUseId), "allow": .bool(allow)]) as JSONValue
    }
    public func stop(runId: String) async throws { _ = try await send("POST", "runs/\(runId)/stop") as JSONValue }

    /// Live events of a cloud run (catch-up first, then live, until it settles).
    public func streamRun(runId: String) -> AsyncThrowingStream<RunItem, Error> {
        let transport = URLSessionTransport(client: self)
        let req = request("GET", "runs/\(runId)/stream")
        return AsyncThrowingStream { c in
            let task = Task {
                do {
                    var parser = SSEParser()
                    for try await line in try await transport.lines(for: req) {
                        if let ev = parser.feed(line), let item = try? Self.decoder.decode(RunItem.self, from: Data(ev.data.utf8)) {
                            c.yield(item)
                        }
                    }
                    c.finish()
                } catch {
                    c.finish(throwing: error)
                }
            }
            c.onTermination = { _ in task.cancel() }
        }
    }

    // MARK: team machine
    /// Runs a command on the team's machine. Events: output, approval, approval_result, denied, exit, error.
    public func execStream(chatId: String, botId: String?, command: String, timeoutS: Int, background: Bool) -> AsyncThrowingStream<JSONValue, Error> {
        var body: [String: JSONValue] = ["command": .string(command), "timeoutS": .number(Double(timeoutS)), "background": .bool(background)]
        if let botId { body["botId"] = .string(botId) }
        let req = request("POST", "chats/\(chatId)/machine/exec", body: try? Self.encoder.encode(JSONValue.object(body)))
        return sseJSON(req)
    }
    public func fileOp(chatId: String, op: String, body: [String: JSONValue]) async throws -> JSONValue {
        try await send("POST", "chats/\(chatId)/machine/files/\(op)", json: JSONValue.object(body))
    }
    public func machineStatus() async throws -> JSONValue { try await send("GET", "machine") }
    public func resetMachine(chatId: String) async throws { _ = try await send("POST", "chats/\(chatId)/machine/reset") as JSONValue }
    /// A signed link Safari can open (valid 12 hours) to a server running on the team machine.
    public func preview(chatId: String, port: Int) async throws -> URL {
        let r: JSONValue = try await send("POST", "chats/\(chatId)/machine/preview", json: ["port": port])
        guard let s = r["url"]?.string, let u = URL(string: s) else { throw BackendError(status: 500, message: "no preview url") }
        return u
    }
    /// WebSocket request for the team terminal (tmux, survives reconnects). Binary frames are keystrokes; send JSON `{type:"resize",cols,rows}`.
    public func terminalRequest(chatId: String, cols: Int, rows: Int) -> URLRequest {
        var r = request("GET", "chats/\(chatId)/machine/terminal", query: ["cols": String(cols), "rows": String(rows)])
        if var c = URLComponents(url: r.url!, resolvingAgainstBaseURL: false) {
            c.scheme = c.scheme == "http" ? "ws" : "wss"
            r.url = c.url
        }
        r.timeoutInterval = 30
        return r
    }

    // MARK: approvals
    public func approvals(status: String? = "pending") async throws -> [ApprovalRow] { try await send("GET", "approvals", query: ["status": status]) }
    @discardableResult public func approve(id: String, allow: Bool) async throws -> ApprovalRow { try await send("POST", "approvals/\(id)", json: ["allow": allow]) }
    /// New and decided approvals as they happen. Keep it open while the app is in the foreground.
    public func approvalsStream() -> AsyncThrowingStream<ApprovalRow, Error> {
        let inner = sseJSON(request("GET", "approvals/stream"))
        return AsyncThrowingStream { c in
            let task = Task {
                do {
                    for try await v in inner {
                        if let row = try? Self.decoder.decode(ApprovalRow.self, from: Self.encoder.encode(v)) { c.yield(row) }
                    }
                    c.finish()
                } catch { c.finish(throwing: error) }
            }
            c.onTermination = { _ in task.cancel() }
        }
    }

    func sseJSON(_ req: URLRequest) -> AsyncThrowingStream<JSONValue, Error> {
        let transport = URLSessionTransport(client: self)
        return AsyncThrowingStream { c in
            let task = Task {
                do {
                    var parser = SSEParser()
                    for try await line in try await transport.lines(for: req) {
                        if let ev = parser.feed(line), let v = try? JSONValue.parse(Data(ev.data.utf8)) { c.yield(v) }
                    }
                    c.finish()
                } catch {
                    c.finish(throwing: error)
                }
            }
            c.onTermination = { _ in task.cancel() }
        }
    }

    // MARK: routines
    public func routines() async throws -> [RoutineRow] { try await send("GET", "routines") }
    public func createRoutine(chatId: String, botId: String?, name: String, cron: String, timezone: String, prompt: String) async throws -> JSONValue {
        var body: [String: JSONValue] = ["chatId": .string(chatId), "name": .string(name), "cron": .string(cron), "timezone": .string(timezone), "prompt": .string(prompt)]
        if let botId { body["botId"] = .string(botId) }
        return try await send("POST", "routines", json: JSONValue.object(body))
    }
    public func setRoutine(id: String, paused: Bool) async throws { _ = try await send("PATCH", "routines/\(id)", json: ["paused": paused]) as JSONValue }
    public func runRoutine(id: String) async throws { _ = try await send("POST", "routines/\(id)/run") as JSONValue }
    public func deleteRoutine(id: String) async throws { _ = try await send("DELETE", "routines/\(id)") as JSONValue }

    // MARK: feed
    public func feed(since: Int) async throws -> [FeedRow] { try await send("GET", "feed", query: ["since": String(since)]) }

    // MARK: brain & learning
    public func digest(botId: String?, chatId: String?) async throws -> Digest { try await send("GET", "brain/digest", query: ["bot": botId, "chat": chatId]) }
    public func skill(name: String) async throws -> (content: String, versionId: String) {
        let r: JSONValue = try await send("GET", "skills/\(name)")
        return (r["content"]?.string ?? "", r["versionId"]?.string ?? "")
    }
    public func remember(botId: String, chatId: String, store: String, note: String) async throws -> LearningRow {
        try await send("POST", "brain/ops", json: ["op": "remember", "botId": botId, "chatId": chatId, "store": store, "note": note])
    }
    public func proposeSkill(botId: String, chatId: String, name: String, description: String, whenToUse: String, body: String, reason: String) async throws -> LearningRow {
        try await send("POST", "brain/ops", json: ["op": "propose_skill", "botId": botId, "chatId": chatId, "name": name, "description": description, "whenToUse": whenToUse, "body": body, "reason": reason])
    }
    public func skillUses(messageId: String, uses: [SkillUse]) async throws {
        _ = try await send("POST", "skill-uses", json: ["messageId": JSONValue.string(messageId), "uses": .array(uses.map { ["skill": .string($0.skill), "versionId": .string($0.versionId)] })]) as JSONValue
    }
    public func feedback(messageId: String, chatId: String, botId: String?, rating: Int, correction: String? = nil) async throws {
        var body: [String: JSONValue] = ["messageId": .string(messageId), "chatId": .string(chatId), "rating": .number(Double(rating))]
        if let botId { body["botId"] = .string(botId) }
        if let correction, !correction.isEmpty { body["correction"] = .string(correction) }
        _ = try await send("POST", "feedback", json: JSONValue.object(body)) as JSONValue
    }
    public func retro(chatId: String, transcript: String, signals: String) async throws {
        _ = try await send("POST", "retro", json: ["chatId": chatId, "transcript": transcript, "signals": signals]) as JSONValue
    }
    public func learning(status: String? = nil) async throws -> [LearningRow] { try await send("GET", "learning", query: ["status": status]) }
    @discardableResult public func learningAction(id: String, action: String) async throws -> JSONValue {
        try await send("POST", "learning/\(id)/\(action)")
    }
}

/// Streams `/v1/messages` through the backend. One shared session, so the HTTP/2 connection stays warm.
public struct URLSessionTransport: MessageTransport {
    let client: BackendClient
    public init(client: BackendClient) { self.client = client }

    public func lines(body: Data) async throws -> AsyncThrowingStream<String, Error> {
        try await lines(for: client.request("POST", "v1/messages", body: body))
    }

    func lines(for request: URLRequest) async throws -> AsyncThrowingStream<String, Error> {
        #if canImport(FoundationNetworking)
        // Linux Foundation has no byte streaming; fine for tests and tools, the app runs on Apple platforms.
        let (data, resp) = try await client.session.data(for: request)
        try BackendClient.check(data, resp)
        let all = String(decoding: data, as: UTF8.self).components(separatedBy: "\n")
        return AsyncThrowingStream { c in
            for l in all { c.yield(l) }
            c.finish()
        }
        #else
        let (bytes, resp) = try await client.session.bytes(for: request)
        if let http = resp as? HTTPURLResponse, !(200..<300).contains(http.statusCode) {
            var data = Data()
            for try await b in bytes { data.append(b); if data.count > 64_000 { break } }
            try BackendClient.check(data, resp)
        }
        return AsyncThrowingStream { c in
            let task = Task {
                do {
                    // `bytes.lines` drops empty lines, which SSE needs as event separators; split by hand.
                    var buf = Data()
                    for try await b in bytes {
                        if b == 0x0A {
                            c.yield(String(decoding: buf, as: UTF8.self))
                            buf.removeAll(keepingCapacity: true)
                        } else {
                            buf.append(b)
                        }
                    }
                    if !buf.isEmpty { c.yield(String(decoding: buf, as: UTF8.self)) }
                    c.yield("")
                    c.finish()
                } catch {
                    c.finish(throwing: error)
                }
            }
            c.onTermination = { _ in task.cancel() }
        }
        #endif
    }
}

/// Client tools backed by the server (memory, skills, the team machine) and the app (pages).
public final class BackendToolHost: ToolHost, @unchecked Sendable {
    let client: BackendClient
    let pageSink: @Sendable (_ chatId: String, _ botId: String, _ title: String, _ markdown: String) async -> Void

    public init(client: BackendClient, pageSink: @escaping @Sendable (String, String, String, String) async -> Void) {
        self.client = client
        self.pageSink = pageSink
    }

    public func savePage(chat: ChatInfo, bot: Bot, title: String, markdown: String) async throws -> String {
        let t = title.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !t.isEmpty else { throw ToolError("title is empty") }
        await pageSink(chat.id, bot.id, t, markdown)
        return "Saved page \"\(t)\" to the Library."
    }

    public func remember(chat: ChatInfo, bot: Bot, store: String, note: String) async throws -> String {
        let row = try await client.remember(botId: bot.id, chatId: chat.id, store: store, note: note)
        return Self.describe(row, applied: "Saved to memory.")
    }

    public func loadSkill(name: String) async throws -> (content: String, versionId: String) {
        do { return try await client.skill(name: name) } catch let e as BackendError where e.status == 404 {
            throw ToolError("No skill named \(name). Check the skills index.")
        }
    }

    public func startBackgroundTask(chat: ChatInfo, bot: Bot, task: String, deliverable: Bool, onlyMe: Bool) async throws -> BackgroundTask {
        let r: JSONValue
        var body: [String: JSONValue] = ["chatId": .string(chat.id), "prompt": .string(task), "deliverable": .bool(deliverable)]
        if onlyMe || !chat.isGroup { body["botId"] = .string(bot.id) }
        do {
            r = try await client.send("POST", "runs", json: JSONValue.object(body))
        } catch let e as BackendError {
            throw ToolError("Couldn't start the background run: \(e.message)")
        }
        guard let id = r["runId"]?.string else { throw ToolError("the server didn't return a run id") }
        return BackgroundTask(runId: id, status: r["status"]?.string ?? "running")
    }

    public func proposeSkill(chat: ChatInfo, bot: Bot, name: String, description: String, whenToUse: String, body: String, reason: String) async throws -> String {
        let row = try await client.proposeSkill(botId: bot.id, chatId: chat.id, name: name, description: description, whenToUse: whenToUse, body: body, reason: reason)
        return Self.describe(row, applied: "Skill saved to the library.")
    }

    public func runCommand(chat: ChatInfo, bot: Bot, command: String, timeoutS: Int, background: Bool) -> AsyncThrowingStream<CommandEvent, Error> {
        let events = client.execStream(chatId: chat.id, botId: bot.id, command: command, timeoutS: timeoutS, background: background)
        return AsyncThrowingStream { c in
            let task = Task {
                var output = ""
                var finished = false
                do {
                    for try await e in events {
                        switch e["type"]?.string {
                        case "output":
                            let s = e["data"]?.string ?? ""
                            if output.count < 2_000_000 { output += s }
                            c.yield(.output(s))
                        case "approval":
                            c.yield(.approvalNeeded(id: e["id"]?.string ?? "", reason: e["reason"]?.string ?? "risky command"))
                        case "approval_result":
                            c.yield(.approvalResolved(allowed: e["allow"]?.bool ?? false))
                        case "denied":
                            finished = true
                            c.yield(.finished(CommandResult(denied: e["reason"]?.string ?? "denied")))
                        case "exit":
                            finished = true
                            c.yield(.finished(CommandResult(exitCode: e["code"]?.int, timedOut: e["timedOut"]?.bool ?? false, output: output, logPath: e["logPath"]?.string, truncated: e["truncated"]?.bool ?? false, background: e["background"]?.bool ?? false)))
                        case "error":
                            throw ToolError(e["message"]?.string ?? "the machine failed to run the command")
                        default: break
                        }
                    }
                    if !finished { throw ToolError("the connection to the machine closed before the command finished") }
                    c.finish()
                } catch {
                    c.finish(throwing: error)
                }
            }
            c.onTermination = { _ in task.cancel() }
        }
    }

    public func fileTool(chat: ChatInfo, bot: Bot, name: String, input: JSONValue) async throws -> String {
        let path = input["path"]?.string ?? ""
        guard !path.isEmpty else { throw ToolError("path is required") }
        var body: [String: JSONValue] = ["path": .string(path), "botId": .string(bot.id)]
        do {
            switch name {
            case "read_file":
                if let o = input["offset"]?.int { body["offset"] = .number(Double(o)) }
                if let l = input["limit"]?.int { body["limit"] = .number(Double(l)) }
                let r = try await client.fileOp(chatId: chat.id, op: "read", body: body)
                return MachineFormat.numbered(r["content"]?.string ?? "", startLine: r["startLine"]?.int ?? 1, totalLines: r["totalLines"]?.int ?? 0)
            case "write_file":
                body["content"] = .string(input["content"]?.string ?? "")
                let r = try await client.fileOp(chatId: chat.id, op: "write", body: body)
                return "\(r["created"]?.bool == true ? "Created" : "Overwrote") \(path) (\(r["bytes"]?.int ?? 0) bytes)."
            case "edit_file":
                body["old"] = .string(input["old"]?.string ?? "")
                body["new"] = .string(input["new"]?.string ?? "")
                let r = try await client.fileOp(chatId: chat.id, op: "edit", body: body)
                let n = r["replacements"]?.int ?? 0
                return "Edited \(path) (\(n) replacement\(n == 1 ? "" : "s"))."
            default:
                throw ToolError("unknown file tool \(name)")
            }
        } catch let e as BackendError where e.status == 400 || e.status == 403 || e.status == 404 {
            throw ToolError(e.message)
        }
    }

    static func describe(_ row: LearningRow, applied: String) -> String {
        switch row.status {
        case "applied": return applied
        case "pending": return "Proposed; it applies once the user approves it in the Learning feed."
        case "rejected": return "Not saved: \(row.reason ?? "rejected by guardrails")."
        default: return "Status: \(row.status)."
        }
    }
}
