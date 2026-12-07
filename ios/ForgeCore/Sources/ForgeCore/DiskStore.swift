import Foundation

/// App data the user sees: chats, bots, threads and pages. Stored as JSON files, one per chat thread,
/// so saving a busy chat never rewrites everything.
public struct ChatMeta: Codable, Hashable, Identifiable, Sendable {
    public var info: ChatInfo
    public var updatedAt: Date
    public var preview: String
    public var id: String { info.id }
    public init(info: ChatInfo, updatedAt: Date = Date(), preview: String = "") {
        self.info = info
        self.updatedAt = updatedAt
        self.preview = preview
    }
}

public struct AppState: Codable, Sendable {
    public var feedSeq: Int = 0
    public var seenLearning: Set<String> = []
    public init() {}
}

public final class DiskStore: @unchecked Sendable {
    public let root: URL
    private let queue = DispatchQueue(label: "forge.disk", qos: .utility)

    public init(root: URL) {
        self.root = root
        try? FileManager.default.createDirectory(at: root.appendingPathComponent("threads"), withIntermediateDirectories: true)
    }

    public static func appSupport() -> DiskStore {
        let base = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first!
        return DiskStore(root: base.appendingPathComponent("Forge", isDirectory: true))
    }

    static let encoder: JSONEncoder = {
        let e = JSONEncoder()
        e.dateEncodingStrategy = .iso8601
        return e
    }()
    static let decoder: JSONDecoder = {
        let d = JSONDecoder()
        d.dateDecodingStrategy = .iso8601
        return d
    }()

    func url(_ name: String) -> URL { root.appendingPathComponent(name) }
    func threadURL(_ chatId: String) -> URL {
        let safe = chatId.filter { $0.isLetter || $0.isNumber || $0 == "-" || $0 == "_" }
        return root.appendingPathComponent("threads/\(safe).json")
    }

    public func load<T: Decodable>(_ type: T.Type, _ name: String) -> T? {
        guard let data = try? Data(contentsOf: url(name)) else { return nil }
        return try? Self.decoder.decode(T.self, from: data)
    }

    public func thread(_ chatId: String) -> [ThreadEntry] {
        guard let data = try? Data(contentsOf: threadURL(chatId)) else { return [] }
        return (try? Self.decoder.decode([ThreadEntry].self, from: data)) ?? []
    }

    /// Writes happen off the main thread, atomically, in submission order.
    public func save<T: Encodable & Sendable>(_ value: T, _ name: String) {
        let target = url(name)
        queue.async { Self.write(value, to: target) }
    }

    public func saveThread(_ entries: [ThreadEntry], chatId: String) {
        let target = threadURL(chatId)
        queue.async { Self.write(entries, to: target) }
    }

    public func deleteThread(_ chatId: String) {
        let target = threadURL(chatId)
        queue.async { try? FileManager.default.removeItem(at: target) }
    }

    /// Blocks until pending writes are on disk (tests, app backgrounding).
    public func flush() { queue.sync {} }

    private static func write<T: Encodable>(_ value: T, to url: URL) {
        guard let data = try? encoder.encode(value) else { return }
        try? data.write(to: url, options: [.atomic])
    }
}
