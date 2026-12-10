import SwiftUI
import UIKit
import UserNotifications
import ForgeCore

// Settings → Telegram, Notifications, Signed-in browsers and Audit log: the smaller pages of the index.

// MARK: - Telegram

/// The code to send the bot after connecting or pairing again.
struct SettingsTelegramPairing: Equatable {
    var code: String
    var link: String?
}

struct SettingsTelegramPage: View {
    @Environment(AppModel.self) private var app
    let data: SettingsData
    @State private var token = ""
    @State private var pairing: SettingsTelegramPairing?
    @State private var turningOff = false
    @State private var pairingAgain = false
    @FocusState private var tokenFocused: Bool

    var body: some View {
        Form {
            if let t = data.telegram.value {
                if let pairing {
                    Section {
                        SettingsPairingCard(pairing: pairing)
                    } header: {
                        Text("Pair your account")
                    }
                    .transition(.opacity)
                }
                if t.configured {
                    configured(t)
                } else {
                    setup
                }
            } else {
                Section {
                    LabeledContent("Bot", value: "@forge_bot").skeleton()
                    SettingsPending(remote: data.telegram, sample: "Paired")
                }
            }
        }
        .navigationTitle("Telegram")
        .navigationBarTitleDisplayMode(.inline)
        .scrollDismissesKeyboard(.interactively)
        .refreshable { await data.loadTelegram(app) }
        .motion(Motion.smooth, value: pairing)
        .motion(Motion.smooth, value: data.telegram.value?.configured)
        .toolbar {
            if data.telegram.value?.configured == false {
                ToolbarItem(placement: .confirmationAction) {
                    ActButton { try await connect() } label: { Text("Connect").bold() }
                        .disabled(token.trimmed.isEmpty)
                }
            }
        }
        .alert("Pair again?", isPresented: $pairingAgain) {
            Button("Pair again") { Task { _ = await app.perform { try await pairAgain() } } }
            Button("Cancel", role: .cancel) {}
        } message: {
            Text("The paired Telegram account is forgotten and you get a new pairing code.")
        }
        .confirmDestructive("Turn Telegram off?", isPresented: $turningOff, actionLabel: "Turn off",
                            message: "Your bots stop answering on Telegram. You can connect again with the bot's token.") {
            Task {
                _ = await app.perform {
                    let r = try await app.api.turnOffTelegram()
                    pairing = nil
                    withMotion(Motion.smooth) { data.telegram.value = r }
                    app.show("Telegram is off", kind: .success)
                }
            }
        }
    }

    @ViewBuilder
    private func configured(_ t: TelegramSettings) -> some View {
        Section {
            LabeledContent("Bot") { Text(verbatim: "@" + (t.bot ?? "")).textSelection(.enabled) }
            LabeledContent("Status") {
                Pill(t.paired ? "Paired" : "Not paired", tone: t.paired ? .ok : .warn).contentTransition(.opacity)
            }
            LabeledContent("Linked chats") {
                Text(verbatim: "\(t.links)").monospacedDigit().contentTransition(.numericText(value: Double(t.links)))
            }
        } footer: {
            Text("Talk to your bots from Telegram. Each chat you link there follows one Forge chat.")
        }
        Section {
            Button("Pair again") { pairingAgain = true }
                .tint(Color.emberText)
            Button("Turn off Telegram", role: .destructive) { turningOff = true }
        }
    }

    private var setup: some View {
        Section {
            SecureField("123456789:AA…", text: $token)
                .font(.body.monospaced())
                .textInputAutocapitalization(.never)
                .autocorrectionDisabled()
                .focused($tokenFocused)
                .submitLabel(.go)
                .onSubmit { if !token.trimmed.isEmpty { Task { _ = await app.perform { try await connect() } } } }
        } header: {
            Text("Bot token")
        } footer: {
            Text("Talk to your bots from Telegram. Create a bot with @BotFather and paste its token here.")
        }
    }

    private func connect() async throws {
        let r = try await app.api.connectTelegram(token: token)
        token = ""
        tokenFocused = false
        if let code = r.pairCode { pairing = SettingsTelegramPairing(code: code, link: r.pairingLink) }
        withMotion(Motion.smooth) { data.telegram.value = r }
        app.show("Connected", kind: .success)
    }

    private func pairAgain() async throws {
        let bot = data.telegram.value?.bot
        let r = try await app.api.pairTelegramAgain()
        if let code = r.pairCode { pairing = SettingsTelegramPairing(code: code, link: "https://t.me/" + (bot ?? r.bot ?? "")) }
        data.telegram.value = r
    }
}

/// "Open https://t.me/<bot> and send: /start <code>", with the command in a box and Copy.
struct SettingsPairingCard: View {
    @Environment(AppModel.self) private var app
    let pairing: SettingsTelegramPairing
    @State private var copied = false

    private var command: String { "/start " + pairing.code }

    private var openLine: AttributedString {
        guard let link = pairing.link, let url = URL(string: link) else { return AttributedString("Send this to your bot:") }
        var linked = AttributedString(link)
        linked.link = url
        return AttributedString("Open ") + linked + AttributedString(" and send:")
    }

    var body: some View {
        VStack(alignment: .leading, spacing: Space.s) {
            Text(openLine).font(.subheadline).tint(Color.emberText)
            HStack(spacing: Space.s) {
                Text(verbatim: command)
                    .font(.body.monospaced())
                    .textSelection(.enabled)
                Spacer(minLength: Space.s)
                Button {
                    Clipboard.copy(command, app)
                    copied = true
                    Task {
                        try? await Task.sleep(for: .seconds(1.5))
                        copied = false
                    }
                } label: {
                    Image(systemName: copied ? "checkmark" : "doc.on.doc")
                        .contentTransition(.symbolEffect(.replace))
                        .hitTarget()
                }
                .buttonStyle(.borderless)
                .tint(Color.emberText)
                .accessibilityLabel(copied ? "Copied" : "Copy")
            }
            .padding(.leading, Space.m)
            .background(Color.surfaceSunk, in: .forge(Radius.field))
        }
        .padding(.vertical, Space.xs)
        .listRowBackground(Color.emberSoft)
    }
}

// MARK: - Notifications (this iPhone only)

struct SettingsNotificationsPage: View {
    @Environment(\.openURL) private var openURL
    @Environment(\.scenePhase) private var scenePhase
    let data: SettingsData

    var body: some View {
        Form {
            Section {
                LabeledContent("This iPhone") { permissionPill }
                if let h = data.health.value {
                    LabeledContent("Your server") {
                        Pill(h.push ? "Can notify" : "No push key", tone: h.push ? .ok : .warn)
                    }
                }
            } footer: {
                Text(verbatim: footer)
            }
            switch data.notifications {
            case .some(.denied):
                Section {
                    Button("Open iOS Settings") {
                        if let url = URL(string: UIApplication.openSettingsURLString) { openURL(url) }
                    }
                    .tint(Color.emberText)
                } footer: {
                    Text("Notifications are off for Forge in iOS Settings.")
                }
            case .some(.notDetermined):
                Section {
                    ActButton { await data.requestNotifications() } label: {
                        Text("Allow notifications").frame(maxWidth: .infinity)
                    }
                    .emberProminent()
                    .controlSize(.large)
                    .listRowInsets(EdgeInsets())
                    .listRowBackground(Color.clear)
                }
            default:
                EmptyView()
            }
        }
        .navigationTitle("Notifications")
        .navigationBarTitleDisplayMode(.inline)
        .motion(Motion.smooth, value: data.notifications)
        .onChange(of: scenePhase) { _, phase in
            // back from iOS Settings
            if phase == .active { Task { await data.loadNotifications() } }
        }
    }

    @ViewBuilder
    private var permissionPill: some View {
        switch data.notifications {
        case .some(.authorized), .some(.provisional), .some(.ephemeral): Pill("Allowed", tone: .ok)
        case .some(.denied): Pill("Off", tone: .warn)
        case .some(.notDetermined): Pill("Not set up")
        default: Pill("Checking").skeleton()
        }
    }

    private var footer: String {
        if data.health.value?.push == false {
            return "Your server has no Apple push key (APNS_KEY_P8), so it can't notify this iPhone. Everything still syncs when you open the app."
        }
        return "Forge tells this iPhone when a run finishes or something waits for your approval."
    }
}

// MARK: - Signed-in browsers

struct SettingsSessionsPage: View {
    @Environment(AppModel.self) private var app
    let data: SettingsData
    @State private var signingOut: SettingsWebSession?

    var body: some View {
        List {
            Section {
                if let list = data.sessions.value {
                    if list.isEmpty {
                        Text("No browser is signed in.").foregroundStyle(.secondary)
                    }
                    ForEach(list) { s in
                        SettingsSessionRow(session: s)
                            .swipeActions(edge: .trailing) {
                                if !s.current {
                                    Button(role: .destructive) { signingOut = s } label: {
                                        Label("Sign out", systemImage: "rectangle.portrait.and.arrow.right")
                                    }
                                }
                            }
                            .contextMenu {
                                if !s.current {
                                    Button(role: .destructive) { signingOut = s } label: {
                                        Label("Sign out", systemImage: "rectangle.portrait.and.arrow.right")
                                    }
                                }
                            }
                    }
                } else {
                    SettingsSessionRow(session: nil).skeleton()
                    SettingsPending(remote: data.sessions, sample: "Safari on Mac")
                }
            } footer: {
                Text("Swipe a browser to sign it out. This iPhone signs in with the app token and isn't listed.")
            }
        }
        .navigationTitle("Signed-in browsers")
        .navigationBarTitleDisplayMode(.inline)
        .refreshable { await data.loadSessions(app) }
        .confirmDestructive(item: $signingOut, title: { "Sign out \($0.browser)?" }, actionLabel: "Sign out",
                            message: { _ in "It needs the app token to sign in again." }) { s in
            Task {
                let ok = await app.perform { try await app.api.signOutWebSession(id: s.id) }
                if ok {
                    withMotion(Motion.smooth) { data.sessions.value?.removeAll { $0.id == s.id } }
                    app.show("Signed out", kind: .success)
                }
                await data.loadSessions(app)
            }
        }
    }
}

/// "Safari on Mac  This browser" over "1.2.3.4 · active 2m ago". A nil session is the loading skeleton.
struct SettingsSessionRow: View {
    let session: SettingsWebSession?

    private var line: String {
        guard let session else { return "192.168.1.10 · Active 2 minutes ago" }
        let seen = Format.date(session.lastSeen)
        let active = "Active " + (seen?.formatted(.relative(presentation: .named)) ?? Format.ago(session.lastSeen))
        guard let ip = session.ip, !ip.isEmpty else { return active }
        return ip + " · " + active
    }

    var body: some View {
        VStack(alignment: .leading, spacing: Space.xxs) {
            HStack(spacing: Space.s) {
                Text(verbatim: session?.browser ?? "Safari on Mac")
                if session?.current == true { Pill("This browser", tone: .ok) }
            }
            Text(verbatim: line).font(.footnote).foregroundStyle(.secondary)
        }
        .padding(.vertical, Space.xxs)
        .accessibilityElement(children: .combine)
    }
}

// MARK: - Audit log

struct SettingsAuditPage: View {
    @Environment(AppModel.self) private var app
    @State private var file: URL?

    var body: some View {
        Form {
            Section {
                ActButton {
                    try await export()
                } label: {
                    Label(file == nil ? "Export CSV" : "Export again", systemImage: "square.and.arrow.down")
                }
                .tint(Color.emberText)
                if let file {
                    ShareLink(item: file) {
                        Label("Share forge-audit.csv", systemImage: "square.and.arrow.up")
                    }
                    .tint(Color.emberText)
                    .transition(.opacity)
                }
            } footer: {
                Text("Every command, file change, approval and settings change, with who did it and when.")
            }
        }
        .navigationTitle("Audit log")
        .navigationBarTitleDisplayMode(.inline)
        .motion(Motion.smooth, value: file)
    }

    /// Downloads the log and keeps it as a file to share or save to Files.
    private func export() async throws {
        let csv = try await app.api.auditCSV()
        let url = FileManager.default.temporaryDirectory.appendingPathComponent("forge-audit.csv")
        try csv.write(to: url, options: .atomic)
        file = url
        app.show("Exported", kind: .success)
    }
}
