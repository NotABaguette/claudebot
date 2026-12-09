import Foundation

/// What happens while a bot's command runs on the team machine.
public enum CommandEvent: Equatable, Sendable {
    case output(String)
    case approvalNeeded(id: String, reason: String)
    case approvalResolved(allowed: Bool)
    case finished(CommandResult)
}

public struct CommandResult: Equatable, Sendable {
    public var exitCode: Int?
    public var timedOut: Bool
    public var output: String
    public var logPath: String?
    public var truncated: Bool
    public var background: Bool
    /// Set when the command never ran (machine access off, or the user said no).
    public var denied: String?

    public init(exitCode: Int? = nil, timedOut: Bool = false, output: String = "", logPath: String? = nil, truncated: Bool = false, background: Bool = false, denied: String? = nil) {
        self.exitCode = exitCode
        self.timedOut = timedOut
        self.output = output
        self.logPath = logPath
        self.truncated = truncated
        self.background = background
        self.denied = denied
    }
}

/// Turns machine results into tool_result text the bots can act on.
public enum MachineFormat {
    /// Long output keeps its head and tail; the middle is in the log on the machine.
    public static let outputLimit = 16_000

    public static func trim(_ s: String, limit: Int = outputLimit, logPath: String?) -> String {
        guard s.count > limit else { return s }
        let head = s.prefix(limit * 3 / 8)
        let tail = s.suffix(limit * 5 / 8)
        let omitted = s.count - head.count - tail.count
        let where_ = logPath.map { " Full output: \($0) (read parts with bash: sed -n, tail, grep)." } ?? ""
        return "\(head)\n\n[… \(omitted) characters omitted.\(where_) …]\n\n\(tail)"
    }

    public static func commandResult(_ r: CommandResult) -> (text: String, isError: Bool) {
        if let why = r.denied { return ("Not run: \(why).", true) }
        if r.background {
            return ("Started in the background. Output goes to \(r.logPath ?? "a log file"); check it with bash (e.g. tail -n 50 \(r.logPath ?? "<log>")) and curl for servers.", false)
        }
        var out = trim(r.output, logPath: r.logPath)
        if r.truncated { out += "\n[streaming stopped after 1 MB; the full log is at \(r.logPath ?? "the log path")]" }
        let status = r.timedOut ? "Timed out (killed). Run long jobs with background=true." : "Exit code \(r.exitCode.map(String.init) ?? "unknown")."
        let body = out.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ? "(no output)" : out
        return ("\(status)\n\(body)", r.timedOut || (r.exitCode ?? 1) != 0)
    }

    /// `cat -n` style, like Claude Code's Read tool, so edits can quote exact lines.
    public static func numbered(_ content: String, startLine: Int, totalLines: Int) -> String {
        let lines = content.split(separator: "\n", omittingEmptySubsequences: false)
        var out = lines.enumerated().map { i, l in
            let n = String(startLine + i)
            return String(repeating: " ", count: max(0, 6 - n.count)) + n + "\t" + l
        }.joined(separator: "\n")
        let last = startLine + lines.count - 1
        if last < totalLines { out += "\n[lines \(startLine)-\(last) of \(totalLines); use offset to read more]" }
        return trim(out, logPath: nil)
    }
}

/// One machine step a bot took, rebuilt from its saved turn (tool_use + tool_result), for the chat's command log.
public struct MachineStep: Equatable, Sendable, Identifiable {
    public var id: String
    public var tool: String // bash | read_file | write_file | edit_file
    public var title: String // "$ npm test", "write src/app.ts"
    public var result: String
    public var isError: Bool

    public static let tools: Set<String> = ["bash", "read_file", "write_file", "edit_file", "start_background_task"]

    public static func steps(in messages: [JSONValue]) -> [MachineStep] {
        var results: [String: (String, Bool)] = [:]
        for m in messages where m["role"]?.string == "user" {
            for b in m["content"]?.array ?? [] where b.type == "tool_result" {
                guard let id = b["tool_use_id"]?.string else { continue }
                let text = b["content"]?.string ?? (b["content"]?.array ?? []).compactMap { $0["text"]?.string }.joined(separator: "\n")
                results[id] = (text, b["is_error"]?.bool ?? false)
            }
        }
        var out: [MachineStep] = []
        for m in messages where m["role"]?.string == "assistant" {
            for b in m["content"]?.array ?? [] where b.type == "tool_use" {
                guard let name = b["name"]?.string, tools.contains(name), let id = b["id"]?.string else { continue }
                let input = b["input"] ?? .object([:])
                let path = input["path"]?.string ?? ""
                let title: String
                switch name {
                case "bash": title = "$ " + (input["command"]?.string ?? "") + (input["background"]?.bool == true ? "  &" : "")
                case "read_file": title = "read \(path)"
                case "write_file": title = "write \(path)"
                case "start_background_task": title = "☁️ background: " + String((input["task"]?.string ?? "").prefix(80))
                default: title = "edit \(path)"
                }
                let r = results[id]
                out.append(MachineStep(id: id, tool: name, title: title, result: r?.0 ?? "", isError: r?.1 ?? false))
            }
        }
        return out
    }
}
