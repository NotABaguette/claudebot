import SwiftUI
import UIKit
import SafariServices
import SwiftTerm
import ForgeCore

// MARK: - Commands in the chat

/// A command a bot is running right now: `$ cmd`, the live output tail, and Allow/Deny when it's risky.
struct LiveCommandView: View {
    @Environment(AppModel.self) private var model
    let command: LiveCommand

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(alignment: .firstTextBaseline, spacing: 6) {
                status
                Text("$ \(command.command)").font(.footnote.monospaced().weight(.semibold)).lineLimit(3)
            }
            if !command.output.isEmpty {
                ScrollView(.vertical) {
                    Text(command.output)
                        .font(.caption2.monospaced())
                        .foregroundStyle(.secondary)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .textSelection(.enabled)
                }
                .defaultScrollAnchor(.bottom)
                .frame(maxHeight: 160)
            }
            if case .waiting(let id, let reason) = command.approval {
                ApprovalCard(reason: reason) { allow in model.answerApproval(id: id, allow: allow) }
            } else if command.approval == .denied {
                Label("You said no", systemImage: "hand.raised").font(.caption).foregroundStyle(.secondary)
            }
        }
        .padding(10)
        .background(Color(.secondarySystemBackground), in: RoundedRectangle(cornerRadius: 12))
    }

    @ViewBuilder private var status: some View {
        if !command.finished {
            if case .waiting = command.approval {
                Image(systemName: "hand.raised.fill").foregroundStyle(.orange)
            } else {
                ProgressView().controlSize(.mini)
            }
        } else if let code = command.exitCode {
            Image(systemName: code == 0 ? "checkmark.circle.fill" : "xmark.circle.fill").foregroundStyle(code == 0 ? .green : .red)
        } else {
            Image(systemName: "minus.circle").foregroundStyle(.secondary)
        }
    }
}

struct ApprovalCard: View {
    let reason: String
    let decide: (Bool) -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Label(reason.isEmpty ? "This needs your approval" : "Risky: \(reason)", systemImage: "exclamationmark.shield")
                .font(.caption.weight(.semibold)).foregroundStyle(.orange)
            HStack {
                Button("Allow") { decide(true) }.buttonStyle(.borderedProminent)
                Button("Deny", role: .destructive) { decide(false) }.buttonStyle(.bordered)
            }
            .controlSize(.small)
        }
    }
}

/// What a bot did on the machine during a finished reply, collapsed by default.
struct MachineStepsView: View {
    let steps: [MachineStep]
    @State private var open = false

    var body: some View {
        DisclosureGroup(isExpanded: $open) {
            VStack(alignment: .leading, spacing: 8) {
                ForEach(steps) { s in StepRow(step: s) }
            }
            .padding(.top, 4)
        } label: {
            Label(summary, systemImage: "terminal").font(.caption).foregroundStyle(.secondary)
        }
        .tint(.secondary)
    }

    private var summary: String {
        let commands = steps.filter { $0.tool == "bash" }.count
        let files = steps.count - commands
        var parts: [String] = []
        if commands > 0 { parts.append("Ran \(commands) command\(commands == 1 ? "" : "s")") }
        if files > 0 { parts.append("\(commands > 0 ? "touched" : "Touched") \(files) file\(files == 1 ? "" : "s")") }
        let failed = steps.filter(\.isError).count
        return parts.joined(separator: ", ") + (failed > 0 ? " · \(failed) failed" : "")
    }
}

private struct StepRow: View {
    let step: MachineStep
    @State private var open = false

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            Button { withAnimation(.snappy) { open.toggle() } } label: {
                HStack(alignment: .firstTextBaseline, spacing: 6) {
                    Image(systemName: step.isError ? "xmark.circle" : "checkmark.circle").foregroundStyle(step.isError ? .red : .green)
                    Text(step.title).font(.caption.monospaced()).lineLimit(open ? nil : 1).multilineTextAlignment(.leading)
                    Spacer(minLength: 0)
                }
            }
            .buttonStyle(.plain)
            if open && !step.result.isEmpty {
                ScrollView(.vertical) {
                    Text(step.result).font(.caption2.monospaced()).foregroundStyle(.secondary)
                        .frame(maxWidth: .infinity, alignment: .leading).textSelection(.enabled)
                }
                .frame(maxHeight: 220)
                .padding(8)
                .background(Color(.secondarySystemBackground), in: RoundedRectangle(cornerRadius: 8))
            }
        }
    }
}

// MARK: - Terminal

/// A live shell on the team machine. tmux keeps it running when you leave; reopening picks up where you were.
struct TerminalScreen: View {
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    let chatId: String
    @State private var connection = TerminalConnection()

    var body: some View {
        NavigationStack {
            TerminalHost(connection: connection)
                .ignoresSafeArea(.container, edges: .bottom)
                .background(Color.black)
                .navigationTitle(model.chat(chatId)?.info.title ?? "Terminal")
                .navigationBarTitleDisplayMode(.inline)
                .toolbarBackground(.visible, for: .navigationBar)
                .toolbar {
                    ToolbarItem(placement: .cancellationAction) { Button("Done") { dismiss() } }
                    ToolbarItem(placement: .principal) {
                        VStack(spacing: 0) {
                            Text(model.chat(chatId)?.info.title ?? "Terminal").font(.headline).lineLimit(1)
                            Text(connection.status.label).font(.caption2).foregroundStyle(connection.status == .connected ? Color.green : Color.secondary)
                        }
                    }
                    ToolbarItem(placement: .primaryAction) {
                        Button { connection.reconnect() } label: { Image(systemName: "arrow.clockwise") }
                            .disabled(connection.status == .connecting)
                    }
                }
        }
        .onAppear {
            guard let client = model.client else { return }
            connection.start(client: client, chatId: chatId)
        }
        .onDisappear { connection.stop() }
        .preferredColorScheme(.dark)
    }
}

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
