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
    public var kind: String // message | handoff | activity | approval | status
    public var bot: String?
    public var to: String?
    public var text: String?
    public var status: String?
    public var toolUseId: String?
    public var at: String?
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
    public var webhooks: Bool
    public var push: Bool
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

/// Client tools backed by the Worker (memory, skills) and the app (pages).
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

    public func proposeSkill(chat: ChatInfo, bot: Bot, name: String, description: String, whenToUse: String, body: String, reason: String) async throws -> String {
        let row = try await client.proposeSkill(botId: bot.id, chatId: chat.id, name: name, description: description, whenToUse: whenToUse, body: body, reason: reason)
        return Self.describe(row, applied: "Skill saved to the library.")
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
