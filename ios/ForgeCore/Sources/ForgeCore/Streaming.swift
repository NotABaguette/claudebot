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

/// What the UI cares about while a reply streams.
public enum StreamUpdate: Equatable, Sendable {
    case started(model: String)
    case textDelta(String)
    case thinkingDelta(String)
    case toolStarted(name: String)
    case searching(query: String)
    case modelSwitched(from: String, to: String)
    /// Machine tools (emitted by the orchestrator, not the API stream).
    case commandStarted(String)
    case commandOutput(String)
    case approvalNeeded(id: String, command: String, reason: String)
    case approvalResolved(id: String, allowed: Bool)
    case commandFinished(exitCode: Int?)
}

public struct StreamError: Error, Equatable, Sendable, LocalizedError {
    public var type: String
    public var message: String
    public init(type: String, message: String) { self.type = type; self.message = message }
    public var errorDescription: String? { message }
}

/// Builds the final assistant message from stream events, keeping every block exactly as the API
/// sent it (thinking + signature, server tool blocks, citations, fallback markers).
public struct MessageAccumulator {
    public private(set) var model = ""
    public private(set) var blocks: [Int: JSONValue] = [:]
    private var partialJSON: [Int: String] = [:]
    private var textParts: [Int: String] = [:]
    private var thinkingParts: [Int: String] = [:]
    private var signatures: [Int: String] = [:]
    private var citations: [Int: [JSONValue]] = [:]
    public private(set) var stopReason: String?
    public private(set) var usage: [String: JSONValue] = [:]
    public private(set) var done = false

    public init() {}

    /// Apply one SSE event. Returns UI updates; throws on a stream error event.
    public mutating func apply(data: String) throws -> [StreamUpdate] {
        guard let e = try? JSONValue.parse(data), let type = e.type else { return [] }
        switch type {
        case "message_start":
            model = e["message"]?["model"]?.string ?? ""
            mergeUsage(e["message"]?["usage"])
            return [.started(model: model)]
        case "content_block_start":
            guard let i = e["index"]?.int, let block = e["content_block"] else { return [] }
            blocks[i] = block
            switch block.type {
            case "tool_use", "server_tool_use":
                partialJSON[i] = ""
                let name = block["name"]?.string ?? "tool"
                return [.toolStarted(name: name)]
            case "fallback":
                let from = block["from"]?["model"]?.string ?? ""
                let to = block["to"]?["model"]?.string ?? ""
                return [.modelSwitched(from: from, to: to)]
            default:
                return []
            }
        case "content_block_delta":
            guard let i = e["index"]?.int, let d = e["delta"] else { return [] }
            switch d.type {
            case "text_delta":
                let t = d["text"]?.string ?? ""
                textParts[i, default: ""] += t
                return [.textDelta(t)]
            case "thinking_delta":
                let t = d["thinking"]?.string ?? ""
                thinkingParts[i, default: ""] += t
                return [.thinkingDelta(t)]
            case "signature_delta":
                signatures[i, default: ""] += d["signature"]?.string ?? ""
            case "input_json_delta":
                partialJSON[i, default: ""] += d["partial_json"]?.string ?? ""
            case "citations_delta":
                if let c = d["citation"] { citations[i, default: []].append(c) }
            default:
                break
            }
            return []
        case "content_block_stop":
            guard let i = e["index"]?.int, var block = blocks[i] else { return [] }
            var updates: [StreamUpdate] = []
            switch block.type {
            case "text":
                block = block.setting("text", .string((block["text"]?.string ?? "") + (textParts[i] ?? "")))
                if let c = citations[i], !c.isEmpty { block = block.setting("citations", .array((block["citations"]?.array ?? []) + c)) }
            case "thinking":
                block = block.setting("thinking", .string((block["thinking"]?.string ?? "") + (thinkingParts[i] ?? "")))
                if let s = signatures[i] { block = block.setting("signature", .string((block["signature"]?.string ?? "") + s)) }
            case "tool_use", "server_tool_use":
                let raw = partialJSON[i] ?? ""
                let input = raw.isEmpty ? (block["input"] ?? [:]) : ((try? JSONValue.parse(raw)) ?? .object(["__invalid_json": .string(raw)]))
                block = block.setting("input", input)
                if block.type == "server_tool_use", let q = input["query"]?.string { updates.append(.searching(query: q)) }
            default:
                break
            }
            blocks[i] = block
            return updates
        case "message_delta":
            if let s = e["delta"]?["stop_reason"]?.string { stopReason = s }
            mergeUsage(e["usage"])
            return []
        case "message_stop":
            done = true
            return []
        case "error":
            throw StreamError(type: e["error"]?["type"]?.string ?? "error", message: e["error"]?["message"]?.string ?? "stream error")
        default:
            return []
        }
    }

    private mutating func mergeUsage(_ u: JSONValue?) {
        guard let o = u?.object else { return }
        for (k, v) in o where v != .null { usage[k] = v }
    }

    /// The finished content, in order, prepared to be sent back on the next request.
    public var content: [JSONValue] {
        Self.sanitizedForEcho(blocks.keys.sorted().compactMap { blocks[$0] })
    }

    public var message: JSONValue { ["role": "assistant", "content": .array(content)] }

    public var thinkingSummary: String {
        blocks.keys.sorted().compactMap { i in blocks[i]?.type == "thinking" ? blocks[i]?["thinking"]?.string : nil }.joined(separator: "\n")
    }

    public var toolUses: [JSONValue] { content.filter { $0.type == "tool_use" } }

    /// After a mid-output model fallback, blocks before the last `fallback` marker that belong to the
    /// model that declined (thinking, tool calls, unpaired server-tool calls) must not be echoed back.
    /// The fallback block itself stays where it was.
    public static func sanitizedForEcho(_ blocks: [JSONValue]) -> [JSONValue] {
        guard let last = blocks.lastIndex(where: { $0.type == "fallback" }) else { return blocks }
        let known: Set<String> = ["text", "server_tool_use", "web_search_tool_result", "web_fetch_tool_result", "fallback"]
        let resultIds = Set(blocks[..<last].compactMap { b -> String? in
            guard let t = b.type, t.hasSuffix("_tool_result") else { return nil }
            return b["tool_use_id"]?.string
        })
        var out: [JSONValue] = []
        for (i, b) in blocks.enumerated() {
            if i >= last { out.append(b); continue }
            guard let t = b.type, known.contains(t) else { continue }
            if t == "server_tool_use", let id = b["id"]?.string, !resultIds.contains(id) { continue }
            out.append(b)
        }
        return out
    }

    public var inputTokens: Int { usage["input_tokens"]?.int ?? 0 }
    public var outputTokens: Int { usage["output_tokens"]?.int ?? 0 }
    public var cacheReadTokens: Int { usage["cache_read_input_tokens"]?.int ?? 0 }
}

/// Anything that can stream the SSE lines of a /v1/messages request (URLSession in the app, fixtures in tests).
public protocol MessageTransport: Sendable {
    func lines(body: Data) async throws -> AsyncThrowingStream<String, Error>
}
