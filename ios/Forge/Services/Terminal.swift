import SwiftUI
import UIKit
import SafariServices
import SwiftTerm
import ForgeCore

// A live shell on the team machine (SwiftTerm over the server's terminal WebSocket, as the web app's xterm does), and
// in-app web previews.

/// The team terminal's WebSocket: `GET /chats/:id/machine/terminal?cols=&rows=` with the app token. Output comes as
/// binary frames; keys go out as `{"type":"input","data"}` and size changes as `{"type":"resize","cols","rows"}`.
@MainActor
@Observable
final class TerminalConnection {
    /// The status line: "Connecting", empty once open, then "Closed: <reason>", "Disconnected" or the server's error.
    var status = MachineTerminal.connecting
    /// The socket closed; it can be opened again.
    var closed = false

    @ObservationIgnored weak var view: SwiftTerm.TerminalView?
    @ObservationIgnored private var client: BackendClient?
    @ObservationIgnored private var chatId = ""
    @ObservationIgnored private var session: URLSession?
    @ObservationIgnored private var socket: URLSessionWebSocketTask?
    @ObservationIgnored private var reader: Task<Void, Never>?
    @ObservationIgnored private var isOpen = false
    /// The server sent an error: it stays on the status line when the socket then closes.
    @ObservationIgnored private var failed = false
    @ObservationIgnored private var size = (cols: 80, rows: 24)
    /// The size the server was last told.
    @ObservationIgnored private var sentSize = (cols: 80, rows: 24)
    @ObservationIgnored private var generation = 0

    func start(client: BackendClient, chatId: String) {
        self.client = client
        self.chatId = chatId
        teardown()
        connect()
    }

    func reconnect() {
        teardown()
        connect()
    }

    func stop() {
        teardown()
        generation += 1
    }

    private func teardown() {
        reader?.cancel()
        reader = nil
        socket?.cancel(with: .goingAway, reason: nil)
        socket = nil
        session?.invalidateAndCancel()
        session = nil
        isOpen = false
    }

    private func connect() {
        guard let client else { return }
        generation += 1
        let gen = generation
        status = MachineTerminal.connecting
        closed = false
        failed = false
        isOpen = false

        let events = TerminalSocketEvents(
            opened: { [weak self] in Task { @MainActor in self?.opened(gen) } },
            ended: { [weak self] reason in Task { @MainActor in self?.ended(gen, reason: reason) } }
        )
        let session = URLSession(configuration: .default, delegate: events, delegateQueue: nil)
        let request = client.terminalRequest(chatId: chatId, cols: size.cols, rows: size.rows)
        sentSize = size
        let task = session.webSocketTask(with: request)
        task.maximumMessageSize = 4 << 20
        self.session = session
        socket = task
        task.resume()

        reader = Task { [weak self] in
            while !Task.isCancelled {
                let message: URLSessionWebSocketTask.Message
                do {
                    message = try await task.receive()
                } catch {
                    let reason = task.closeReason.map { String(decoding: $0, as: UTF8.self) }
                    self?.ended(gen, reason: reason)
                    return
                }
                guard let self, gen == self.generation else { return }
                self.handle(message)
            }
        }
    }

    private func opened(_ gen: Int) {
        guard gen == generation, !closed else { return }
        isOpen = true
        if !failed { status = "" }
        // the view may have measured itself while the socket was opening
        if size != sentSize { sendResize() }
    }

    private func ended(_ gen: Int, reason: String?) {
        guard gen == generation, !closed else { return }
        closed = true
        isOpen = false
        if !failed { status = MachineTerminal.closed(reason: reason) }
    }

    private func handle(_ message: URLSessionWebSocketTask.Message) {
        switch message {
        case .data(let d):
            view?.feed(byteArray: ArraySlice([UInt8](d)))
        case .string(let s):
            switch MachineTerminal.incoming(s) {
            case .error(let text):
                failed = true
                status = text
            case .output(let text):
                view?.feed(text: text)
            case .ignored:
                break
            }
        @unknown default:
            break
        }
    }

    /// Keys typed in the terminal.
    func send(_ bytes: ArraySlice<UInt8>) {
        guard isOpen, let socket else { return }
        socket.send(.string(MachineTerminal.input(String(decoding: bytes, as: UTF8.self)))) { _ in }
    }

    /// The terminal view measured a new size.
    func resize(cols: Int, rows: Int) {
        // a view not laid out yet measures a sliver; that is not a size to give the shell
        guard cols >= 10, rows >= 3 else { return }
        size = (cols, rows)
        if isOpen, size != sentSize { sendResize() }
    }

    private func sendResize() {
        guard let socket else { return }
        sentSize = size
        socket.send(.string(MachineTerminal.resize(cols: size.cols, rows: size.rows))) { _ in }
    }
}

/// Tells the connection when the socket opened and closed.
private final class TerminalSocketEvents: NSObject, URLSessionWebSocketDelegate {
    let opened: @Sendable () -> Void
    let ended: @Sendable (String?) -> Void

    init(opened: @escaping @Sendable () -> Void, ended: @escaping @Sendable (String?) -> Void) {
        self.opened = opened
        self.ended = ended
    }

    func urlSession(_ session: URLSession, webSocketTask: URLSessionWebSocketTask, didOpenWithProtocol protocol: String?) {
        opened()
    }

    func urlSession(_ session: URLSession, webSocketTask: URLSessionWebSocketTask, didCloseWith closeCode: URLSessionWebSocketTask.CloseCode, reason: Data?) {
        ended(reason.map { String(decoding: $0, as: UTF8.self) })
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
        ended((task as? URLSessionWebSocketTask)?.closeReason.map { String(decoding: $0, as: UTF8.self) })
    }
}

/// The SwiftTerm view, in the web app's colours: background #0e0d0c, text #f2eee8, cursor #ff6a33, 13 pt mono.
struct TerminalHost: UIViewRepresentable {
    let connection: TerminalConnection

    func makeCoordinator() -> Coordinator { Coordinator(connection: connection) }

    func makeUIView(context: Context) -> SwiftTerm.TerminalView {
        let font = UIFont(name: "JetBrainsMono-Regular", size: 13) ?? UIFont.monospacedSystemFont(ofSize: 13, weight: .regular)
        let tv = SwiftTerm.TerminalView(frame: .zero, font: font)
        tv.terminalDelegate = context.coordinator
        tv.nativeBackgroundColor = UIColor(rgb: 0x0E0D0C)
        tv.nativeForegroundColor = UIColor(rgb: 0xF2EEE8)
        tv.caretColor = UIColor(rgb: 0xFF6A33)
        tv.selectedTextBackgroundColor = UIColor(rgb: 0xFF6A33).withAlphaComponent(0x55 / 255.0)
        tv.backgroundColor = UIColor(rgb: 0x0E0D0C)
        connection.view = tv
        return tv
    }

    func updateUIView(_ uiView: SwiftTerm.TerminalView, context: Context) {}

    final class Coordinator: NSObject, TerminalViewDelegate {
        let connection: TerminalConnection
        init(connection: TerminalConnection) { self.connection = connection }

        func send(source: SwiftTerm.TerminalView, data: ArraySlice<UInt8>) {
            let bytes = Array(data)
            Task { @MainActor in self.connection.send(bytes[...]) }
        }
        func sizeChanged(source: SwiftTerm.TerminalView, newCols: Int, newRows: Int) {
            Task { @MainActor in self.connection.resize(cols: newCols, rows: newRows) }
        }
        func setTerminalTitle(source: SwiftTerm.TerminalView, title: String) {}
        func hostCurrentDirectoryUpdate(source: SwiftTerm.TerminalView, directory: String?) {}
        func scrolled(source: SwiftTerm.TerminalView, position: Double) {}
        func requestOpenLink(source: SwiftTerm.TerminalView, link: String, params: [String: String]) {
            guard let url = URL(string: link), ["http", "https"].contains(url.scheme) else { return }
            Task { @MainActor in UIApplication.shared.open(url) }
        }
        func clipboardCopy(source: SwiftTerm.TerminalView, content: Data) {
            guard let s = String(data: content, encoding: .utf8) else { return }
            Task { @MainActor in UIPasteboard.general.string = s }
        }
        func rangeChanged(source: SwiftTerm.TerminalView, startY: Int, endY: Int) {}
    }
}

// MARK: - Previews

struct SafariView: UIViewControllerRepresentable {
    let url: URL
    func makeUIViewController(context: Context) -> SFSafariViewController { SFSafariViewController(url: url) }
    func updateUIViewController(_ vc: SFSafariViewController, context: Context) {}
}

struct PreviewLink: Identifiable {
    let url: URL
    var id: String { url.absoluteString }
}
