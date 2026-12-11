import SwiftUI
import UIKit
import ForgeCore

/// One open chat: its thread and live events (GET /chats/:id/events), folded by the same reducer as the web app's
/// (`LaneState`), and what you do in it (send, stop, retry, edit, approve).
@MainActor
@Observable
final class ChatController {
    let chatId: String
    private(set) var state = LaneState()
    /// Bumped on every change to the thread, for scrolling. Streamed text and command output are coalesced, so this
    /// moves at most about 20 times a second while a reply streams. Never animate on it.
    private(set) var revision = 0
    private(set) var loadingOlder = false
    /// When each row first showed live (your message sent, a reply begun, a quiet turn that spoke): the thread fades
    /// in only rows built within a moment of that, never rows rebuilt by scrolling or loaded with the thread.
    @ObservationIgnored private var arrivals: [String: ContinuousClock.Instant] = [:]

    // Voice mode listens to replies as they stream.
    @ObservationIgnored var onText: ((_ entryId: String, _ delta: String) -> Void)?
    @ObservationIgnored var onFinished: ((_ entry: Entry, _ bot: BotTag) -> Void)?
    @ObservationIgnored var onRoundDone: (() -> Void)?

    @ObservationIgnored private weak var app: AppModel?
    @ObservationIgnored private var task: Task<Void, Never>?
    @ObservationIgnored private var lastEventId: String?

    /// Streamed text and command output not shown yet, in arrival order (adjacent pieces for the same reply merged).
    @ObservationIgnored private var buffered: [LaneEvent] = []
    @ObservationIgnored private var flushTask: Task<Void, Never>?
    /// How often streamed pieces reach the screen: about 20 Hz, so text feels live but layout runs 20 times a second
    /// instead of once per token.
    static let streamTick: Duration = .milliseconds(50)

    init(chatId: String) { self.chatId = chatId }

    // MARK: the stream

    func start(_ app: AppModel) {
        self.app = app
        guard task == nil else { return }
        let client = app.api
        let chatId = chatId
        task = Task { [weak self] in
            while !Task.isCancelled {
                do {
                    for try await m in client.chatEvents(chatId: chatId, after: self?.lastEventId) {
                        guard let self else { return }
                        if let id = m.id { self.lastEventId = id }
                        if let ev = m.hubEvent { self.apply(ev, eventId: m.id) }
                    }
                } catch {
                    if let e = error as? BackendError, e.status == 401 { self?.app?.fail(e); return }
                    if let e = error as? BackendError, e.status == 404 {
                        self?.apply(.deleted, eventId: nil)
                        return
                    }
                }
                if Task.isCancelled { return }
                self?.disconnected()
                try? await Task.sleep(for: .seconds(3))
            }
        }
    }

    func stop() {
        task?.cancel()
        task = nil
        flush()
    }

    /// Back in the foreground: reconnect now if the stream dropped.
    func resume() {
        guard let app, state.connection != .live else { return }
        stop()
        start(app)
    }

    private func disconnected() {
        flush()
        if state.loaded, state.connection == .live {
            state.connection = .reconnecting
            revision += 1
        }
    }

    private func apply(_ ev: HubEvent, eventId: String?) {
        // Voice mode hears every delta at once; the thread gets them on the next tick.
        if case .lane(_, .text(let entryId, let text)) = ev { onText?(entryId, text) }
        if case .lane(_, let le) = ev, coalesce(le) { return }
        // Anything else keeps its order: what was buffered goes first.
        flush()
        let before = tailKeys
        let effects = state.apply(ev, eventId: eventId)
        noteArrivals(since: before)
        revision += 1
        for fx in effects {
            switch fx {
            case .loadThread: Task { await loadThread() }
            }
        }
        switch ev {
        case .lane(_, .turnFinished(let entry, let bot)):
            onFinished?(entry, bot)
            announce(entry, bot)
        case .done: onRoundDone?()
        default: break
        }
    }

    /// Buffers a streamed piece; true when it was buffered. The first text of a reply skips the wait, so the typing
    /// dots turn into words the moment they arrive.
    private func coalesce(_ ev: LaneEvent) -> Bool {
        switch ev {
        case .text(let id, let text):
            if buffered.isEmpty, state.items.first(where: { $0.key == id })?.entry.text.isEmpty ?? true { return false }
            if case .text(let lastId, let lastText) = buffered.last, lastId == id {
                buffered[buffered.count - 1] = .text(entryId: id, text: lastText + text)
            } else {
                buffered.append(ev)
            }
        case .commandOutput(let id, let data):
            if case .commandOutput(let lastId, let lastData) = buffered.last, lastId == id {
                buffered[buffered.count - 1] = .commandOutput(entryId: id, data: lastData + data)
            } else {
                buffered.append(ev)
            }
        default:
            return false
        }
        if flushTask == nil {
            flushTask = Task { [weak self] in
                try? await Task.sleep(for: Self.streamTick)
                guard !Task.isCancelled else { return }
                self?.flush()
            }
        }
        return true
    }

    /// Shows what was buffered, as one change.
    private func flush() {
        flushTask?.cancel()
        flushTask = nil
        guard !buffered.isEmpty else { return }
        let events = buffered
        buffered = []
        let before = tailKeys
        for ev in events { _ = state.apply(.lane(turnId: "", event: ev)) }
        noteArrivals(since: before)
        revision += 1
    }

    /// VoiceOver: say that a reply finished.
    private func announce(_ entry: Entry, _ bot: BotTag) {
        guard UIAccessibility.isVoiceOverRunning, !entry.text.isEmpty, entry.silent != true else { return }
        UIAccessibility.post(notification: .announcement, argument: "\(bot.name) replied")
    }

    /// True for a row that arrived in the last second.
    func isFresh(_ key: String) -> Bool {
        guard let t = arrivals[key] else { return false }
        return ContinuousClock.now - t < .seconds(1)
    }

    /// The newest visible rows, to find the ones a change added at the bottom.
    private var tailKeys: Set<String> { Set(state.visibleItems.suffix(6).map(\.key)) }

    private func noteArrivals(since before: Set<String>) {
        guard state.loaded else { return }
        let now = ContinuousClock.now
        for key in tailKeys.subtracting(before) where arrivals[key] == nil { arrivals[key] = now }
    }

    // MARK: the thread

    func loadThread() async {
        guard let app else { return }
        do {
            let page = try await app.api.thread(chatId: chatId)
            state.loaded(page)
        } catch {
            if let e = error as? BackendError, e.status == 404 {
                state.loadFailed("This chat was deleted.")
            } else {
                state.loadFailed(app.message(error))
                app.fail(error, quiet: true)
            }
        }
        revision += 1
    }

    func loadOlder() async {
        guard let app, let seq = state.oldestSeq, !loadingOlder else { return }
        loadingOlder = true
        defer { loadingOlder = false }
        do {
            state.prepend(try await app.api.thread(chatId: chatId, before: seq))
        } catch {
            app.fail(error)
        }
    }

    // MARK: what you do

    /// Shows your message at once and sends it; the server's echo confirms it.
    func send(_ text: String, _ attachments: [OutgoingAttachment] = []) {
        guard let app else { return }
        let clientId = Format.clientId()
        let before = tailKeys
        let id = state.sending(clientId: clientId, text: text, attachments: attachments)
        noteArrivals(since: before)
        revision += 1
        Task {
            do {
                try await app.api.sendMessage(chatId: chatId, clientId: clientId, text: text, attachments: attachments)
            } catch {
                state.sendFailed(id, app.message(error))
                revision += 1
                app.fail(error, quiet: true)
            }
        }
    }

    /// A message that wasn't sent: try again (the web app sends the text again, without its attachments).
    func retry(_ item: LaneItem) {
        state.dismiss(item.key)
        send(item.entry.text)
    }

    /// Stops the reply in progress.
    func stopReply() async throws {
        guard let app else { return }
        try await app.api.stopChat(chatId: chatId)
    }

    /// Answers again from a message (or replaces your message with `text` and answers that).
    func redo(_ entryId: String, text: String? = nil) async throws {
        guard let app else { return }
        try await app.api.redo(chatId: chatId, entryId: entryId, text: text)
    }

    /// Allow or Deny on an approval card.
    func decide(_ approvalId: String, allow: Bool) async {
        guard let app else { return }
        do {
            try await app.api.approve(id: approvalId, allow: allow)
            state.setApproval(approvalId, allow ? .allowed : .denied)
            app.touch(.approvals)
        } catch {
            state.setApproval(approvalId, .error, error: app.message(error))
            app.fail(error)
        }
        revision += 1
    }
}
