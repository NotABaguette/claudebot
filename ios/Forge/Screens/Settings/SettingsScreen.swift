import SwiftUI
import UIKit
import UserNotifications
import ForgeCore

// Settings (/settings in the web app, More.tsx 355-678): spending and safety, approvals, the model, connections,
// Telegram, signed-in browsers and the audit log. This iPhone signs in with the app token, so it also has
// "Sign out of this iPhone" and the state of push notifications.

/// Everything the Settings screen shows, loaded together and reloaded piece by piece after a change.
@MainActor
@Observable
final class SettingsData {
    let health = Remote<Health>()
    let review = Remote<SettingsReview>()
    let rules = Remote<[SettingsRule]>()
    let provider = Remote<ProviderSettings>()
    let plan = Remote<ProviderPlanStatus>()
    let webSearch = Remote<SettingsWebSearchStatus>()
    let connections = Remote<[Connection]>()
    let telegram = Remote<TelegramSettings>()
    let sessions = Remote<[SettingsWebSession]>()
    /// Whether this iPhone may show notifications (nil until checked).
    var notifications: UNAuthorizationStatus?

    /// The open sheet.
    var sheet: SettingsSheet?
    /// A connection waiting for you to sign in (after adding or refreshing it).
    var signIn: ConnectionSignIn?

    func loadAll(_ app: AppModel) async {
        async let a: Void = loadHealth(app)
        async let b: Void = loadReview(app)
        async let c: Void = loadRules(app)
        async let d: Void = loadProvider(app)
        async let e: Void = loadWebSearch(app)
        async let f: Void = loadConnections(app)
        async let g: Void = loadTelegram(app)
        async let h: Void = loadSessions(app)
        async let i: Void = loadNotifications()
        await a; await b; await c; await d; await e; await f; await g; await h; await i
    }

    func loadHealth(_ app: AppModel) async { await health.load(app) { try await app.api.health() } }
    func loadReview(_ app: AppModel) async { await review.load(app) { try await app.api.settingsReview() } }
    func loadRules(_ app: AppModel) async { await rules.load(app) { try await app.api.settingsRules() } }
    func loadWebSearch(_ app: AppModel) async { await webSearch.load(app) { try await app.api.settingsWebSearch() } }
    func loadConnections(_ app: AppModel) async { await connections.load(app) { try await app.api.connections() } }
    func loadTelegram(_ app: AppModel) async { await telegram.load(app) { try await app.api.telegramSettings() } }
    func loadSessions(_ app: AppModel) async { await sessions.load(app) { try await app.api.settingsWebSessions() } }

    func loadProvider(_ app: AppModel) async {
        await provider.load(app) { try await app.api.providerSettings() }
        await loadPlan(app)
    }

    /// The plan's status is only asked for while a subscription token is set.
    func loadPlan(_ app: AppModel) async {
        guard provider.value?.subscription == true else {
            plan.value = nil
            plan.error = nil
            return
        }
        await plan.load(app) { try await app.api.providerPlan() }
    }

    func loadNotifications() async {
        notifications = await UNUserNotificationCenter.current().notificationSettings().authorizationStatus
    }

    /// Asks iOS for permission, then registers with Apple's push service (the server is told the device token).
    func requestNotifications() async {
        let granted = (try? await UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound, .badge])) ?? false
        if granted { UIApplication.shared.registerForRemoteNotifications() }
        await loadNotifications()
    }
}

enum SettingsSheet: Identifiable {
    case provider(ProviderSettings)
    case subscription
    case addConnection

    var id: String {
        switch self {
        case .provider: return "provider"
        case .subscription: return "subscription"
        case .addConnection: return "addConnection"
        }
    }
}

/// "Sign in to <name> to finish connecting."
struct ConnectionSignIn: Equatable {
    var name: String
    var url: URL
}

struct SettingsScreen: View {
    @Environment(AppModel.self) private var app
    @State private var data = SettingsData()

    var body: some View {
        Form {
            SettingsSafetySection(data: data)
            SettingsApprovalSections(data: data)
            SettingsModelSection(data: data)
            ConnectionsSection(data: data)
            SettingsTelegramSection(data: data)
            SettingsNotificationsSection(data: data)
            SettingsSessionsSection(data: data)
            SettingsAuditSection()
            SettingsSignOutSection()
        }
        .navigationTitle("Settings")
        .task(id: app.stamp(.settings)) { await data.loadAll(app) }
        .refreshable { await data.loadAll(app) }
        .sheet(item: $data.sheet) { sheet in
            sheetContent(sheet).environment(app)
        }
    }

    @ViewBuilder
    private func sheetContent(_ sheet: SettingsSheet) -> some View {
        switch sheet {
        case .provider(let p): SettingsProviderForm(data: data, current: p)
        case .subscription: SettingsSubscriptionForm(data: data)
        case .addConnection: AddConnectionForm(data: data)
        }
    }
}

// MARK: - Shared pieces

/// A spinner row while a part of Settings loads, or why it couldn't.
struct SettingsLoadingRow: View {
    let error: String?

    var body: some View {
        if let error {
            Label {
                Text(verbatim: error)
            } icon: {
                Image(systemName: "exclamationmark.triangle")
            }
            .font(.footnote)
            .foregroundStyle(Color.bad)
        } else {
            ProgressView().frame(maxWidth: .infinity)
        }
    }
}

/// Numbers in the spend fields, as the web app reads them (an empty field is 0).
enum SettingsNumber {
    static func text(_ d: Double) -> String {
        d == d.rounded() && abs(d) < 1e15 ? String(Int(d)) : String(d)
    }

    static func parse(_ s: String, _ key: String) throws -> Double {
        let t = s.trimmed.replacingOccurrences(of: ",", with: ".")
        if t.isEmpty { return 0 }
        guard let d = Double(t), d.isFinite, d >= 0 else {
            throw BackendError(status: 400, message: "\(key) must be a number ≥ 0")
        }
        return d
    }
}

// MARK: - Spending and safety

struct SettingsSafetySection: View {
    let data: SettingsData

    var body: some View {
        Section {
            if let h = data.health.value {
                SettingsSpendRows(health: h, data: data)
            } else {
                SettingsLoadingRow(error: data.health.error)
            }
        } header: {
            Label("Spending and safety", systemImage: "shield")
        }
    }
}

struct SettingsSpendRows: View {
    @Environment(AppModel.self) private var app
    let health: Health
    let data: SettingsData

    var body: some View {
        if health.halted == true {
            Label("Everything is stopped. Schedules, heartbeats and triggers are paused.", systemImage: "exclamationmark.octagon.fill")
                .foregroundStyle(Color.bad)
        }
        if let s = health.spend {
            if let why = s.blocked {
                Label {
                    Text(verbatim: "Spend cap reached: \(why)")
                } icon: {
                    Image(systemName: "exclamationmark.triangle.fill")
                }
                .foregroundStyle(Color.bad)
            }
            SettingsMeter(title: "Today \(Format.usd(s.dayUsd)) of \(Format.usd(s.limits.dailyUsd))", value: s.dayFraction)
            SettingsMeter(title: "This hour \(Format.usd(s.hourUsd)) of \(Format.usd(s.limits.hourlyUsd))", value: s.hourFraction)
            if s.subscriptionDayUsd > 0 {
                Text(verbatim: "Work on your Claude plan today, not counted against the caps: about \(Format.usd(s.subscriptionDayUsd))")
                    .font(.footnote)
                    .foregroundStyle(.secondary)
            }
            SettingsLimitsEditor(limits: s.limits, data: data)
        }
        killSwitch
    }

    @ViewBuilder
    private var killSwitch: some View {
        if health.halted == true {
            ActButton {
                try await app.api.resumeAll()
                await data.loadHealth(app)
                app.touch(.runs)
            } label: {
                Label("Resume everything", systemImage: "play.fill")
            }
        } else {
            ActButton(role: .destructive,
                      confirm: "Stop every run and loop, empty the queue and pause all schedules?",
                      confirmLabel: "Stop everything") {
                try await app.api.stopAll()
                await data.loadHealth(app)
                app.touch(.runs)
            } label: {
                Label("Stop everything", systemImage: "stop.fill")
            }
        }
    }
}

/// "Today $1.20 of $20.00" over an ember meter.
struct SettingsMeter: View {
    let title: String
    let value: Double

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(verbatim: title).font(.subheadline)
            ProgressView(value: value).tint(Color.ember)
        }
        .padding(.vertical, 2)
    }
}

/// The caps, as typed: kept while the screen reloads, like the web form.
struct SettingsLimitsEditor: View {
    @Environment(AppModel.self) private var app
    let data: SettingsData
    @State private var daily: String
    @State private var hourly: String
    @State private var runs: String

    init(limits: SpendLimits, data: SettingsData) {
        self.data = data
        _daily = State(initialValue: SettingsNumber.text(limits.dailyUsd))
        _hourly = State(initialValue: SettingsNumber.text(limits.hourlyUsd))
        _runs = State(initialValue: String(limits.maxConcurrentRuns))
    }

    var body: some View {
        LabeledContent("Daily cap $") { numberField($daily, decimals: true) }
        LabeledContent("Hourly cap $") { numberField($hourly, decimals: true) }
        LabeledContent("Runs at once") { numberField($runs, decimals: false) }
        ActButton("Save") { try await save() }
    }

    private func numberField(_ text: Binding<String>, decimals: Bool) -> some View {
        TextField("0", text: text)
            .keyboardType(decimals ? .decimalPad : .numberPad)
            .multilineTextAlignment(.trailing)
            .frame(maxWidth: 120)
    }

    private func save() async throws {
        let dailyUsd = try SettingsNumber.parse(daily, "dailyUsd")
        let hourlyUsd = try SettingsNumber.parse(hourly, "hourlyUsd")
        let concurrent = try SettingsNumber.parse(runs, "maxConcurrentRuns")
        let limits = SpendLimits(dailyUsd: dailyUsd, hourlyUsd: hourlyUsd, maxConcurrentRuns: Int(min(concurrent, 1000)))
        try await app.api.setLimits(limits)
        app.show("Saved")
        await data.loadHealth(app)
    }
}

// MARK: - Telegram

/// The code to send the bot after connecting or pairing again.
struct SettingsTelegramPairing: Equatable {
    var code: String
    var link: String?
}

struct SettingsTelegramSection: View {
    @Environment(AppModel.self) private var app
    let data: SettingsData
    @State private var token = ""
    @State private var pairing: SettingsTelegramPairing?

    var body: some View {
        Section {
            if let t = data.telegram.value {
                if t.configured {
                    configuredRows(t)
                } else {
                    setupRows
                }
                if let pairing {
                    SettingsPairingCard(pairing: pairing)
                }
            } else {
                SettingsLoadingRow(error: data.telegram.error)
            }
        } header: {
            Label("Telegram", systemImage: "paperplane")
        }
    }

    @ViewBuilder
    private func configuredRows(_ t: TelegramSettings) -> some View {
        HStack(spacing: 6) {
            Text(verbatim: "@" + (t.bot ?? ""))
            Pill(t.paired ? "Paired" : "Not paired", tint: t.paired ? Color.ok : Color.warn)
            Spacer(minLength: 8)
            Text(verbatim: t.linksLine).font(.footnote).foregroundStyle(.secondary)
        }
        ActButton("Pair again", confirm: "Forget the paired Telegram account? You'll get a new pairing code.", confirmLabel: "Pair again") {
            let r = try await app.api.pairTelegramAgain()
            if let code = r.pairCode { pairing = SettingsTelegramPairing(code: code, link: "https://t.me/" + (t.bot ?? "")) }
            data.telegram.value = r
        }
        ActButton("Turn off", role: .destructive, confirm: "Turn Telegram off?", confirmLabel: "Turn off") {
            pairing = nil
            data.telegram.value = try await app.api.turnOffTelegram()
        }
    }

    @ViewBuilder
    private var setupRows: some View {
        Text(verbatim: "Talk to your bots from Telegram. Create a bot with @BotFather and paste its token.")
            .font(.footnote)
            .foregroundStyle(.secondary)
        SecureField("123456789:AA…", text: $token)
            .font(.body.monospaced())
            .textInputAutocapitalization(.never)
            .autocorrectionDisabled()
        ActButton("Connect") {
            let r = try await app.api.connectTelegram(token: token)
            token = ""
            if let code = r.pairCode { pairing = SettingsTelegramPairing(code: code, link: r.pairingLink) }
            data.telegram.value = r
        }
        .disabled(token.trimmed.isEmpty)
    }
}

/// "Open https://t.me/<bot> and send: /start <code>"
struct SettingsPairingCard: View {
    @Environment(AppModel.self) private var app
    let pairing: SettingsTelegramPairing

    private var command: String { "/start " + pairing.code }

    private var openLine: AttributedString {
        guard let link = pairing.link, let url = URL(string: link) else { return AttributedString("Send this to your bot:") }
        var linked = AttributedString(link)
        linked.link = url
        return AttributedString("Open ") + linked + AttributedString(" and send:")
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(openLine).font(.subheadline)
            HStack {
                Text(verbatim: command)
                    .font(.body.monospaced())
                    .textSelection(.enabled)
                Spacer()
                Button {
                    Clipboard.copy(command, app)
                } label: {
                    Image(systemName: "doc.on.doc")
                }
                .buttonStyle(.borderless)
                .accessibilityLabel("Copy")
            }
            .padding(10)
            .background(Color.secondary.opacity(0.12), in: RoundedRectangle(cornerRadius: 8))
        }
        .padding(.vertical, 4)
        .listRowBackground(Color.ember.opacity(0.08))
    }
}

// MARK: - Notifications (this iPhone only)

struct SettingsNotificationsSection: View {
    @Environment(\.openURL) private var openURL
    let data: SettingsData

    var body: some View {
        Section {
            if let h = data.health.value {
                HStack {
                    Text("Your server")
                    Spacer()
                    Pill(h.push ? "Can notify" : "No push key", tint: h.push ? Color.ok : Color.warn)
                }
            }
            permissionRow
        } header: {
            Label("Notifications", systemImage: "bell")
        } footer: {
            Text(verbatim: footer)
        }
    }

    private var footer: String {
        if data.health.value?.push == false {
            return "Your server has no Apple push key (APNS_KEY_P8), so it can't notify this iPhone. Everything still syncs when you open the app."
        }
        return "Forge tells this iPhone when a run finishes or something waits for your approval."
    }

    @ViewBuilder
    private var permissionRow: some View {
        switch data.notifications {
        case .some(.authorized), .some(.provisional), .some(.ephemeral):
            HStack {
                Text("This iPhone")
                Spacer()
                Pill("Allowed", tint: Color.ok)
            }
        case .some(.denied):
            HStack {
                Text("This iPhone")
                Spacer()
                Pill("Off", tint: Color.warn)
            }
            Button("Open iOS Settings") {
                if let url = URL(string: UIApplication.openSettingsURLString) { openURL(url) }
            }
        case .some(.notDetermined):
            ActButton("Allow notifications") { await data.requestNotifications() }
        default:
            EmptyView()
        }
    }
}

// MARK: - Signed-in browsers

struct SettingsSessionsSection: View {
    let data: SettingsData

    var body: some View {
        Section {
            if let list = data.sessions.value {
                if list.isEmpty {
                    Text("No browser is signed in.").font(.footnote).foregroundStyle(.secondary)
                }
                ForEach(list) { s in
                    SettingsSessionRow(session: s, data: data)
                }
            } else {
                SettingsLoadingRow(error: data.sessions.error)
            }
        } header: {
            Label("Signed-in browsers", systemImage: "key")
        }
    }
}

struct SettingsSessionRow: View {
    @Environment(AppModel.self) private var app
    let session: SettingsWebSession
    let data: SettingsData

    private var line: String {
        let active = "active " + Format.ago(session.lastSeen)
        guard let ip = session.ip, !ip.isEmpty else { return active }
        return ip + " · " + active
    }

    var body: some View {
        HStack {
            VStack(alignment: .leading, spacing: 2) {
                HStack(spacing: 6) {
                    Text(verbatim: session.browser)
                    if session.current { Pill("This browser", tint: Color.ok) }
                }
                Text(verbatim: line).font(.caption).foregroundStyle(.secondary)
            }
            Spacer(minLength: 8)
            if !session.current {
                ActButton("Sign out", role: .destructive) {
                    try await app.api.signOutWebSession(id: session.id)
                    await data.loadSessions(app)
                }
                .buttonStyle(.borderless)
            }
        }
    }
}

// MARK: - Audit log

struct SettingsAuditSection: View {
    @Environment(AppModel.self) private var app
    @State private var file: URL?

    var body: some View {
        Section {
            ActButton {
                try await export()
            } label: {
                Label("Export CSV", systemImage: "square.and.arrow.down")
            }
            if let file {
                ShareLink(item: file) {
                    Label("Share forge-audit.csv", systemImage: "square.and.arrow.up")
                }
            }
        } header: {
            Label("Audit log", systemImage: "arrow.down.circle")
        } footer: {
            Text("Every command, file change, approval and settings change, with who did it and when.")
        }
    }

    /// Downloads the log and keeps it as a file to share or save to Files.
    private func export() async throws {
        let csv = try await app.api.auditCSV()
        let url = FileManager.default.temporaryDirectory.appendingPathComponent("forge-audit.csv")
        try csv.write(to: url, options: .atomic)
        file = url
    }
}

// MARK: - Sign out

struct SettingsSignOutSection: View {
    @Environment(AppModel.self) private var app

    var body: some View {
        Section {
            ActButton("Sign out of this iPhone", role: .destructive,
                      confirm: "Sign out of this iPhone?\n\nTo sign in again you need your server's address and app token.",
                      confirmLabel: "Sign out") {
                app.signOut()
            }
        }
    }
}
