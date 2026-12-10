import SwiftUI
import UIKit
import SafariServices
import SwiftTerm
import ForgeCore

// A live shell on the team machine (SwiftTerm over the server's terminal WebSocket), and in-app web previews.

@MainActor
@Observable
final class TerminalConnection {
    enum Status: Equatable {
        case idle, connecting, connected, closed(String)
        var label: String {
            switch self {
            case .idle: "Not connected"
            case .connecting: "Connecting…"
            case .connected: "Connected · team machine"
            case .closed(let why): why
            }
        }
    }

    var status: Status = .idle
    @ObservationIgnored weak var view: SwiftTerm.TerminalView?
    @ObservationIgnored private var client: BackendClient?
    @ObservationIgnored private var chatId = ""
    @ObservationIgnored private var socket: URLSessionWebSocketTask?
    @ObservationIgnored private var size = (cols: 80, rows: 24)
    @ObservationIgnored private var generation = 0

    func start(client: BackendClient, chatId: String) {
        self.client = client
        self.chatId = chatId
        connect()
    }

    func reconnect() {
        socket?.cancel(with: .goingAway, reason: nil)
        socket = nil
        connect()
    }

    func stop() {
        generation += 1
        socket?.cancel(with: .goingAway, reason: nil)
        socket = nil
        status = .idle
    }

    private func connect() {
        guard let client else { return }
        generation += 1
        let gen = generation
        status = .connecting
        let task = URLSession.shared.webSocketTask(with: client.terminalRequest(chatId: chatId, cols: size.cols, rows: size.rows))
        task.maximumMessageSize = 4 << 20
        socket = task
        task.resume()
        receive(task, gen: gen)
    }

    private func receive(_ task: URLSessionWebSocketTask, gen: Int) {
        task.receive { [weak self] result in
            Task { @MainActor in
                guard let self, gen == self.generation else { return }
                switch result {
                case .success(let message):
                    if self.status != .connected { self.status = .connected }
                    switch message {
                    case .data(let d): self.view?.feed(byteArray: ArraySlice([UInt8](d)))
                    case .string(let s):
                        if s.hasPrefix("{"), let v = try? JSONValue.parse(Data(s.utf8)), v["type"]?.string == "error" {
                            self.status = .closed(v["message"]?.string ?? "The server refused the terminal")
                        } else {
                            self.view?.feed(text: s)
                        }
                    @unknown default: break
                    }
                    self.receive(task, gen: gen)
                case .failure:
                    if case .closed = self.status { return }
                    let code = task.closeCode
                    self.status = .closed(code == .normalClosure ? "Shell exited. Tap ↻ to start a new one." : "Disconnected. Tap ↻ to reconnect.")
                }
            }
        }
    }

    func send(_ bytes: ArraySlice<UInt8>) {
        socket?.send(.data(Data(bytes))) { _ in }
    }

    func resize(cols: Int, rows: Int) {
        guard cols > 0, rows > 0, cols != size.cols || rows != size.rows else { return }
        size = (cols, rows)
        socket?.send(.string(#"{"type":"resize","cols":\#(cols),"rows":\#(rows)}"#)) { _ in }
    }
}

struct TerminalHost: UIViewRepresentable {
    let connection: TerminalConnection

    func makeCoordinator() -> Coordinator { Coordinator(connection: connection) }

    func makeUIView(context: Context) -> SwiftTerm.TerminalView {
        let tv = SwiftTerm.TerminalView(frame: .zero, font: UIFont.monospacedSystemFont(ofSize: 13, weight: .regular))
        tv.terminalDelegate = context.coordinator
        tv.nativeBackgroundColor = .black
        tv.nativeForegroundColor = UIColor(white: 0.92, alpha: 1)
        connection.view = tv
        DispatchQueue.main.async { _ = tv.becomeFirstResponder() }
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
