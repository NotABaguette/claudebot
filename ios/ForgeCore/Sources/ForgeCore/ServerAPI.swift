import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

// The server's chat engine, as the web app uses it: bots and chats live on the server, a message is sent with
// POST /chats/:id/messages, and what happens is read from the chat's event stream.

extension BackendClient {
    // MARK: generic calls (for screens with their own record types)

    /// Any route, decoded as `T`.
    public func call<T: Decodable>(_ method: String, _ path: String, query: [String: String?] = [:], json: (any Encodable)? = nil, as: T.Type = T.self) async throws -> T {
        try await send(method, path, query: query, json: json)
    }

    /// Any route whose answer isn't needed.
    public func call(_ method: String, _ path: String, query: [String: String?] = [:], json: (any Encodable)? = nil) async throws {
        let body = try json.map { try Self.encoder.encode($0) }
        let (data, resp) = try await session.data(for: request(method, path, query: query, body: body))
        try Self.check(data, resp)
    }

    /// Any route, as raw JSON.
    public func callJSON(_ method: String, _ path: String, query: [String: String?] = [:], json: (any Encodable)? = nil) async throws -> JSONValue {
        let body = try json.map { try Self.encoder.encode($0) }
        let (data, resp) = try await session.data(for: request(method, path, query: query, body: body))
        try Self.check(data, resp)
        return data.isEmpty ? .null : (try? JSONValue.parse(data)) ?? .string(String(decoding: data, as: UTF8.self))
    }

    /// A route that answers with plain text (a file, a page).
    public func callText(_ path: String, query: [String: String?] = [:]) async throws -> String {
        let (data, resp) = try await session.data(for: request("GET", path, query: query))
        try Self.check(data, resp)
        return String(decoding: data, as: UTF8.self)
    }

    /// The bytes of a route (an attachment, an export).
    public func callData(_ path: String, query: [String: String?] = [:]) async throws -> (Data, String?) {
        let (data, resp) = try await session.data(for: request("GET", path, query: query))
        try Self.check(data, resp)
        return (data, (resp as? HTTPURLResponse)?.value(forHTTPHeaderField: "Content-Type"))
    }

    // MARK: who you are

    /// Checks the token: `{kind: "bearer" | "session"}`.
    public func me() async throws -> JSONValue { try await callJSON("GET", "auth/me") }

    // MARK: bots

    public func bots() async throws -> [Bot] { try await send("GET", "bots") }
    @discardableResult public func saveBot(_ bot: JSONValue, id: String) async throws -> JSONValue { try await callJSON("PUT", "bots/\(id)", json: bot) }
    /// Refused (409) while a chat still has the bot.
    public func deleteBot(id: String) async throws { try await call("DELETE", "bots/\(id)") }

    // MARK: chats

    /// Every chat, newest first, with its last message and whether a reply is running.
    public func chats() async throws -> [Chat] { try await send("GET", "chats") }
    public func chat(id: String) async throws -> Chat { try await send("GET", "chats/\(id)") }
    /// Creates or changes a chat. Fields left out keep their value on the server.
    @discardableResult public func saveChat(id: String, _ fields: JSONValue) async throws -> JSONValue { try await callJSON("PUT", "chats/\(id)", json: fields) }
    /// The chat, its thread, pages, schedules and triggers.
    public func deleteChat(id: String) async throws { try await call("DELETE", "chats/\(id)") }

    // MARK: the thread

    public func thread(chatId: String, limit: Int = 60, before: Int? = nil) async throws -> ThreadPage {
        try await send("GET", "chats/\(chatId)/thread", query: ["limit": String(limit), "before": before.map(String.init)])
    }

    /// Sends your message. The same `clientId` sent twice is one message.
    @discardableResult public func sendMessage(chatId: String, clientId: String, text: String, attachments: [OutgoingAttachment]) async throws -> SentMessage {
        struct Body: Encodable { var clientId: String; var text: String; var attachments: [OutgoingAttachment] }
        return try await send("POST", "chats/\(chatId)/messages", json: Body(clientId: clientId, text: text, attachments: attachments))
    }

    /// Without `text`: the bots answer again. With it: your message is edited and sent again (what came after it is
    /// taken out). 409 while a reply is running.
    public func redo(chatId: String, entryId: String, text: String? = nil) async throws {
        struct Body: Encodable { var clientId: String; var text: String }
        if let text { try await call("POST", "chats/\(chatId)/entries/\(entryId)/redo", json: Body(clientId: Format.clientId(), text: text)) } else { try await call("POST", "chats/\(chatId)/entries/\(entryId)/redo", json: [String: String]()) }
    }

    /// Stops the reply that is running.
    public func stopChat(chatId: String) async throws { try await call("POST", "chats/\(chatId)/stop", json: [String: String]()) }
    /// The bots forget the conversation; their memory and skills stay.
    public func clearChat(chatId: String) async throws { try await call("POST", "chats/\(chatId)/clear", json: [String: String]()) }
    /// YOLO mode: nothing in this chat waits for approval.
    @discardableResult public func setYolo(chatId: String, on: Bool) async throws -> Bool {
        try await callJSON("POST", "chats/\(chatId)/yolo", json: ["on": on])["yolo"]?.bool ?? on
    }

    /// One of a message's attachments; it needs the app token, so it is fetched, not linked.
    public func attachment(chatId: String, entryId: String, index: Int) async throws -> (Data, String?) {
        try await callData("chats/\(chatId)/entries/\(entryId)/attachments/\(index)")
    }

    // MARK: open work

    public func todos(chatId: String, all: Bool = false) async throws -> [Todo] {
        try await send("GET", "chats/\(chatId)/todos", query: ["all": all ? "1" : nil])
    }
    public func addTodo(chatId: String, title: String) async throws { try await call("POST", "chats/\(chatId)/todos", json: ["title": title]) }
    /// The task board: put a worker on a queued task, or move a task to another stage (the human's own rules apply).
    public func startTask(chatId: String, n: Int) async throws { try await call("POST", "chats/\(chatId)/tasks/\(n)/start") }
    public func setTaskStage(chatId: String, n: Int, stage: String) async throws {
        try await call("PATCH", "chats/\(chatId)/tasks/\(n)", json: ["stage": stage])
    }
    public func setTodo(chatId: String, n: Int, status: String, note: String) async throws {
        try await call("PATCH", "chats/\(chatId)/todos/\(n)", json: ["status": status, "note": note])
    }

    // MARK: live events

    /// A stream of server-sent events, resumed after `lastEventId`. It ends when the server closes it; reconnect then.
    public func eventStream(_ path: String, after lastEventId: String? = nil) -> AsyncThrowingStream<SSEParser.Message, Error> {
        var req = request("GET", path, query: ["after": lastEventId])
        req.setValue("text/event-stream", forHTTPHeaderField: "Accept")
        if let lastEventId { req.setValue(lastEventId, forHTTPHeaderField: "Last-Event-ID") }
        req.timeoutInterval = 24 * 3600
        let transport = URLSessionTransport(client: self)
        return AsyncThrowingStream { c in
            let task = Task {
                do {
                    var parser = SSEParser()
                    for try await line in try await transport.lines(for: req) {
                        if let m = parser.message(line) { c.yield(m) }
                    }
                    if let m = parser.finish() { c.yield(SSEParser.Message(id: parser.lastEventId, event: m.event, data: m.data)) }
                    c.finish()
                } catch {
                    c.finish(throwing: error)
                }
            }
            c.onTermination = { _ in task.cancel() }
        }
    }

    /// One chat's events: GET /chats/:id/events.
    public func chatEvents(chatId: String, after: String?) -> AsyncThrowingStream<SSEParser.Message, Error> { eventStream("chats/\(chatId)/events", after: after) }
    /// Every chat's events, each with its `chatId`, and feed items: GET /events.
    public func allEvents(after: String?) -> AsyncThrowingStream<SSEParser.Message, Error> { eventStream("events", after: after) }
}

extension SSEParser.Message {
    /// The event, decoded; a named `resync` (a reader too slow to keep up) is one too.
    public var hubEvent: HubEvent? {
        if event == "resync" { return .resync }
        guard let v = try? JSONValue.parse(Data(data.utf8)) else { return nil }
        return HubEvent(json: v)
    }
    /// The chat an event of the all-chats stream is about.
    public var chatId: String? { (try? JSONValue.parse(Data(data.utf8)))?["chatId"]?.string }
}
