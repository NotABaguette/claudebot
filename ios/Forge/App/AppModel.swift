import SwiftUI
import Observation
import ForgeCore

/// A reply that is still streaming.
struct LiveReply: Identifiable, Equatable {
    var id: String
    var chatId: String
    var botId: String
    var text = ""
    var thinking = ""
    var activity: String?
    var model = ""
    var startedAt = Date()
    var commands: [LiveCommand] = []
}

/// A command a bot is running on the team machine, as it happens.
struct LiveCommand: Identifiable, Equatable {
    enum Approval: Equatable { case waiting(id: String, reason: String), allowed, denied }
    var id = UUID().uuidString
    var command: String
    var output = ""
    var exitCode: Int?
    var finished = false
    var approval: Approval?

    static let outputCap = 12_000
}

/// A risky step waiting for Allow/Deny: a chat command, a file change, or a step in a background run.
struct PendingApproval: Identifiable, Hashable {
    var id: String
    var chatId: String
    var runId: String?
    var bot: String?
    var command: String
    var reason: String
}

/// All app state. Lives on the main actor; network and streaming run in tasks it owns.
@MainActor
@Observable
final class AppModel {
    // persisted
    var bots: [Bot] = []
    var chats: [ChatMeta] = []
    var pages: [Page] = []
    var state = AppState()
    private(set) var threads: [String: [ThreadEntry]] = [:]

    // session
    var config: BackendConfig?
    var live: [String: LiveReply] = [:]
    var busyChats: Set<String> = []
    var approvals: [PendingApproval] = []
    var runStatus: [String: String] = [:]
    /// Background work in flight (the open chat polls the feed while this is true).
    var hasActiveRuns: Bool { runStatus.values.contains { ["queued", "running", "waiting"].contains($0) } }
    func runStatusLabel(_ runId: String) -> String {
        switch runStatus[runId] {
        case "queued": return "· queued"
        case "running": return "· working"
        case "waiting": return "· needs you"
        case "done": return "· done"
        case "failed": return "· failed"
        case "stopped": return "· stopped"
        case "budget": return "· hit budget"
        default: return ""
        }
    }
    var pendingLearning = 0
    var banner: String?
    var openChatId: String?
    /// Bumped on every visible change to a chat, so views can follow the bottom.
    var tick = 0

    let disk = DiskStore.appSupport()
    @ObservationIgnored private(set) var client: BackendClient?
    @ObservationIgnored private var toolHost: BackendToolHost?
    @ObservationIgnored private var tasks: [String: Task<Void, Never>] = [:]
    @ObservationIgnored private var pendingText: [String: String] = [:]
    @ObservationIgnored private var pendingThinking: [String: String] = [:]
    @ObservationIgnored private var pendingOutput: [String: String] = [:]
    @ObservationIgnored private var approvalsTask: Task<Void, Never>?
    @ObservationIgnored private var flushTask: Task<Void, Never>?
    @ObservationIgnored private var digestCache: [String: (at: Date, digest: Digest)] = [:]
    @ObservationIgnored private var deviceToken: String?
    /// Voice mode listens here: (botId, text delta, turn finished).
    @ObservationIgnored var speech: ((String, String, Bool) -> Void)?

    init() {
        bots = disk.load([Bot].self, "bots.json") ?? []
        chats = disk.load([ChatMeta].self, "chats.json") ?? []
        pages = disk.load([Page].self, "pages.json") ?? []
        state = disk.load(AppState.self, "state.json") ?? AppState()
        if let data = Keychain.load(account: "backend"), let cfg = try? JSONDecoder().decode(BackendConfig.self, from: data) {
            connect(cfg)
        }
    }

    // MARK: - Lookup

    func chat(_ id: String) -> ChatMeta? { chats.first { $0.id == id } }
    func bot(_ id: String?) -> Bot? { id.flatMap { id in bots.first { $0.id == id } } }
    func members(of chatId: String) -> [Bot] {
        guard let c = chat(chatId) else { return [] }
        return c.info.botIds.compactMap { bot($0) }
    }

    func thread(_ chatId: String) -> [ThreadEntry] {
        if let t = threads[chatId] { return t }
        let t = disk.thread(chatId)
        threads[chatId] = t
        return t
    }

    func liveReplies(in chatId: String) -> [LiveReply] {
        live.values.filter { $0.chatId == chatId }.sorted { $0.startedAt < $1.startedAt }
    }

    var sortedChats: [ChatMeta] { chats.sorted { $0.updatedAt > $1.updatedAt } }

    // MARK: - Backend pairing

    func pair(_ cfg: BackendConfig) async throws {
        let probe = BackendClient(config: cfg)
        let health = try await probe.health()
        Keychain.save(try JSONEncoder().encode(cfg), account: "backend")
        connect(cfg)
        await syncAll()
        PushRegistration.request()
        if !health.apiKey { banner = "Connected. Add a model API key in Settings → Model provider so the bots can answer." }
    }

    func unpair() {
        Keychain.delete(account: "backend")
        stopWatchingApprovals()
        config = nil
        client = nil
        toolHost = nil
    }

    private func connect(_ cfg: BackendConfig) {
        config = cfg
        let client = BackendClient(config: cfg)
        self.client = client
        toolHost = BackendToolHost(client: client) { [weak self] chatId, botId, title, markdown in
            await self?.savePage(chatId: chatId, botId: botId, title: title, markdown: markdown)
        }
        if let deviceToken { Task { try? await client.registerDevice(token: deviceToken) } }
        stopWatchingApprovals()
        watchApprovals()
    }

    func registerDevice(_ token: String) {
        deviceToken = token
        guard let client else { return }
        Task { try? await client.registerDevice(token: token) }
    }

    /// Bots and chats mirror to the backend so cloud runs, routines and learning know them.
    func syncAll() async {
        guard let client else { return }
        do {
            for b in bots { try await client.syncBot(b) }
            for c in chats { try await client.syncChat(c.info) }
        } catch {
            show(error)
        }
    }

    // MARK: - Bots & chats

    func saveBot(_ bot: Bot) {
        var b = bot
        b.name = Self.mentionable(b.name)
        if let i = bots.firstIndex(where: { $0.id == b.id }) { bots[i] = b } else { bots.append(b) }
        disk.save(bots, "bots.json")
        guard let client else { return }
        Task {
            do {
                try await client.syncBot(b)
                // a group's Lead agent lists its teammates, so refresh chats that include this bot
                for c in chats where c.info.botIds.contains(b.id) && c.info.isGroup { try await client.syncChat(c.info) }
            } catch { show(error) }
        }
    }

    /// Names are @-mentioned, so they can't contain spaces.
    static func mentionable(_ name: String) -> String {
        let cleaned = name.components(separatedBy: .whitespacesAndNewlines).filter { !$0.isEmpty }.joined()
        return cleaned.isEmpty ? "Bot" : String(cleaned.prefix(24))
    }

    func deleteBot(_ id: String) {
        guard !chats.contains(where: { $0.info.botIds.contains(id) }) else {
            banner = "This bot is in a chat. Delete the chat first."
            return
        }
        bots.removeAll { $0.id == id }
        disk.save(bots, "bots.json")
    }

    @discardableResult
    func createChat(from template: TeamTemplate) -> String {
        let (info, newBots) = template.chat()
        bots.append(contentsOf: newBots)
        disk.save(bots, "bots.json")
        return addChat(info, newBots: newBots)
    }

    @discardableResult
    func createChat(title: String, botIds: [String], leadId: String?) -> String {
        let info = ChatInfo(title: title.isEmpty ? (bot(botIds.first)?.name ?? "Chat") : title, botIds: Array(botIds.prefix(5)), leadId: botIds.count > 1 ? (leadId ?? botIds.first) : nil)
        return addChat(info, newBots: [])
    }

    private func addChat(_ info: ChatInfo, newBots: [Bot]) -> String {
        chats.append(ChatMeta(info: info))
        threads[info.id] = []
        saveChats()
        if let client {
            Task {
                do {
                    for b in newBots { try await client.syncBot(b) }
                    try await client.syncChat(info)
                } catch { show(error) }
            }
        }
        return info.id
    }

    func deleteChat(_ id: String) {
        stop(chatId: id)
        chats.removeAll { $0.id == id }
        threads[id] = nil
        pages.removeAll { $0.chatId == id }
        disk.deleteThread(id)
        disk.save(pages, "pages.json")
        saveChats()
    }

    func setGoal(_ goal: String, chatId: String) {
        guard let i = chats.firstIndex(where: { $0.id == chatId }) else { return }
        let g = goal.trimmingCharacters(in: .whitespacesAndNewlines)
        chats[i].info.goal = g.isEmpty ? nil : g
        saveChats()
        append(ThreadEntry(kind: .goal, text: g.isEmpty ? "Goal cleared" : g), to: chatId)
        let info = chats[i].info
        if let client { Task { do { try await client.syncChat(info) } catch { show(error) } } }
    }

    /// Cloud bots work in this GitHub repo and push to forge/<task> branches (needs GITHUB_TOKEN on the backend).
    func setRepo(_ url: String, chatId: String) {
        guard let i = chats.firstIndex(where: { $0.id == chatId }) else { return }
        let u = url.trimmingCharacters(in: .whitespacesAndNewlines)
        if u.isEmpty {
            chats[i].info.repo = nil
        } else {
            guard u.hasPrefix("https://github.com/") else { banner = "Use a https://github.com/owner/repo link."; return }
            chats[i].info.repo = ChatInfo.Repo(url: u)
        }
        saveChats()
        let info = chats[i].info
        if let client { Task { do { try await client.syncChat(info) } catch { show(error) } } }
    }

    func setMode(_ mode: Mode, botId: String) {
        guard var b = bot(botId) else { return }
        b.mode = mode
        saveBot(b)
    }

    private func saveChats() { disk.save(chats, "chats.json") }

    private func append(_ entry: ThreadEntry, to chatId: String) {
        var t = thread(chatId)
        guard !t.contains(where: { $0.id == entry.id }) else { return }
        t.append(entry)
        threads[chatId] = t
        disk.saveThread(t, chatId: chatId)
        if let i = chats.firstIndex(where: { $0.id == chatId }) {
            chats[i].updatedAt = Date()
            let name = bot(entry.botId)?.name
            switch entry.kind {
            case .user: chats[i].preview = "You: \(entry.text)"
            case .bot: chats[i].preview = "\(name ?? "Bot"): \(entry.text)"
            case .handoff: chats[i].preview = "\(name ?? "Bot") handed off: \(entry.text)"
            default: break
            }
            chats[i].preview = String(chats[i].preview.prefix(140))
            saveChats()
        }
        tick &+= 1
    }

    // MARK: - Chatting (fast lane)

    func send(chatId: String, text: String, attachments: [Attachment] = [], spoken: Bool = false) {
        let t = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !t.isEmpty || !attachments.isEmpty else { return }
        guard client != nil else { banner = "Connect your server in Settings first."; return }
        append(ThreadEntry(kind: .user, text: t, attachments: attachments), to: chatId)
        Haptics.send()
        run(chatId: chatId, spoken: spoken)
    }

    func isBusy(_ chatId: String) -> Bool { busyChats.contains(chatId) }

    func stop(chatId: String) {
        tasks[chatId]?.cancel()
    }

    private func run(chatId: String, spoken: Bool) {
        tasks[chatId]?.cancel()
        busyChats.insert(chatId)
        startFlushing()
        tasks[chatId] = Task { [weak self] in
            await self?.orchestrate(chatId: chatId, spoken: spoken)
            self?.finishRun(chatId: chatId)
        }
    }

    private func orchestrate(chatId: String, spoken: Bool) async {
        guard let meta = chat(chatId), let client, let toolHost else { return }
        let members = members(of: chatId)
        let digests = await digests(for: members, chatId: chatId)
        let orchestrator = Orchestrator(transport: URLSessionTransport(client: client), host: toolHost)
        do {
            for try await event in orchestrator.respond(chat: meta.info, bots: members, entries: thread(chatId), digests: digests, spoken: spoken) {
                handle(event, chatId: chatId)
            }
        } catch is CancellationError {
        } catch {
            if !Task.isCancelled { show(error) }
        }
    }

    private func finishRun(chatId: String) {
        flushPending()
        // anything still streaming (stopped or failed) is kept as plain text
        for r in liveReplies(in: chatId) {
            live[r.id] = nil
            if !r.text.isEmpty {
                append(ThreadEntry(id: r.id, kind: .bot, botId: r.botId, text: r.text + " ⏹"), to: chatId)
            }
            speech?(r.botId, "", true)
        }
        busyChats.remove(chatId)
        tasks[chatId] = nil
        tick &+= 1
        speech?("", "", true) // voice mode: the whole exchange is over
    }

    private func handle(_ event: OrchestratorEvent, chatId: String) {
        switch event {
        case .turnStarted(let e):
            live[e.id] = LiveReply(id: e.id, chatId: chatId, botId: e.botId ?? "")
            tick &+= 1
        case .update(let id, let u):
            guard live[id] != nil else { return }
            switch u {
            case .started(let model):
                live[id]?.model = model
            case .textDelta(let t):
                if live[id]?.text.isEmpty == true && pendingText[id] == nil { Haptics.firstToken() }
                pendingText[id, default: ""] += t
                live[id]?.activity = nil
                if let botId = live[id]?.botId { speech?(botId, t, false) }
            case .thinkingDelta(let t):
                pendingThinking[id, default: ""] += t
                if live[id]?.activity == nil { live[id]?.activity = "Thinking…" }
            case .toolStarted(let name):
                live[id]?.activity = Self.activityLabel(name)
            case .searching(let q):
                live[id]?.activity = "Searching “\(q)”"
            case .modelSwitched(_, let to):
                live[id]?.activity = "Switched to \(Self.modelLabel(to))"
            case .commandStarted(let command):
                flushPending()
                live[id]?.commands.append(LiveCommand(command: command))
                live[id]?.activity = "Running a command…"
            case .commandOutput(let out):
                pendingOutput[id, default: ""] += out
            case .approvalNeeded(let approvalId, let command, let reason):
                setLastCommand(id) { $0.approval = .waiting(id: approvalId, reason: reason) }
                live[id]?.activity = "Waiting for your approval…"
                if !approvals.contains(where: { $0.id == approvalId }) {
                    approvals.append(PendingApproval(id: approvalId, chatId: chatId, runId: nil, bot: bot(live[id]?.botId)?.name, command: command, reason: reason))
                }
                Haptics.handoff()
            case .approvalResolved(let approvalId, let allowed):
                setLastCommand(id) { $0.approval = allowed ? .allowed : .denied }
                approvals.removeAll { $0.id == approvalId }
                live[id]?.activity = allowed ? "Running a command…" : nil
            case .commandFinished(let code):
                flushPending()
                setLastCommand(id) { $0.finished = true; $0.exitCode = code }
                live[id]?.activity = nil
            }
        case .turnFinished(let e):
            pendingText[e.id] = nil
            pendingThinking[e.id] = nil
            let botId = live[e.id]?.botId ?? e.botId ?? ""
            live[e.id] = nil
            append(e, to: chatId)
            speech?(botId, "", true)
            if let uses = e.turn?.skillsUsed, !uses.isEmpty, let client {
                Task { try? await client.skillUses(messageId: e.id, uses: uses) }
            }
        case .added(let e):
            append(e, to: chatId)
            if let r = e.runId, runStatus[r] == nil { runStatus[r] = "running" } // a bot started a background task
            if e.kind == .handoff { Haptics.handoff() }
        }
    }

    private func setLastCommand(_ replyId: String, _ change: (inout LiveCommand) -> Void) {
        guard var r = live[replyId], !r.commands.isEmpty else { return }
        change(&r.commands[r.commands.count - 1])
        live[replyId] = r
        tick &+= 1
    }

    static func activityLabel(_ tool: String) -> String {
        switch tool {
        case "start_background_task": return "Starting a background run…"
        case "bash": return "Running a command…"
        case "read_file": return "Reading a file…"
        case "write_file", "edit_file": return "Editing a file…"
        case "web_search": return "Searching the web…"
        case "handoff": return "Handing off…"
        case "save_page": return "Writing a page…"
        case "remember": return "Saving to memory…"
        case "load_skill": return "Loading a skill…"
        case "propose_skill": return "Proposing a skill…"
        default: return "Using \(tool)…"
        }
    }

    static func modelLabel(_ model: String) -> String {
        if model.contains("haiku") { return "Haiku" }
        if model.contains("sonnet") { return "Sonnet" }
        if model.contains("opus") { return "Opus" }
        return model
    }

    // ~30 fps text updates: deltas collect in a buffer and land in the UI in batches.
    private func startFlushing() {
        guard flushTask == nil else { return }
        flushTask = Task { [weak self] in
            while !Task.isCancelled {
                try? await Task.sleep(for: .milliseconds(33))
                guard let self else { return }
                self.flushPending()
                if self.busyChats.isEmpty { self.flushTask = nil; return }
            }
        }
    }

    private func flushPending() {
        guard !pendingText.isEmpty || !pendingThinking.isEmpty || !pendingOutput.isEmpty else { return }
        for (id, t) in pendingText { live[id]?.text += t }
        for (id, t) in pendingThinking { live[id]?.thinking += t }
        for (id, out) in pendingOutput {
            setLastCommand(id) { c in
                c.output += out
                // the screen shows the tail; the bot gets the full result and the log stays on the machine
                if c.output.count > LiveCommand.outputCap { c.output = "…" + String(c.output.suffix(LiveCommand.outputCap)) }
            }
        }
        pendingText.removeAll(keepingCapacity: true)
        pendingThinking.removeAll(keepingCapacity: true)
        pendingOutput.removeAll(keepingCapacity: true)
        tick &+= 1
    }

    private func digests(for members: [Bot], chatId: String) async -> [String: Digest] {
        guard let client else { return [:] }
        var out: [String: Digest] = [:]
        await withTaskGroup(of: (String, Digest?).self) { group in
            for b in members {
                let key = "\(b.id)|\(chatId)"
                if let cached = digestCache[key], Date().timeIntervalSince(cached.at) < 120 {
                    out[b.id] = cached.digest
                    continue
                }
                group.addTask { (b.id, try? await client.digest(botId: b.id, chatId: chatId)) }
            }
            for await (id, d) in group {
                // the fast lane works without the brain; an empty digest just means nothing learned yet
                out[id] = d ?? Digest()
                if let d { digestCache["\(id)|\(chatId)"] = (Date(), d) }
            }
        }
        return out
    }

    func savePage(chatId: String, botId: String, title: String, markdown: String) {
        if let i = pages.firstIndex(where: { $0.chatId == chatId && $0.title.caseInsensitiveCompare(title) == .orderedSame }) {
            pages[i].markdown = markdown
            pages[i].updatedBy = botId
            pages[i].updatedAt = Date()
        } else {
            pages.append(Page(chatId: chatId, title: title, markdown: markdown, updatedBy: botId))
        }
        disk.save(pages, "pages.json")
    }

    // MARK: - Feedback & learning

    func rate(_ entry: ThreadEntry, chatId: String, rating: Int, correction: String? = nil) {
        guard let client else { return }
        Haptics.tap()
        Task {
            do {
                try await client.feedback(messageId: entry.id, chatId: chatId, botId: entry.botId, rating: rating, correction: correction)
                if let c = correction, !c.isEmpty { banner = "Thanks. The Coach will learn from that." }
            } catch { show(error) }
        }
    }

    /// The user rewrote a bot's reply: the Coach learns the preference behind the edit.
    func teach(_ entry: ThreadEntry, chatId: String, better: String) {
        guard let client, let botId = entry.botId else { return }
        var before = entry.turn?.displayText ?? entry.text
        if before.hasPrefix("☁️ ") { before = String(before.dropFirst(3)) }
        let after = better.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !after.isEmpty, after != before.trimmingCharacters(in: .whitespacesAndNewlines) else { return }
        Haptics.tap()
        Task {
            do {
                try await client.editFeedback(chatId: chatId, botId: botId, before: before, after: after)
                banner = "Thanks. The Coach will learn how you like it."
            } catch { show(error) }
        }
    }

    /// The user's verdict on a background run's result.
    func setOutcome(runId: String, _ result: RunOutcome, note: String? = nil) {
        guard let client else { return }
        Haptics.tap()
        Task {
            do {
                try await client.setOutcome(runId: runId, result, note: note)
                banner = result == .good ? "Marked as a good result." : "Marked as a bad result. The Coach will look at what went wrong."
            } catch { show(error) }
        }
    }

    /// End of a task: the Coach reviews the chat and proposes memories and skills.
    func wrapUp(chatId: String) {
        guard let client else { return }
        let entries = thread(chatId).suffix(80)
        let transcript = Transcript.plainText(Array(entries), bots: bots)
        guard !transcript.isEmpty else { return }
        let goal = chat(chatId)?.info.goal.map { "Goal: \($0). " } ?? ""
        Task {
            do {
                try await client.retro(chatId: chatId, transcript: String(transcript.suffix(60_000)), signals: "\(goal)The user ended the task from the app.")
                banner = "The Coach is reviewing this chat. New lessons appear in Learning."
            } catch { show(error) }
        }
    }

    func refreshLearningCount() async {
        guard let client else { return }
        pendingLearning = (try? await client.learning(status: "pending").count) ?? pendingLearning
    }

    // MARK: - Cloud lane

    func startCloudRun(chatId: String, botId: String?, prompt: String, deliverable: Bool, budgetUsd: Double) async throws -> String {
        guard let client else { throw BackendError(status: 0, message: "Not paired") }
        let runId = try await client.startRun(chatId: chatId, botId: botId, prompt: prompt, deliverable: deliverable, budgetUsd: budgetUsd)
        runStatus[runId] = "running"
        append(ThreadEntry(id: "run-\(runId)-start", kind: .note, text: "☁️ Cloud run started: \(prompt.prefix(80))", runId: runId), to: chatId)
        return runId
    }

    /// Loop mode: the Master drives the chat's team on the server until the goal is met or a cap is hit.
    func startLoop(chatId: String, goal: String, maxLoops: Int, budgetUsd: Double) async throws -> String {
        guard let client else { throw BackendError(status: 0, message: "Not paired") }
        let runId = try await client.startLoop(chatId: chatId, goal: goal, maxLoops: maxLoops, budgetUsd: budgetUsd)
        runStatus[runId] = "running"
        append(ThreadEntry(id: "run-\(runId)-start", kind: .note, text: "🔁 Loop started (up to \(maxLoops) loops, $\(Int(budgetUsd))): \(goal.prefix(80))"), to: chatId)
        return runId
    }

    func answer(_ approval: PendingApproval, allow: Bool) {
        answerApproval(id: approval.id, allow: allow)
    }

    func answerApproval(id: String, allow: Bool) {
        guard let client else { return }
        approvals.removeAll { $0.id == id }
        if allow { Haptics.send() } else { Haptics.tap() }
        Task {
            do { try await client.approve(id: id, allow: allow) } catch let e as BackendError where e.status == 400 {
                banner = "That request already ended: \(e.message)."
            } catch { show(error) }
        }
    }

    /// While the app is open, new approvals (from chat commands, background runs and routines) arrive live.
    func watchApprovals() {
        guard approvalsTask == nil, let client else { return }
        approvalsTask = Task { [weak self] in
            var delay: UInt64 = 1
            while !Task.isCancelled {
                if let pending = try? await client.approvals(status: "pending") { self?.mergeApprovals(pending, replace: true) }
                do {
                    for try await row in client.approvalsStream() {
                        delay = 1
                        self?.mergeApprovals([row], replace: false)
                    }
                } catch {}
                if Task.isCancelled { return }
                try? await Task.sleep(nanoseconds: delay * 1_000_000_000)
                delay = min(delay * 2, 30)
            }
        }
    }

    func stopWatchingApprovals() {
        approvalsTask?.cancel()
        approvalsTask = nil
    }

    private func mergeApprovals(_ rows: [ApprovalRow], replace: Bool) {
        if replace { approvals.removeAll { a in !rows.contains { $0.id == a.id } } }
        for r in rows {
            if r.isPending {
                guard chat(r.chatId) != nil, !approvals.contains(where: { $0.id == r.id }) else { continue }
                approvals.append(PendingApproval(id: r.id, chatId: r.chatId, runId: r.runId, bot: bot(r.botId)?.name, command: r.command, reason: r.reason))
            } else {
                approvals.removeAll { $0.id == r.id }
            }
        }
    }

    // MARK: - Team machine

    func resetMachine(chatId: String) {
        guard let client else { return }
        Task {
            do {
                try await client.resetMachine(chatId: chatId)
                banner = "Machine restarted. Files in /workspace are kept."
            } catch { show(error) }
        }
    }

    func previewURL(chatId: String, port: Int) async -> URL? {
        guard let client else { return nil }
        do { return try await client.preview(chatId: chatId, port: port) } catch {
            show(error)
            return nil
        }
    }

    /// Pull cloud results that arrived while the app was away.
    func syncFeed() async {
        guard let client else { return }
        do {
            var more = true
            while more {
                let rows = try await client.feed(since: state.feedSeq)
                more = rows.count >= 500
                guard let last = rows.last else { break }
                for effect in FeedMapper.map(rows, bots: bots) { apply(effect) }
                state.feedSeq = last.seq
                disk.save(state, "state.json")
            }
            await refreshLearningCount()
            if let pending = try? await client.approvals(status: "pending") { mergeApprovals(pending, replace: true) }
        } catch {
            // quiet: the feed is retried on the next foreground or push
        }
    }

    private func apply(_ effect: FeedMapper.Effect) {
        switch effect {
        case .entry(let chatId, let e):
            guard chat(chatId) != nil else { return }
            append(e, to: chatId)
        case .approval(let chatId, let runId, let toolUseId, let text):
            if !approvals.contains(where: { $0.id == toolUseId }) {
                approvals.append(PendingApproval(id: toolUseId, chatId: chatId, runId: runId, bot: nil, command: text, reason: ""))
            }
        case .machineApproval(let chatId, let id, let runId, let botName, let command, let reason, let status):
            if status == "pending" {
                if chat(chatId) != nil, !approvals.contains(where: { $0.id == id }) {
                    approvals.append(PendingApproval(id: id, chatId: chatId, runId: runId, bot: botName, command: command, reason: reason))
                }
            } else {
                approvals.removeAll { $0.id == id }
            }
        case .runStatus(let chatId, let runId, let status, _):
            runStatus[runId] = status
            guard chat(chatId) != nil else { return }
            let what = runId.hasPrefix("loop_") ? "🔁 Loop" : "☁️ Cloud run"
            switch status {
            case "failed": append(ThreadEntry(id: "run-\(runId)-failed", kind: .note, text: "\(what) failed"), to: chatId)
            case "budget": append(ThreadEntry(id: "run-\(runId)-budget", kind: .note, text: "\(what) stopped at its budget"), to: chatId)
            case "limit": append(ThreadEntry(id: "run-\(runId)-limit", kind: .note, text: "🔁 Loop reached its loop cap. Open Loop mode to add loops and resume."), to: chatId)
            case "waiting": append(ThreadEntry(id: "run-\(runId)-waiting-\(UUID().uuidString.prefix(4))", kind: .note, text: "\(what) needs your approval"), to: chatId)
            case "stopped": append(ThreadEntry(id: "run-\(runId)-stopped", kind: .note, text: "\(what) stopped"), to: chatId)
            default: break
            }
        case .notice(_, let text):
            if !text.isEmpty { banner = text }
        case .learning:
            break
        }
    }

    func show(_ error: Error) {
        banner = (error as? LocalizedError)?.errorDescription ?? error.localizedDescription
    }
}
