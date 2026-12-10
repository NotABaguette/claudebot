import SwiftUI
import ForgeCore

/// One open chat: its thread and live events (GET /chats/:id/events), folded by the same reducer as the web app's
/// (`LaneState`), and what you do in it (send, stop, retry, edit, approve).
@MainActor
@Observable
final class ChatController {
    let chatId: String
    private(set) var state = LaneState()
    /// Bumped on every change to the thread, for scrolling.
    private(set) var revision = 0
    private(set) var loadingOlder = false

    // Voice mode listens to replies as they stream.
    @ObservationIgnored var onText: ((_ entryId: String, _ delta: String) -> Void)?
    @ObservationIgnored var onFinished: ((_ entry: Entry, _ bot: BotTag) -> Void)?
    @ObservationIgnored var onRoundDone: (() -> Void)?

    @ObservationIgnored private weak var app: AppModel?
    @ObservationIgnored private var task: Task<Void, Never>?
    @ObservationIgnored private var lastEventId: String?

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
    }

    /// Back in the foreground: reconnect now if the stream dropped.
    func resume() {
        guard let app, state.connection != .live else { return }
        stop()
        start(app)
    }

    private func disconnected() {
        if state.loaded, state.connection == .live {
            state.connection = .reconnecting
            revision += 1
        }
    }

    private func apply(_ ev: HubEvent, eventId: String?) {
        let effects = state.apply(ev, eventId: eventId)
        revision += 1
        for fx in effects {
            switch fx {
            case .loadThread: Task { await loadThread() }
            }
        }
        switch ev {
        case .lane(_, .text(let entryId, let text)): onText?(entryId, text)
        case .lane(_, .turnFinished(let entry, let bot)): onFinished?(entry, bot)
        case .done: onRoundDone?()
        default: break
        }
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
        let id = state.sending(clientId: clientId, text: text, attachments: attachments)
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
