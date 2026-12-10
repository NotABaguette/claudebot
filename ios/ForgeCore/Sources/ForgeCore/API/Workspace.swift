import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

// A chat's workspace, as the web app shows it: the team's memory (Memory.tsx), the library of pages the bots
// saved (More.tsx Library) and the team machine's files, terminal and previews (More.tsx Machine).

// MARK: - Memory: GET /chats/:id/memory

/// One of a team's memory folders: what the team shares, what one bot keeps for itself, or what every bot knows
/// about you (server memoryview.ts).
public struct MemoryScope: Decodable, Hashable, Sendable, Identifiable {
    /// "shared", "bot" or "user".
    public var scope: String
    /// The bot, for a bot's own scope.
    public var botId: String?
    public var title: String
    public var about: String
    public var files: [MemoryFileInfo]

    public var id: String { scope + (botId ?? "") }
    public var isShared: Bool { scope == "shared" }
    public var isUser: Bool { scope == "user" }

    /// The folder name the bots use for this scope in their memory tool.
    public var folder: String { scope == "shared" ? "shared/" : scope == "user" ? "user/" : "mine/" }

    /// What an empty scope says.
    public var emptyText: String {
        switch scope {
        case "shared": "Nothing written down yet. The team fills this in as it works: a plan, findings, decisions."
        case "user": "Nothing yet. Bots note your preferences here as they learn them."
        default: "Nothing yet."
        }
    }

    /// Whether a file is shown as the team's working agreement.
    public func isWorkingAgreement(_ file: MemoryFileInfo) -> Bool { file.isCharter && !isUser }

    public init(scope: String, botId: String? = nil, title: String, about: String = "", files: [MemoryFileInfo] = []) {
        self.scope = scope; self.botId = botId; self.title = title; self.about = about; self.files = files
    }

    enum CodingKeys: String, CodingKey { case scope, botId, title, about, files }
    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        scope = c.soft(.scope, "user")
        botId = c.soft(.botId)
        title = c.soft(.title, "")
        about = c.soft(.about, "")
        files = c.soft(.files, [])
    }
}

/// A file in a memory scope: its path ("/plan.md") and size.
public struct MemoryFileInfo: Decodable, Hashable, Sendable, Identifiable {
    public var path: String
    public var bytes: Int

    public var id: String { path }
    /// The path without its leading "/".
    public var name: String { MemoryFileInfo.name(path) }
    /// The team's working agreement.
    public var isCharter: Bool { path == MemoryFileInfo.charter }
    /// "812 B", "1.3 KB".
    public var sizeLabel: String { MemoryFileInfo.sizeLabel(bytes) }

    public static let charter = "/charter.md"

    /// The path without its leading "/" (the web app's `path.slice(1)`).
    public static func name(_ path: String) -> String { path.hasPrefix("/") ? String(path.dropFirst()) : path }

    /// "N B" under 1024, otherwise KB with one decimal (rounded like JavaScript's `toFixed(1)`).
    public static func sizeLabel(_ bytes: Int) -> String {
        if bytes < 1024 { return "\(bytes) B" }
        let tenths = (Double(bytes) / 1024 * 10).rounded()
        return String(format: "%.1f KB", tenths / 10)
    }

    public init(path: String, bytes: Int) { self.path = path; self.bytes = bytes }

    enum CodingKeys: String, CodingKey { case path, bytes }
    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        path = c.soft(.path, "")
        bytes = c.soft(.bytes, 0)
    }
}

/// GET /chats/:id/memory → `{scopes}`.
public struct MemoryOverview: Decodable, Hashable, Sendable {
    public var scopes: [MemoryScope]
    /// The chat has a team (a shared scope), not a single bot.
    public var isTeam: Bool { scopes.contains { $0.isShared } }

    enum CodingKeys: String, CodingKey { case scopes }
    public init(scopes: [MemoryScope]) { self.scopes = scopes }
    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        scopes = c.soft(.scopes, [])
    }
}

/// GET /chats/:id/memory/file → `{path, content}`.
public struct MemoryFileContent: Decodable, Hashable, Sendable {
    public var path: String
    public var content: String

    enum CodingKeys: String, CodingKey { case path, content }
    public init(path: String, content: String) { self.path = path; self.content = content }
    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        path = c.soft(.path, "")
        content = c.soft(.content, "")
    }
}

/// PUT /chats/:id/memory/file → `{status, reason}`. Saved when the status is "applied".
public struct MemorySaveResult: Decodable, Hashable, Sendable {
    public var status: String
    public var reason: String?
    public var applied: Bool { status == "applied" }

    enum CodingKeys: String, CodingKey { case status, reason }
    public init(status: String, reason: String? = nil) { self.status = status; self.reason = reason }
    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        status = c.soft(.status, "")
        reason = c.soft(.reason)
    }
}

/// Why a memory file wasn't saved, in the web app's words.
public struct MemoryEditError: Error, LocalizedError, Equatable, Sendable {
    public var message: String
    public init(_ message: String) { self.message = message }
    public var errorDescription: String? { message }
}

public enum MemoryEdit {
    /// The path of a new file from the name typed: "/" and the name, leading slashes dropped.
    public static func newPath(_ name: String) -> String {
        "/" + String(name.trimmingCharacters(in: .whitespacesAndNewlines).drop { $0 == "/" })
    }

    /// Checks a file before it is saved, as the web app does.
    public static func check(path: String, content: String) throws {
        if path.count < 2 { throw MemoryEditError("Give the file a name, like plan.md") }
        if content.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty { throw MemoryEditError("The file is empty") }
    }

    /// A save the server didn't apply.
    public static func check(_ result: MemorySaveResult) throws {
        if !result.applied { throw MemoryEditError(result.reason ?? "Not saved") }
    }
}

// MARK: - Library: GET /chats/:id/pages

/// A page in a chat's library: GET /chats/:id/pages → `[{title, updated_at}]`, newest first.
public struct LibraryPageInfo: Decodable, Hashable, Sendable, Identifiable {
    public var title: String
    public var updatedAt: String
    public var id: String { title }

    enum CodingKeys: String, CodingKey { case title, updatedAt }
    public init(title: String, updatedAt: String) { self.title = title; self.updatedAt = updatedAt }
    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        title = c.soft(.title, "")
        updatedAt = c.soft(.updatedAt, "")
    }
}

/// GET /chats/:id/pages/:title → `{title, markdown}`.
public struct LibraryPage: Decodable, Hashable, Sendable {
    public var title: String
    public var markdown: String

    enum CodingKeys: String, CodingKey { case title, markdown }
    public init(title: String, markdown: String) { self.title = title; self.markdown = markdown }
    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        title = c.soft(.title, "")
        markdown = c.soft(.markdown, "")
    }
}

// MARK: - Machine: files, previews, terminal

/// An entry of a folder on the team machine: POST /chats/:id/machine/files/list → `{entries: [{name, type, size}]}`.
public struct MachineEntry: Decodable, Hashable, Sendable, Identifiable {
    public var name: String
    /// "dir", "file" or "link".
    public var type: String
    public var size: Int?

    public var id: String { name }
    public var isDir: Bool { type == "dir" }
    /// "N B" or "N KB" (rounded) for files; nil for folders and links.
    public var sizeLabel: String? {
        guard type == "file", let size else { return nil }
        return size < 1024 ? "\(size) B" : "\(Int((Double(size) / 1024).rounded())) KB"
    }

    enum CodingKeys: String, CodingKey { case name, type, size }
    public init(name: String, type: String, size: Int? = nil) { self.name = name; self.type = type; self.size = size }
    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        name = c.soft(.name, "")
        type = c.soft(.type, "file")
        size = c.soft(.size)
    }
}

/// POST /chats/:id/machine/files/list → `{entries}`.
public struct MachineFolder: Decodable, Hashable, Sendable {
    public var entries: [MachineEntry]

    enum CodingKeys: String, CodingKey { case entries }
    public init(entries: [MachineEntry]) { self.entries = entries }
    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        entries = c.soft(.entries, [])
    }
}

/// POST /chats/:id/machine/files/read → `{content, totalLines, startLine}`.
public struct MachineFileText: Decodable, Hashable, Sendable {
    public var content: String?
    public var text: String?
    public var totalLines: Int?
    public var startLine: Int?
    /// The whole answer, shown when it has no text.
    public var raw: JSONValue

    /// What the file sheet shows: the content, or the answer as JSON.
    public var display: String {
        if let content { return content }
        if let text { return text }
        let e = JSONEncoder()
        e.outputFormatting = [.prettyPrinted, .sortedKeys, .withoutEscapingSlashes]
        return (try? e.encode(raw)).map { String(decoding: $0, as: UTF8.self) } ?? raw.jsonString
    }

    public init(from decoder: Decoder) throws {
        raw = (try? JSONValue(from: decoder)) ?? .null
        content = raw["content"]?.string
        text = raw["text"]?.string
        totalLines = raw["totalLines"]?.int
        startLine = raw["startLine"]?.int
    }
}

/// Paths on the team machine, as the Files view moves through them.
public enum MachinePath {
    /// Where the Files view starts.
    public static let workspace = "/workspace"

    /// The parent folder, or "/".
    public static func up(_ path: String) -> String {
        let parent = path.components(separatedBy: "/").dropLast().joined(separator: "/")
        return parent.isEmpty ? "/" : parent
    }

    /// A child of a folder ("/" + "etc" is "/etc").
    public static func child(_ path: String, _ name: String) -> String {
        let joined = "\(path)/\(name)"
        guard let r = joined.range(of: "//") else { return joined }
        return joined.replacingCharacters(in: r, with: "/")
    }

    /// The last part of a path, for a file sheet's title.
    public static func fileName(_ path: String) -> String { path.components(separatedBy: "/").last ?? path }
}

/// The team terminal's WebSocket frames (GET /chats/:id/machine/terminal): binary frames are output; text frames are
/// JSON, `{type: "error", message}`, or raw output.
public enum MachineTerminal {
    /// A text frame from the server.
    public enum Incoming: Equatable, Sendable {
        /// Shown as the status line.
        case error(String)
        /// Written to the terminal.
        case output(String)
        /// JSON the terminal doesn't use.
        case ignored
    }

    public static func incoming(_ text: String) -> Incoming {
        guard let v = try? JSONValue.parse(text) else { return .output(text) }
        if v["type"]?.string == "error" { return .error(v["message"]?.string ?? "error") }
        return .ignored
    }

    /// Keys typed: `{"type":"input","data":"…"}`.
    public static func input(_ keys: String) -> String {
        struct Frame: Encodable { var type = "input"; var data: String }
        return encode(Frame(data: keys))
    }

    /// The terminal's size changed: `{"type":"resize","cols":…,"rows":…}`.
    public static func resize(cols: Int, rows: Int) -> String {
        struct Frame: Encodable { var type = "resize"; var cols: Int; var rows: Int }
        return encode(Frame(cols: cols, rows: rows))
    }

    /// The status line once the socket closed: "Closed: <reason>" or "Disconnected".
    public static func closed(reason: String?) -> String {
        guard let reason, !reason.isEmpty else { return "Disconnected" }
        return "Closed: \(reason)"
    }

    public static let connecting = "Connecting"

    private static func encode<T: Encodable>(_ frame: T) -> String {
        let e = JSONEncoder()
        e.outputFormatting = [.withoutEscapingSlashes]
        return (try? e.encode(frame)).map { String(decoding: $0, as: UTF8.self) } ?? "{}"
    }
}

// MARK: - Client

extension BackendClient {
    // MARK: memory

    /// What a team keeps between conversations: the shared scope (teams only), each bot's own, and yours.
    public func memory(chatId: String) async throws -> MemoryOverview {
        try await send("GET", "chats/\(chatId)/memory")
    }

    /// One memory file's text.
    public func memoryFile(chatId: String, scope: MemoryScope, path: String) async throws -> MemoryFileContent {
        try await workspaceFetch(memoryFileRequest("GET", chatId: chatId, scope: scope, path: path))
    }

    /// Writes or corrects a memory file; it can be undone in Learning. Throws unless the server applied it.
    @discardableResult
    public func saveMemoryFile(chatId: String, scope: MemoryScope, path: String, content: String) async throws -> MemorySaveResult {
        struct Body: Encodable { var scope: String; var botId: String?; var path: String; var content: String }
        let r: MemorySaveResult = try await send("PUT", "chats/\(chatId)/memory/file", json: Body(scope: scope.scope, botId: scope.botId, path: path, content: content))
        try MemoryEdit.check(r)
        return r
    }

    /// Removes a memory file; it can be brought back from Learning.
    public func deleteMemoryFile(chatId: String, scope: MemoryScope, path: String) async throws {
        let _: JSONValue = try await workspaceFetch(memoryFileRequest("DELETE", chatId: chatId, scope: scope, path: path))
    }

    /// `/chats/:id/memory/file?scope=…&bot=…&path=…`.
    func memoryFileRequest(_ method: String, chatId: String, scope: MemoryScope, path: String) -> URLRequest {
        var r = request(method, "chats/\(chatId)/memory/file", query: ["scope": scope.scope, "bot": scope.botId, "path": path])
        // the server reads the query with URLSearchParams, where a bare "+" is a space
        if let url = r.url, var c = URLComponents(url: url, resolvingAgainstBaseURL: false), let q = c.percentEncodedQuery, q.contains("+") {
            c.percentEncodedQuery = q.replacingOccurrences(of: "+", with: "%2B")
            r.url = c.url
        }
        return r
    }

    // MARK: library

    /// The pages the bots saved for a chat, newest first.
    public func libraryPages(chatId: String) async throws -> [LibraryPageInfo] {
        try await send("GET", "chats/\(chatId)/pages")
    }

    /// One page, by its title.
    public func libraryPage(chatId: String, title: String) async throws -> LibraryPage {
        try await workspaceFetch(libraryPageRequest(chatId: chatId, title: title))
    }

    /// `/chats/:id/pages/<title>`, the title encoded as one path segment (a "/" in it too).
    func libraryPageRequest(chatId: String, title: String) -> URLRequest {
        var r = request("GET", "chats/\(chatId)/pages")
        if let base = r.url?.absoluteString, let url = URL(string: base + "/" + Self.workspaceSegment(title)) { r.url = url }
        return r
    }

    /// A path segment with everything but unreserved ASCII percent-encoded (JavaScript's encodeURIComponent, less `!'()*`).
    static func workspaceSegment(_ s: String) -> String {
        var allowed = CharacterSet()
        allowed.insert(charactersIn: "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")
        return s.addingPercentEncoding(withAllowedCharacters: allowed) ?? s
    }

    // MARK: machine

    /// A folder on the team machine (under /workspace or /mnt/memory).
    public func machineList(chatId: String, path: String) async throws -> [MachineEntry] {
        let r: MachineFolder = try await send("POST", "chats/\(chatId)/machine/files/list", json: ["path": path])
        return r.entries
    }

    /// The first lines of a file on the team machine.
    public func machineRead(chatId: String, path: String, limit: Int = 2000) async throws -> MachineFileText {
        try await send("POST", "chats/\(chatId)/machine/files/read", json: ["path": JSONValue.string(path), "limit": .number(Double(limit))])
    }

    // MARK: plumbing

    func workspaceFetch<T: Decodable>(_ request: URLRequest) async throws -> T {
        let (data, resp) = try await session.data(for: request)
        try Self.check(data, resp)
        return try Self.decoder.decode(T.self, from: data)
    }
}
