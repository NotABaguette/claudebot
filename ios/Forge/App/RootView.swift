import SwiftUI
import UIKit
import ForgeCore

/// Sign-in or the app. Toasts are shown by `ToastWindow`.
struct RootView: View {
    @Environment(AppModel.self) private var app

    var body: some View {
        Group {
            switch app.auth {
            case .checking:
                CheckingView()
            case .signedOut:
                LoginScreen()
            case .signedIn:
                MainTabs()
            }
        }
        .motion(Motion.fade, value: app.auth)
        // The toast is drawn in a window above everything, sheets included.
        .background(ToastWindowInstaller(app: app).frame(width: 0, height: 0))
    }
}

/// While the saved sign-in is checked: the brand mark, as on launch, and a small spinner only if it takes a while.
private struct CheckingView: View {
    @State private var slow = false

    var body: some View {
        VStack(spacing: Space.xl) {
            BrandMark(size: 72)
            ProgressView()
                .opacity(slow ? 1 : 0)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(Color(.systemBackground))
        .motion(Motion.fade, value: slow)
        .task {
            try? await Task.sleep(for: .milliseconds(600))
            slow = true
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("Forge, signing in")
    }
}

/// Chats, Build, Activity (with what waits for you) and More: the web app's bottom tabs. Tab switches have no
/// custom animation and no haptic.
struct MainTabs: View {
    @Environment(AppModel.self) private var app
    /// Zoom navigation transitions (`.zoomSource(id:)` / `.zoomIn(id:)`) share this namespace.
    @Namespace private var zoom

    var body: some View {
        @Bindable var app = app
        TabView(selection: $app.tab) {
            Tab("Chats", systemImage: "bubble.left.and.bubble.right", value: AppTab.chats) {
                NavigationStack(path: $app.chatsPath) { ChatListScreen().routes() }
                    .environment(\.zoomNS, zoom)
            }
            Tab("Build", systemImage: "hammer", value: AppTab.build) {
                NavigationStack(path: $app.buildPath) { BuilderScreen(teamId: nil).routes() }
                    .environment(\.zoomNS, zoom)
            }
            Tab("Activity", systemImage: "bolt.horizontal.circle", value: AppTab.activity) {
                NavigationStack(path: $app.activityPath) { ActivityScreen().routes() }
                    .environment(\.zoomNS, zoom)
            }
            .badge(app.approvals.count)
            Tab("More", systemImage: "square.grid.2x2", value: AppTab.more) {
                NavigationStack(path: $app.morePath) { MoreScreen().routes() }
                    .environment(\.zoomNS, zoom)
            }
        }
        .modifier(LiquidGlassTabs())
    }
}

/// iOS 26: the tab bar shrinks while you scroll down, and a one-line strip above it says what is working and what
/// waits for you (it opens Activity). iOS 18 has neither; the Activity badge covers it.
private struct LiquidGlassTabs: ViewModifier {
    @Environment(AppModel.self) private var app

    func body(content: Content) -> some View {
        if #available(iOS 26.1, *) {
            content
                .tabBarMinimizeBehavior(.onScrollDown)
                .tabViewBottomAccessory(isEnabled: LiveWork(app: app).isShown) {
                    LiveWorkAccessory()
                }
        } else if #available(iOS 26, *) {
            content.tabBarMinimizeBehavior(.onScrollDown)
        } else {
            content
        }
    }
}

/// What is working right now and what waits for you.
private struct LiveWork {
    let working: Int
    let waiting: Int

    @MainActor init(app: AppModel) {
        working = app.chats.filter { $0.busy == true }.count
        waiting = app.approvals.count
    }

    var isShown: Bool { working > 0 || waiting > 0 }

    var line: String {
        var parts: [String] = []
        if working > 0 { parts.append(working == 1 ? "1 chat working" : "\(working) chats working") }
        if waiting > 0 { parts.append("\(waiting) waiting on you") }
        return parts.joined(separator: " · ")
    }
}

/// The iOS 26 bottom accessory: "2 chats working · 1 waiting on you".
private struct LiveWorkAccessory: View {
    @Environment(AppModel.self) private var app
    @Environment(\.accessibilityReduceMotion) private var reduce

    var body: some View {
        let live = LiveWork(app: app)
        Button {
            app.tab = live.waiting > 0 ? .activity : .chats
        } label: {
            HStack(spacing: Space.s) {
                Image(systemName: live.waiting > 0 ? "checkmark.shield.fill" : "circle.fill")
                    .imageScale(live.waiting > 0 ? .medium : .small)
                    .foregroundStyle(Color.ember)
                    .symbolEffect(.pulse, isActive: live.waiting == 0 && !reduce)
                Text(live.line)
                    .font(.subheadline.weight(.medium))
                    .monospacedDigit()
                    .contentTransition(.numericText(value: Double(live.working * 100 + live.waiting)))
                    .lineLimit(1)
                Spacer(minLength: 0)
                Image(systemName: "chevron.right").font(.footnote.weight(.semibold)).foregroundStyle(.tertiary)
            }
            .padding(.horizontal, Space.l)
            .frame(maxHeight: .infinity)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .motion(Motion.snappy, value: live.line)
        .accessibilityLabel(live.line)
        .accessibilityHint(live.waiting > 0 ? "Opens Activity" : "Opens Chats")
    }
}

/// Sign in with your server's address and app token, or a pairing link.
struct LoginScreen: View {
    @Environment(AppModel.self) private var app
    @State private var server = ""
    @State private var token = ""
    @State private var busy = false
    @State private var error: String?
    @FocusState private var field: Field?

    private enum Field { case server, token }

    /// The address as typed, with https:// added when it has no scheme.
    private var serverURL: URL? {
        var s = server.trimmed
        guard !s.isEmpty else { return nil }
        if !s.contains("://") { s = "https://" + s }
        guard let url = URL(string: s), url.host != nil else { return nil }
        return url
    }

    private var canSignIn: Bool { !busy && !token.trimmed.isEmpty && serverURL != nil }

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    hero
                        .frame(maxWidth: .infinity)
                        .listRowBackground(Color.clear)
                        .listRowInsets(EdgeInsets(top: Space.l, leading: Space.l, bottom: Space.s, trailing: Space.l))
                }
                if let reason = app.signedOutReason {
                    Section {
                        Label(reason, systemImage: "exclamationmark.triangle.fill").foregroundStyle(Color.warn)
                    }
                }
                Section {
                    TextField("Server", text: $server, prompt: Text(verbatim: "forge.example.com"))
                        .keyboardType(.URL).textContentType(.URL)
                        .textInputAutocapitalization(.never).autocorrectionDisabled()
                        .focused($field, equals: .server)
                        .submitLabel(.next)
                        .onSubmit { field = .token }
                    SecureField("App token", text: $token)
                        .textContentType(.password)
                        .font(.body.monospaced())
                        .focused($field, equals: .token)
                        .submitLabel(.go)
                        .onSubmit { if canSignIn { signIn() } }
                } header: {
                    Text("Sign in to Forge")
                } footer: {
                    Text("Find the app token in your server's /etc/forge/forge.env (APP_TOKEN).")
                }
                if let error {
                    Section {
                        Label(error, systemImage: "exclamationmark.triangle.fill")
                            .font(.subheadline)
                            .foregroundStyle(Color.bad)
                    }
                    .transition(.opacity)
                }
                Section {
                    PasteButton(payloadType: String.self) { strings in
                        Task { @MainActor in pastePairing(strings.first ?? "") }
                    }
                    .disabled(busy)
                    .frame(maxWidth: .infinity)
                    .listRowBackground(Color.clear)
                } footer: {
                    Text("Or paste a pairing link (forge://pair?…) from your server.")
                        .frame(maxWidth: .infinity)
                        .multilineTextAlignment(.center)
                }
            }
            .scrollDismissesKeyboard(.interactively)
            .motion(Motion.smooth, value: error)
            .forgeBar(.bottom) {
                Button {
                    signIn()
                } label: {
                    Text("Sign in")
                        .opacity(busy ? 0 : 1)
                        .overlay { if busy { ProgressView().tint(Color.onEmber) } }
                }
                .buttonStyle(.forge(.primary, fullWidth: true))
                .disabled(!canSignIn)
                .barPadding()
            }
            .navigationBarTitleDisplayMode(.inline)
        }
    }

    private var hero: some View {
        VStack(spacing: Space.m) {
            BrandMark(size: 64)
            Text("Your team of bots, always on.")
                .font(.title2.bold())
                .multilineTextAlignment(.center)
            Text("Describe what you need. Forge lines up the right bots, gives them a machine and keeps them working while you're away.")
                .font(.subheadline)
                .foregroundStyle(.secondary)
                .multilineTextAlignment(.center)
        }
        .accessibilityElement(children: .combine)
    }

    private func signIn() {
        guard let url = serverURL else { return }
        field = nil
        go(BackendConfig(baseURL: url, token: token.trimmed))
    }

    /// forge://pair?url=<server>&token=<APP_TOKEN>. `PasteButton` reads the pasteboard without the paste prompt.
    private func pastePairing(_ text: String) {
        guard let cfg = BackendConfig.fromPairing(text.trimmed) else {
            error = "That isn't a pairing link. Copy one first (forge://pair?url=…&token=…)."
            return
        }
        server = cfg.baseURL.absoluteString
        go(cfg)
    }

    private func go(_ cfg: BackendConfig) {
        busy = true
        error = nil
        Task {
            do { try await app.signIn(cfg) } catch { self.error = app.message(error) }
            busy = false
        }
    }
}
