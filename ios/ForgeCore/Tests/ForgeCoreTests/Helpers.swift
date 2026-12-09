import Foundation
@testable import ForgeCore

enum Fixture {
    static func lines(_ name: String) throws -> [String] {
        let url = try XCTUnwrapURL(Bundle.module.url(forResource: name, withExtension: "sse", subdirectory: "Fixtures"))
        return try String(contentsOf: url, encoding: .utf8).components(separatedBy: "\n")
    }

    private static func XCTUnwrapURL(_ url: URL?) throws -> URL {
        guard let url else { throw ToolError("missing fixture") }
        return url
    }
}

/// Builds SSE lines for a scripted reply.
enum SSE {
    static func event(_ json: JSONValue) -> [String] {
        ["event: \(json.type ?? "x")", "data: \(json.jsonString)", ""]
    }

    /// A reply with optional text and tool calls; stop reason follows from the tool calls.
    static func reply(model: String = "claude-sonnet-5-5", text: String = "", tools: [(name: String, input: JSONValue)] = [], stop: String? = nil, cacheRead: Int = 0) -> [String] {
        var out = event(["type": "message_start", "message": ["model": .string(model), "usage": ["input_tokens": 10, "cache_read_input_tokens": .number(Double(cacheRead)), "output_tokens": 1]]])
        var index = 0
        if !text.isEmpty {
            out += event(["type": "content_block_start", "index": .number(Double(index)), "content_block": ["type": "text", "text": ""]])
            out += event(["type": "content_block_delta", "index": .number(Double(index)), "delta": ["type": "text_delta", "text": .string(text)]])
            out += event(["type": "content_block_stop", "index": .number(Double(index))])
            index += 1
        }
        for (n, t) in tools.enumerated() {
            out += event(["type": "content_block_start", "index": .number(Double(index)), "content_block": ["type": "tool_use", "id": .string("toolu_\(index)_\(n)_\(UUID().uuidString.prefix(6))"), "name": .string(t.name), "input": [:]]])
            out += event(["type": "content_block_delta", "index": .number(Double(index)), "delta": ["type": "input_json_delta", "partial_json": .string(t.input.jsonString)]])
            out += event(["type": "content_block_stop", "index": .number(Double(index))])
            index += 1
        }
        out += event(["type": "message_delta", "delta": ["stop_reason": .string(stop ?? (tools.isEmpty ? "end_turn" : "tool_use"))], "usage": ["output_tokens": 5]])
        out += event(["type": "message_stop"])
        return out
    }
}

/// Plays back scripted responses in order and records every request body.
final class FakeTransport: MessageTransport, @unchecked Sendable {
    private let lock = NSLock()
    private var responses: [[String]]
    private(set) var bodies: [JSONValue] = []
    var fallback: (JSONValue) -> [String]

    init(_ responses: [[String]] = [], fallback: @escaping (JSONValue) -> [String] = { _ in SSE.reply(text: "ok") }) {
        self.responses = responses
        self.fallback = fallback
    }

    var requests: [JSONValue] { lock.withLock { bodies } }

    func lines(body: Data) async throws -> AsyncThrowingStream<String, Error> {
        let json = try JSONValue.parse(body)
        let lines: [String] = lock.withLock {
            bodies.append(json)
            return responses.isEmpty ? fallback(json) : responses.removeFirst()
        }
        return AsyncThrowingStream { c in
            for l in lines { c.yield(l) }
            c.finish()
        }
    }
}

final class FakeHost: ToolHost, @unchecked Sendable {
    private let lock = NSLock()
    private(set) var pages: [String: String] = [:]
    private(set) var remembered: [(String, String)] = []

    func savePage(chat: ChatInfo, bot: Bot, title: String, markdown: String) async throws -> String {
        lock.withLock { pages[title] = markdown }
        return "Saved page \"\(title)\"."
    }
    func remember(chat: ChatInfo, bot: Bot, store: String, note: String) async throws -> String {
        lock.withLock { remembered.append((store, note)) }
        return "Saved."
    }
    func loadSkill(name: String) async throws -> (content: String, versionId: String) {
        ("# \(name)\n1. Do it.", "memver_1")
    }
    func proposeSkill(chat: ChatInfo, bot: Bot, name: String, description: String, whenToUse: String, body: String, reason: String) async throws -> String {
        "Proposed; waiting for approval."
    }

    /// Scripted events for each `runCommand`, in order; empty means "exit 0, no output".
    var commandScripts: [[CommandEvent]] = []
    private(set) var commands: [(command: String, timeoutS: Int, background: Bool)] = []
    private(set) var fileCalls: [(String, JSONValue)] = []

    func runCommand(chat: ChatInfo, bot: Bot, command: String, timeoutS: Int, background: Bool) -> AsyncThrowingStream<CommandEvent, Error> {
        let events: [CommandEvent] = lock.withLock {
            commands.append((command, timeoutS, background))
            return commandScripts.isEmpty ? [.finished(CommandResult(exitCode: 0))] : commandScripts.removeFirst()
        }
        return AsyncThrowingStream { c in
            for e in events { c.yield(e) }
            c.finish()
        }
    }

    private(set) var backgroundTasks: [(task: String, deliverable: Bool, onlyMe: Bool)] = []
    func startBackgroundTask(chat: ChatInfo, bot: Bot, task: String, deliverable: Bool, onlyMe: Bool) async throws -> BackgroundTask {
        let n = lock.withLock { backgroundTasks.append((task, deliverable, onlyMe)); return backgroundTasks.count }
        return BackgroundTask(runId: "run_\(n)", status: n > 1 ? "queued" : "running")
    }

    func fileTool(chat: ChatInfo, bot: Bot, name: String, input: JSONValue) async throws -> String {
        lock.withLock { fileCalls.append((name, input)) }
        if input["path"]?.string == "/missing" { throw ToolError("file not found") }
        return "\(name) ok"
    }
}

struct Team {
    let lead = Bot(id: "lead", name: "Lead", emoji: "🧭", role: "Coordinates the team", mode: .build)
    let engineer = Bot(id: "eng", name: "Engineer", emoji: "🛠", role: "Writes code", mode: .fast)
    let critic = Bot(id: "critic", name: "Critic", emoji: "🔍", role: "Finds flaws", mode: .fast)
    var bots: [Bot] { [lead, engineer, critic] }
    var chat: ChatInfo { ChatInfo(id: "c1", title: "Build", botIds: ["lead", "eng", "critic"], leadId: "lead") }
}

extension Orchestrator {
    /// Runs a user message to completion and returns the resulting thread.
    func collect(chat: ChatInfo, bots: [Bot], entries: [ThreadEntry], spoken: Bool = false) async throws -> [ThreadEntry] {
        var out = entries
        for try await ev in respond(chat: chat, bots: bots, entries: entries, digests: [:], spoken: spoken) {
            switch ev {
            case .turnFinished(let e), .added(let e): out.append(e)
            default: break
            }
        }
        return out
    }
}

func userEntry(_ text: String) -> ThreadEntry { ThreadEntry(kind: .user, text: text) }

func botName(_ entry: ThreadEntry, _ team: Team) -> String {
    team.bots.first { $0.id == entry.botId }?.name ?? "?"
}
