import Foundation

/// Server-sent events from POST /v1/messages (stream: true), parsed line by line.
public struct SSEParser {
    private var event: String?
    private var data: [String] = []
    /// The last `id:` seen; it carries over to later events, as in EventSource.
    public private(set) var lastEventId: String?

    public init() {}

    /// One event with its id, for streams that are resumed with Last-Event-ID.
    public struct Message: Equatable, Sendable {
        public var id: String?
        public var event: String?
        public var data: String
    }

    /// Like `feed`, with the event's id.
    public mutating func message(_ rawLine: String) -> Message? {
        feed(rawLine).map { Message(id: lastEventId, event: $0.event, data: $0.data) }
    }

    /// Feed one line (without the newline). Returns a complete event when a blank line ends one.
    public mutating func feed(_ rawLine: String) -> (event: String?, data: String)? {
        let line = rawLine.hasSuffix("\r") ? String(rawLine.dropLast()) : rawLine
        if line.isEmpty {
            defer { event = nil; data = [] }
            return data.isEmpty ? nil : (event, data.joined(separator: "\n"))
        }
        if line.hasPrefix(":") { return nil } // comment / keep-alive
        let (field, value) = Self.split(line)
        switch field {
        case "event": event = value
        case "data": data.append(value)
        case "id": if !value.contains("\u{0}") { lastEventId = value }
        default: break
        }
        return nil
    }

    /// Flush at end of stream.
    public mutating func finish() -> (event: String?, data: String)? {
        feed("")
    }

    private static func split(_ line: String) -> (String, String) {
        guard let i = line.firstIndex(of: ":") else { return (line, "") }
        var v = line[line.index(after: i)...]
        if v.hasPrefix(" ") { v = v.dropFirst() }
        return (String(line[..<i]), String(v))
    }
}
