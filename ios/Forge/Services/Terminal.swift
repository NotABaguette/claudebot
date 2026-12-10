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

    /// Keys typed in the terminal. With Control armed on the key bar, the next typed key becomes its control code
    /// (c → ^C), then Control lets go.
    func send(_ bytes: ArraySlice<UInt8>) {
        if ctrlArmed {
            ctrlArmed = false
            if bytes.count == 1, let first = bytes.first, let code = Self.control(first) {
                sendKeys([code])
                return
            }
        }
        sendKeys(Array(bytes))
    }

    /// Keys from the key bar (Escape, Tab, arrows…), sent as they are.
    func sendKeys(_ bytes: [UInt8]) {
        guard isOpen, let socket else { return }
        socket.send(.string(MachineTerminal.input(String(decoding: bytes, as: UTF8.self)))) { _ in }
    }

    /// Control is held for the next typed key (the key bar's ctrl).
    var ctrlArmed = false

    /// A key's control code: letters and @[\]^_ to 0x00-0x1F, space to NUL, ? to DEL.
    static func control(_ byte: UInt8) -> UInt8? {
        switch byte {
        case 0x61...0x7A: return byte - 0x60          // a-z
        case 0x40...0x5F: return byte - 0x40          // @ A-Z [ \ ] ^ _
        case 0x20: return 0
        case 0x3F: return 0x7F
        default: return nil
        }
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

/// The terminal's colours, the web app's: a terminal is always dark, in light mode too.
enum TerminalTheme {
    static let background: UInt32 = 0x0E0D0C
    static let foreground: UInt32 = 0xF2EEE8
    static let caret: UInt32 = 0xFF6A33
}

/// The SwiftTerm view, in the web app's colours: background #0e0d0c, text #f2eee8, cursor #ff6a33, 13 pt mono.
/// Above the (dark) keyboard sits `TerminalKeyBar`: Escape, Control, Tab, symbols and repeating arrows at 44 pt.
struct TerminalHost: UIViewRepresentable {
    let connection: TerminalConnection

    func makeCoordinator() -> Coordinator { Coordinator(connection: connection) }

    func makeUIView(context: Context) -> SwiftTerm.TerminalView {
        let font = UIFont(name: "JetBrainsMono-Regular", size: 13) ?? UIFont.monospacedSystemFont(ofSize: 13, weight: .regular)
        let tv = SwiftTerm.TerminalView(frame: .zero, font: font)
        tv.terminalDelegate = context.coordinator
        tv.nativeBackgroundColor = UIColor(rgb: TerminalTheme.background)
        tv.nativeForegroundColor = UIColor(rgb: TerminalTheme.foreground)
        tv.caretColor = UIColor(rgb: TerminalTheme.caret)
        tv.selectedTextBackgroundColor = UIColor(rgb: TerminalTheme.caret).withAlphaComponent(0x55 / 255.0)
        tv.backgroundColor = UIColor(rgb: TerminalTheme.background)
        tv.keyboardAppearance = .dark
        tv.inputAccessoryView = context.coordinator.makeKeyBar(for: tv)
        tv.accessibilityLabel = "Terminal"
        connection.view = tv
        return tv
    }

    func updateUIView(_ uiView: SwiftTerm.TerminalView, context: Context) {}

    final class Coordinator: NSObject, TerminalViewDelegate {
        let connection: TerminalConnection
        /// Keeps the key bar's SwiftUI content alive.
        private var keyHost: UIHostingController<TerminalKeyBar>?

        init(connection: TerminalConnection) { self.connection = connection }

        /// SwiftTerm's own accessory has 20 pt keys; this one replaces it.
        @MainActor
        func makeKeyBar(for tv: SwiftTerm.TerminalView) -> UIView {
            let bar = TerminalInputBar(frame: CGRect(x: 0, y: 0, width: 320, height: TerminalKeyBar.height), inputViewStyle: .keyboard)
            bar.allowsSelfSizing = false
            bar.autoresizingMask = [.flexibleWidth]
            let host = UIHostingController(rootView: TerminalKeyBar(
                connection: connection,
                applicationCursor: { [weak tv] in tv?.getTerminal().applicationCursor ?? false },
                hideKeyboard: { [weak tv] in _ = tv?.resignFirstResponder() }
            ))
            host.view.backgroundColor = .clear
            host.safeAreaRegions = []
            host.view.translatesAutoresizingMaskIntoConstraints = false
            bar.addSubview(host.view)
            NSLayoutConstraint.activate([
                host.view.leadingAnchor.constraint(equalTo: bar.leadingAnchor),
                host.view.trailingAnchor.constraint(equalTo: bar.trailingAnchor),
                host.view.topAnchor.constraint(equalTo: bar.topAnchor),
                host.view.bottomAnchor.constraint(equalTo: bar.bottomAnchor),
            ])
            keyHost = host
            return bar
        }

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

// MARK: - The key bar above the keyboard

/// The accessory's container: keyboard-style background, and the system's key click on each tap.
private final class TerminalInputBar: UIInputView, UIInputViewAudioFeedback {
    var enableInputClicksWhenVisible: Bool { true }
}

/// The keys a phone keyboard lacks: esc, ctrl (held for the next key), tab and ~ | / - scroll on the left; the
/// arrows (they repeat while held) and "hide keyboard" stay on the right. Every key is 44 pt.
struct TerminalKeyBar: View {
    static let height: CGFloat = 52

    let connection: TerminalConnection
    let applicationCursor: () -> Bool
    let hideKeyboard: () -> Void

    var body: some View {
        HStack(spacing: Space.xs) {
            ScrollView(.horizontal) {
                HStack(spacing: Space.xs) {
                    TerminalKey(label: "esc", spoken: "Escape") { send([0x1B]) }
                    TerminalKey(label: "ctrl", spoken: "Control", selected: connection.ctrlArmed) {
                        withMotion(Motion.snappy) { connection.ctrlArmed.toggle() }
                    }
                    TerminalKey(symbol: "arrow.right.to.line", spoken: "Tab") { send([0x09]) }
                    ForEach(["~", "|", "/", "-"], id: \.self) { ch in
                        TerminalKey(label: ch, spoken: ch) { send(Array(ch.utf8)) }
                    }
                }
                .padding(.leading, Space.s)
            }
            .scrollIndicators(.hidden)
            HStack(spacing: Space.xs) {
                arrow("arrow.left", "Left", app: [0x1B, 0x4F, 0x44], normal: [0x1B, 0x5B, 0x44])
                arrow("arrow.up", "Up", app: [0x1B, 0x4F, 0x41], normal: [0x1B, 0x5B, 0x41])
                arrow("arrow.down", "Down", app: [0x1B, 0x4F, 0x42], normal: [0x1B, 0x5B, 0x42])
                arrow("arrow.right", "Right", app: [0x1B, 0x4F, 0x43], normal: [0x1B, 0x5B, 0x43])
                TerminalKey(symbol: "keyboard.chevron.compact.down", spoken: "Hide keyboard", plain: true) { hideKeyboard() }
            }
            .padding(.trailing, Space.s)
        }
        .frame(height: Self.height)
        .dynamicTypeSize(...DynamicTypeSize.xxLarge)
        .environment(\.colorScheme, .dark)
    }

    private func arrow(_ symbol: String, _ name: String, app: [UInt8], normal: [UInt8]) -> some View {
        TerminalKey(symbol: symbol, spoken: "\(name) arrow", repeats: true) {
            send(applicationCursor() ? app : normal)
        }
    }

    private func send(_ bytes: [UInt8]) {
        connection.sendKeys(bytes)
    }
}

/// One key of the bar: a 44 pt rounded key that lights up while pressed (ember while Control is held). Plain keys
/// are buttons (so the left group still scrolls); arrow keys fire on touch down and repeat while held, like the
/// keyboard's delete key.
private struct TerminalKey: View {
    var label: String?
    var symbol: String?
    let spoken: String
    var selected = false
    var repeats = false
    /// No key cap (the hide-keyboard glyph).
    var plain = false
    let action: () -> Void

    @State private var held = false
    @State private var repeater: Task<Void, Never>?

    init(label: String, spoken: String, selected: Bool = false, action: @escaping () -> Void) {
        self.label = label; self.spoken = spoken; self.selected = selected; self.action = action
    }

    init(symbol: String, spoken: String, repeats: Bool = false, plain: Bool = false, action: @escaping () -> Void) {
        self.symbol = symbol; self.spoken = spoken; self.repeats = repeats; self.plain = plain; self.action = action
    }

    var body: some View {
        Group {
            if repeats {
                TerminalKeyCap(label: label, symbol: symbol, selected: selected, plain: plain, pressed: held)
                    .contentShape(Rectangle())
                    .gesture(hold)
                    .accessibilityAddTraits(.isButton)
                    .accessibilityAction { tap() }
            } else {
                Button(action: tap) {
                    TerminalKeyCap(label: label, symbol: symbol, selected: selected, plain: plain, pressed: false)
                }
                .buttonStyle(TerminalKeyStyle(label: label, symbol: symbol, selected: selected, plain: plain))
            }
        }
        .accessibilityLabel(spoken)
        .accessibilityAddTraits(selected ? .isSelected : [])
    }

    private func tap() {
        if !plain { UIDevice.current.playInputClick() }
        action()
    }

    /// Fires on touch down; again after 0.4 s, then every 70 ms until you let go.
    private var hold: some Gesture {
        DragGesture(minimumDistance: 0)
            .onChanged { _ in
                guard !held else { return }
                held = true
                tap()
                repeater = Task { @MainActor in
                    try? await Task.sleep(for: .milliseconds(400))
                    while !Task.isCancelled {
                        action()
                        try? await Task.sleep(for: .milliseconds(70))
                    }
                }
            }
            .onEnded { _ in
                held = false
                repeater?.cancel()
                repeater = nil
            }
    }
}

/// A plain key's pressed look comes from the button.
private struct TerminalKeyStyle: ButtonStyle {
    let label: String?
    let symbol: String?
    let selected: Bool
    let plain: Bool

    func makeBody(configuration: Configuration) -> some View {
        TerminalKeyCap(label: label, symbol: symbol, selected: selected, plain: plain, pressed: configuration.isPressed)
    }
}

/// The drawn key: a white glyph on a translucent cap, brighter while pressed, ember while selected.
private struct TerminalKeyCap: View {
    let label: String?
    let symbol: String?
    let selected: Bool
    let plain: Bool
    let pressed: Bool
    @Environment(\.accessibilityReduceMotion) private var reduce

    var body: some View {
        Group {
            if let symbol {
                Image(systemName: symbol).font(.body.weight(.medium))
            } else if let label {
                Text(verbatim: label).font(.callout.monospaced().weight(.medium))
            }
        }
        .foregroundStyle(selected ? Color.onEmber : Color.white)
        .padding(.horizontal, (label?.count ?? 0) > 1 ? Space.s : 0)
        .frame(minWidth: 44, minHeight: 44)
        .background {
            if !plain || pressed {
                RoundedRectangle.forge(Radius.chip)
                    .fill(selected ? Color.ember : Color.white.opacity(pressed ? 0.34 : 0.14))
            }
        }
        .scaleEffect(pressed && !reduce ? 0.94 : 1)
        .motion(Motion.snappy, value: pressed)
        .motion(Motion.snappy, value: selected)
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

