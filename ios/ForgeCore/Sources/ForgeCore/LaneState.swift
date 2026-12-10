import Foundation

// One chat as the app shows it, built from the server's thread and its live events: the same reducer as the web
// app's (server/web/src/lane/store.ts), so both show a chat the same way. Pure: the screen's controller does the
// network work the reducer asks for (`LaneEffect`).

public struct LiveStep: Hashable, Sendable {
    public var label: String
    /// The tool's name, for a tool step.
    public var tool: String?
    public var command: Bool
    public var output: String?
    public var exit: Int?
    public var running: Bool
    public init(label: String, tool: String? = nil, command: Bool = false, output: String? = nil, exit: Int? = nil, running: Bool = false) {
        self.label = label; self.tool = tool; self.command = command; self.output = output; self.exit = exit; self.running = running
    }
}

public enum ApprovalState: String, Hashable, Sendable { case pending, allowed, denied, error }

public struct LiveApproval: Hashable, Sendable, Identifiable {
    public var id: String
    public var command: String
    public var reason: String
    public var state: ApprovalState
    public var error: String?
    public init(id: String, command: String, reason: String, state: ApprovalState = .pending, error: String? = nil) {
        self.id = id; self.command = command; self.reason = reason; self.state = state; self.error = error
    }
}

/// A row that isn't one of the thread's entries: a notice, an error, a live message from a background run.
public struct SystemInfo: Hashable, Sendable {
    public enum Tone: String, Hashable, Sendable { case info, error, cloud }
    public var tone: Tone
    public var title: String?
    public var runId: String?
    public var approval: LiveApproval?
    public init(tone: Tone, title: String? = nil, runId: String? = nil, approval: LiveApproval? = nil) {
        self.tone = tone; self.title = title; self.runId = runId; self.approval = approval
    }
}

public struct LaneItem: Hashable, Sendable, Identifiable {
    public var key: String
    public var entry: Entry
    public var bot: BotTag?
    /// Still streaming.
    public var live = false
    /// A turn that may end in silence: kept out of sight until it says something.
    public var quiet = false
    /// "thinking", "running a command", "waiting for your approval".
    public var status: String?
    public var steps: [LiveStep] = []
    public var approvals: [LiveApproval] = []
    /// Your message, on its way.
    public var pending = false
    /// Your message, not sent: why.
    public var failed: String?
    public var system: SystemInfo?
    public var stopped = false
    public var id: String { key }

    public init(entry: Entry, bot: BotTag? = nil) { key = entry.id; self.entry = entry; self.bot = bot }

    /// A finished bot reply with nothing to show.
    public var isEmptyReply: Bool {
        entry.kind == "bot" && system == nil && entry.text.isEmpty && steps.isEmpty && (entry.steps ?? []).isEmpty && approvals.isEmpty && entry.ask == nil
    }
    /// Shown in the thread: a quiet teammate takes no room until it speaks, and an empty reply none at all.
    public var isVisible: Bool {
        if quiet && live && entry.text.isEmpty && steps.isEmpty && approvals.isEmpty { return false }
        if !live && isEmptyReply { return false }
        return true
    }
    /// Counts for retry and "answer again": a message or reply that really is in the thread.
    public var isReal: Bool { system == nil && !pending && failed == nil && !isEmptyReply }

    /// The steps to show: the live ones while there are any, else the saved ones.
    public var shownSteps: [LiveStep] {
        if !steps.isEmpty { return steps }
        return (entry.steps ?? []).map { s in
            s.label.hasPrefix("$") ? LiveStep(label: s.label, command: true, exit: s.exit) : LiveStep(label: ToolLabels.label(s.label), tool: s.label, exit: s.exit)
        }
    }
}

public enum LaneConnection: String, Hashable, Sendable { case connecting, live, reconnecting }

/// What the reducer needs the controller to do.
public enum LaneEffect: Equatable, Sendable {
    /// Load the newest page of the thread.
    case loadThread
}

public struct LaneState: Sendable {
    public var items: [LaneItem] = []
    public var loaded = false
    public var hasMore = false
    public var running: String?
    public var queued = 0
    public var connection: LaneConnection = .connecting
    public var error: String?

    /// Command output kept per step, as on the web.
    public static let maxOutput = 64_000

    public init() {}

    public var busy: Bool { running != nil || queued > 0 || items.contains { $0.live } }
    public var visibleItems: [LaneItem] { items.filter(\.isVisible) }

    // MARK: loading

    /// The newest page of the thread replaces what was loaded; messages on their way, failed ones and notices stay.
    public mutating func loaded(_ page: ThreadPage) {
        let ids = Set(page.entries.map(\.id))
        let kept = items.filter { !ids.contains($0.key) && ($0.live || $0.pending || $0.failed != nil || $0.system != nil) }
        items = page.entries.map { LaneItem(entry: $0) } + kept
        loaded = true
        hasMore = page.hasMore
        running = page.status.running
        queued = page.status.queued.count
        error = nil
    }

    public mutating func loadFailed(_ message: String) {
        error = message
        loaded = true
    }

    /// Where to load older entries from (the first entry with a sequence number).
    public var oldestSeq: Int? { items.first(where: { $0.entry.seq != nil })?.entry.seq }

    public mutating func prepend(_ page: ThreadPage) {
        let have = Set(items.map(\.key))
        items = page.entries.filter { !have.contains($0.id) }.map { LaneItem(entry: $0) } + items
        hasMore = page.hasMore
    }

    /// Start again from the server: only your unsent messages stay.
    public mutating func resync() -> [LaneEffect] {
        items = items.filter { $0.pending || $0.failed != nil }
        return [.loadThread]
    }

    // MARK: events

    /// Applies one event of the chat's stream. `eventId` (the stream's id for it) keeps notes from a replayed event from doubling.
    public mutating func apply(_ ev: HubEvent, eventId: String? = nil, now: Date = Date()) -> [LaneEffect] {
        switch ev {
        case .hello(_, let status):
            connection = .live
            running = status?.running
            queued = status?.queued.count ?? 0
            return loaded ? [] : [.loadThread]
        case .resync:
            return resync()
        case .queued(_, let user, _, _):
            upsert(user) { $0.pending = false; $0.failed = nil }
            queued += 1
        case .started(let turnId, let wake):
            running = turnId
            if !wake { queued = max(0, queued - 1) }
        case .added(let entry):
            upsert(entry)
        case .lane(_, let event):
            applyLane(event)
        case .done(let turnId, let added, let aborted, let error, _):
            items.removeAll { $0.live && $0.quiet && $0.entry.text.isEmpty && $0.steps.isEmpty && $0.approvals.isEmpty }
            for i in items.indices where items[i].live {
                items[i].live = false
                items[i].status = nil
                items[i].stopped = aborted
                for s in items[i].steps.indices { items[i].steps[s].running = false }
            }
            for e in added {
                if e.isSilent { items.removeAll { $0.key == e.id }; continue }
                if let i = index(e.id) { items[i].entry = e } else { items.append(LaneItem(entry: e)) }
            }
            if let error {
                var item = LaneItem(entry: Entry(id: "err-\(turnId)", kind: "note", text: error, at: Self.iso(now)))
                item.system = SystemInfo(tone: .error)
                if index(item.key) == nil { items.append(item) }
            }
            if running == turnId { running = nil }
        case .feed(let kind, let data):
            applyFeed(kind, data, eventId: eventId, now: now)
        case .cleared:
            items = []
        case .rewound:
            return resync()
        case .deleted:
            items = []
            error = "This chat was deleted."
        case .unknown:
            break
        }
        return []
    }

    mutating func applyLane(_ ev: LaneEvent) {
        switch ev {
        case .turnStarted(let entry, let bot, let quiet):
            var item = LaneItem(entry: entry, bot: bot)
            item.live = true
            item.status = "thinking"
            item.quiet = quiet
            if let i = index(entry.id) { items[i] = item } else { items.append(item) }
        case .text(let id, let text):
            update(id) { $0.entry.text += text; $0.status = nil }
        case .command(let id, let command):
            update(id) {
                $0.status = "running a command"
                let first = command.split(separator: "\n", omittingEmptySubsequences: false).first.map(String.init) ?? command
                $0.steps.append(LiveStep(label: "$ \(first)", command: true, output: "", running: true))
            }
        case .commandOutput(let id, let data):
            update(id) {
                guard let last = $0.steps.indices.last, $0.steps[last].command, ($0.steps[last].output ?? "").count < Self.maxOutput else { return }
                $0.steps[last].output = ($0.steps[last].output ?? "") + data
            }
        case .commandDone(let id, let exitCode):
            update(id) {
                if let last = $0.steps.lastIndex(where: \.command) {
                    $0.steps[last].exit = exitCode
                    $0.steps[last].running = false
                }
                $0.status = nil
            }
        case .approval(let id, let approvalId, let command, let reason):
            update(id) {
                $0.status = "waiting for your approval"
                $0.approvals = $0.approvals.filter { $0.id != approvalId } + [LiveApproval(id: approvalId, command: command, reason: reason)]
            }
        case .tool(let id, let name):
            if name == "bash" { return } // its command shows as a step of its own
            update(id) { $0.steps.append(LiveStep(label: ToolLabels.label(name), tool: name)) }
        case .turnFinished(let entry, let bot):
            if entry.isSilent { items.removeAll { $0.key == entry.id }; return }
            update(entry.id) {
                $0.entry = entry
                $0.bot = bot
                $0.live = false
                $0.status = nil
                for s in $0.steps.indices { $0.steps[s].running = false }
            }
        case .added(let entry):
            if let runId = entry.runId, let report = entry.report {
                let head = String(report.trimmingCharacters(in: .whitespacesAndNewlines).prefix(300))
                items.removeAll { $0.system?.tone == .cloud && $0.system?.runId == runId && String($0.entry.text.trimmingCharacters(in: .whitespacesAndNewlines).prefix(300)) == head }
            }
            upsert(entry)
        case .unknown:
            break
        }
    }

    mutating func applyFeed(_ kind: String, _ d: JSONValue, eventId: String?, now: Date) {
        let key = "feed-\(kind)-\(d["id"]?.string ?? "")-\(d["runId"]?.string ?? "")-\(eventId ?? Self.iso(now))"
        func note(_ text: String, _ system: SystemInfo, bot: String? = nil) {
            guard index(key) == nil else { return }
            var item = LaneItem(entry: Entry(id: key, kind: "note", text: text, runId: d["runId"]?.string, at: Self.iso(now)))
            item.system = system
            if let bot { item.bot = BotTag(id: "", name: bot, emoji: "☁️") }
            items.append(item)
        }
        switch kind {
        case "message":
            if let text = d["text"]?.string { note(text, SystemInfo(tone: .cloud, runId: d["runId"]?.string), bot: d["bot"]?.string) }
        case "box_approval":
            guard d["status"]?.string == "pending", let id = d["id"]?.string else { return }
            if items.contains(where: { $0.approvals.contains { $0.id == id } || $0.system?.approval?.id == id }) { return }
            let who = d["bot"]?.string ?? "A bot"
            let what = d["tool"]?.string == "bash" ? "run" : "change"
            let approval = LiveApproval(id: id, command: d["command"]?.string ?? "", reason: d["reason"]?.string ?? "")
            note("\(who) wants to \(what) this", SystemInfo(tone: .info, approval: approval))
        case "notice":
            let title = d["title"]?.string, body = d["body"]?.string
            if let title { note(body.map { "\(title)\n\($0)" } ?? title, SystemInfo(tone: .info)) } else if let text = d["text"]?.string { note(text, SystemInfo(tone: .info)) }
        case "loop":
            guard let loop = d["loop"], let phase = loop["phase"]?.string, phase != "start" else { return }
            let n = loop["n"]?.int ?? 0, max = loop["maxLoops"]?.int ?? 0
            let text = phase == "plan" ? "Loop plan ready" : loop["achieved"]?.bool == true ? "Goal achieved after loop \(n)" : "Loop \(n)/\(max) reviewed"
            note(text, SystemInfo(tone: .info, runId: d["runId"]?.string))
        default:
            break // "status" and the rest: the thread has them, or the screens refresh from the all-chats stream
        }
    }

    // MARK: your actions

    /// Your message, shown at once while it is sent. Its id is the one the server gives it (`web-<clientId>`),
    /// so the `queued` event confirms this very item.
    public mutating func sending(clientId: String, text: String, attachments: [OutgoingAttachment], now: Date = Date()) -> String {
        let id = "web-\(clientId)"
        let shown = attachments.map { PublicAttachment(type: $0.kind.rawValue, mediaType: $0.mediaType, name: $0.name, bytes: $0.data.count) }
        var item = LaneItem(entry: Entry(id: id, kind: "user", text: text, at: Self.iso(now), attachments: shown.isEmpty ? nil : shown))
        item.pending = true
        if index(id) == nil { items.append(item) }
        return id
    }

    public mutating func sendFailed(_ id: String, _ message: String) {
        update(id) { $0.pending = false; $0.failed = message }
    }

    public mutating func dismiss(_ key: String) { items.removeAll { $0.key == key } }

    /// An approval was decided (here or elsewhere): every card for it follows.
    public mutating func setApproval(_ id: String, _ state: ApprovalState, error: String? = nil) {
        for i in items.indices {
            for a in items[i].approvals.indices where items[i].approvals[a].id == id {
                items[i].approvals[a].state = state
                items[i].approvals[a].error = error
            }
            if items[i].system?.approval?.id == id {
                items[i].system?.approval?.state = state
                items[i].system?.approval?.error = error
            }
        }
    }

    // MARK: retry, edit, answer again

    /// What the reply and message controls of the item at `i` (in `visibleItems`) may offer.
    public struct Control: Equatable, Sendable {
        public var busy: Bool
        /// The newest reply, answering your newest message: "Answer again" is offered.
        public var latest: Bool
        public var lastUserId: String?
        /// How many messages and replies follow it (an edit takes them out).
        public var after: Int
        /// Its ask_user answers can be tapped.
        public var answerable: Bool
    }

    public func controls(_ shown: [LaneItem]) -> [Control] {
        let busy = running != nil || queued > 0 || shown.contains { $0.live }
        let lastUser = shown.lastIndex { $0.isReal && $0.entry.kind == "user" }
        let lastBot = shown.lastIndex { $0.isReal && $0.entry.kind == "bot" }
        var after = Array(repeating: 0, count: shown.count)
        var n = 0
        for i in stride(from: shown.count - 1, through: 0, by: -1) {
            after[i] = n
            if shown[i].isReal { n += 1 }
        }
        return shown.indices.map { i in
            let isLastBot = i == lastBot && (lastBot ?? -1) > (lastUser ?? -1)
            return Control(busy: busy, latest: isLastBot && !shown[i].entry.isWake, lastUserId: lastUser.map { shown[$0].entry.id }, after: after[i], answerable: isLastBot)
        }
    }

    // MARK: helpers

    func index(_ key: String) -> Int? { items.firstIndex { $0.key == key } }

    mutating func update(_ key: String, _ change: (inout LaneItem) -> Void) {
        guard let i = index(key) else { return }
        change(&items[i])
    }

    mutating func upsert(_ entry: Entry, _ change: (inout LaneItem) -> Void = { _ in }) {
        if let i = index(entry.id) {
            items[i].entry = entry
            change(&items[i])
        } else {
            var item = LaneItem(entry: entry)
            change(&item)
            items.append(item)
        }
    }

    static func iso(_ d: Date) -> String {
        let f = ISO8601DateFormatter()
        f.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        return f.string(from: d)
    }
}

/// What a bot's tool steps are called in a thread (the web app's TOOL_LABEL).
public enum ToolLabels {
    public static let labels: [String: String] = [
        "compact_history": "Summarized its earlier work to stay within the model's window",
        "save_page": "Saved a page to the library",
        "remember": "Remembered something",
        "load_skill": "Loaded a skill",
        "propose_skill": "Proposed a new skill",
        "read_file": "Read a file",
        "write_file": "Wrote a file",
        "edit_file": "Edited a file",
        "start_background_task": "Started a background run",
        "handoff": "Handed off",
        "web_search": "Searched the web",
        "read_page": "Read a web page",
        "crawl_site": "Read pages of a site",
        "find_tools": "Looked for a connected tool",
        "call_tool": "Used a connected tool",
        "memory": "Used the team's memory",
        "background_tasks": "Checked on background work",
        "todo": "Updated the list of open work",
        "ask_user": "Asked you a question",
    ]
    /// SF Symbol for a step.
    public static let symbols: [String: String] = [
        "save_page": "book", "remember": "brain", "memory": "brain", "load_skill": "sparkles", "propose_skill": "sparkles",
        "read_file": "doc.text", "write_file": "square.and.pencil", "edit_file": "square.and.pencil",
        "start_background_task": "cloud", "background_tasks": "cloud", "handoff": "arrow.right",
        "web_search": "globe", "read_page": "newspaper", "crawl_site": "network",
        "find_tools": "powerplug", "call_tool": "powerplug", "todo": "checklist", "ask_user": "questionmark.bubble",
    ]
    public static func label(_ name: String) -> String { labels[name] ?? name }
    public static func symbol(for step: LiveStep) -> String {
        if step.command || step.label.hasPrefix("$") { return "terminal" }
        return step.tool.flatMap { symbols[$0] } ?? "wrench.and.screwdriver"
    }
}
