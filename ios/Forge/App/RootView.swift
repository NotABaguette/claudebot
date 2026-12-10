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
                ProgressView().controlSize(.large)
            case .signedOut:
                LoginScreen()
            case .signedIn:
                MainTabs()
            }
        }
        // The toast is drawn in a window above everything, sheets included.
        .background(ToastWindowInstaller(app: app).frame(width: 0, height: 0))
    }
}

/// Chats, Build, Activity (with what waits for you) and More: the web app's bottom tabs.
struct MainTabs: View {
    @Environment(AppModel.self) private var app
    /// Zoom navigation transitions (`.zoomSource(id:)` / `.zoomIn(id:)`) share this namespace.
    @Namespace private var zoom

    var body: some View {
        @Bindable var app = app
        TabView(selection: $app.tab) {
            NavigationStack(path: $app.chatsPath) { ChatListScreen().routes() }
                .environment(\.zoomNS, zoom)
                .tabItem { Label("Chats", systemImage: "bubble.left.and.bubble.right") }
                .tag(AppTab.chats)
            NavigationStack(path: $app.buildPath) { BuilderScreen(teamId: nil).routes() }
                .environment(\.zoomNS, zoom)
                .tabItem { Label("Build", systemImage: "hammer") }
                .tag(AppTab.build)
            NavigationStack(path: $app.activityPath) { ActivityScreen().routes() }
                .environment(\.zoomNS, zoom)
                .tabItem { Label("Activity", systemImage: "bolt.horizontal.circle") }
                .badge(app.approvals.count)
                .tag(AppTab.activity)
            NavigationStack(path: $app.morePath) { MoreScreen().routes() }
                .environment(\.zoomNS, zoom)
                .tabItem { Label("More", systemImage: "square.grid.2x2") }
                .tag(AppTab.more)
        }
    }
}

/// Sign in with your server's address and app token, or a pairing link.
struct LoginScreen: View {
    @Environment(AppModel.self) private var app
    @State private var server = "https://"
    @State private var token = ""
    @State private var busy = false
    @State private var error: String?

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    VStack(alignment: .leading, spacing: 10) {
                        BrandMark(size: 64)
                        Text("Your team of bots, always on.").font(.title2.bold())
                        Text("Describe what you need. Forge lines up the right bots, gives them a machine and keeps them working while you're away.")
                            .foregroundStyle(.secondary)
                    }
                    .padding(.vertical, 6)
                }
                if let reason = app.signedOutReason {
                    Section { Label(reason, systemImage: "exclamationmark.triangle").foregroundStyle(Color.warn) }
                }
                Section {
                    TextField("https://forge.example.com", text: $server)
                        .keyboardType(.URL).textContentType(.URL)
                        .textInputAutocapitalization(.never).autocorrectionDisabled()
                    SecureField("App token", text: $token)
                        .textContentType(.password)
                        .font(.body.monospaced())
                } header: {
                    Text("Sign in to Forge")
                } footer: {
                    Text("Use your server's app token. It's APP_TOKEN in /etc/forge/forge.env.")
                }
                if let error {
                    Section { Text(error).foregroundStyle(Color.bad) }
                }
                Section {
                    Button {
                        signIn()
                    } label: {
                        HStack {
                            Text("Sign in").bold()
                            Spacer()
                            if busy { ProgressView() }
                        }
                    }
                    .disabled(busy || token.trimmed.isEmpty || URL(string: server.trimmed)?.host == nil)
                    Button("Paste a pairing link") { pastePairing() }
                        .disabled(busy)
                }
            }
            .navigationTitle("Forge")
        }
    }

    private func signIn() {
        guard let url = URL(string: server.trimmed) else { return }
        go(BackendConfig(baseURL: url, token: token.trimmed))
    }

    /// forge://pair?url=<server>&token=<APP_TOKEN>
    private func pastePairing() {
        guard let text = UIPasteboard.general.string, let cfg = BackendConfig.fromPairing(text.trimmed) else {
            error = "Copy a pairing link first (forge://pair?url=…&token=…)."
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
