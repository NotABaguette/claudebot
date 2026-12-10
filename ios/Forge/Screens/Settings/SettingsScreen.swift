import SwiftUI
import UIKit
import UserNotifications
import ForgeCore

// Settings (/settings in the web app, More.tsx 355-678), as an index of subpages like the iOS Settings app: each row
// shows its live value and pushes its page (Spending and safety, Approvals, Model, Connections, Telegram,
// Notifications, Signed-in browsers, Audit log). This iPhone signs in with the app token, so the index also has
// "Sign out of this iPhone". The kill switch sits at the top while work is running, and a banner replaces it while
// everything is stopped.
//
// One pattern on every page: `Section("Sentence case")` headers with no icons or buttons, explanations in footers
// (longer ones behind an `InfoButton`), adding from the toolbar `+`, row actions as swipes and context menus,
// destructive actions through a confirmation dialog, editing saved with a dirty-gated toolbar Save.

/// Everything the Settings pages show, loaded together and reloaded piece by piece after a change. The index owns
/// it and hands it to each page, so values stay in step as you go back and forth.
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
    /// How many runs are running or queued (the kill switch shows at the top of the index while any are).
    let working = Remote<Int>()
    /// Whether this iPhone may show notifications (nil until checked).
    var notifications: UNAuthorizationStatus?

    /// The open sheet (on the Model and Connections pages).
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
        async let j: Void = loadWorking(app)
        await a; await b; await c; await d; await e; await f; await g; await h; await i; await j
    }

    func loadHealth(_ app: AppModel) async { await health.load(app) { try await app.api.health() } }
    func loadReview(_ app: AppModel) async { await review.load(app) { try await app.api.settingsReview() } }
    func loadRules(_ app: AppModel) async { await rules.load(app) { try await app.api.settingsRules() } }
    func loadWebSearch(_ app: AppModel) async { await webSearch.load(app) { try await app.api.settingsWebSearch() } }
    func loadConnections(_ app: AppModel) async { await connections.load(app) { try await app.api.connections() } }
    func loadTelegram(_ app: AppModel) async { await telegram.load(app) { try await app.api.telegramSettings() } }
    func loadSessions(_ app: AppModel) async { await sessions.load(app) { try await app.api.settingsWebSessions() } }

    func loadWorking(_ app: AppModel) async {
        await working.load(app) {
            try await app.api.runs(chatId: nil).filter { ["running", "queued", "waiting"].contains($0.status) }.count
        }
    }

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
        let status = await UNUserNotificationCenter.current().notificationSettings().authorizationStatus
        withMotion(Motion.smooth) { notifications = status }
    }

    /// Asks iOS for permission, then registers with Apple's push service (the server is told the device token).
    func requestNotifications() async {
        let granted = (try? await UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound, .badge])) ?? false
        if granted { UIApplication.shared.registerForRemoteNotifications() }
        await loadNotifications()
    }

    /// The kill switch, and what it changes on screen.
    func stopEverything(_ app: AppModel) async throws {
        let stopped = try await app.api.stopAll()
        app.show(stopped == 0 ? "Everything is stopped" : "Stopped \(stopped) run\(stopped == 1 ? "" : "s")", kind: .success)
        await loadHealth(app)
        await loadWorking(app)
        app.touch(.runs)
    }

    func resumeEverything(_ app: AppModel) async throws {
        try await app.api.resumeAll()
        app.show("Resumed", kind: .success)
        await loadHealth(app)
        app.touch(.runs)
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

// MARK: - The index

struct SettingsScreen: View {
    @Environment(AppModel.self) private var app
    @State private var data = SettingsData()

    var body: some View {
        Form {
            SettingsKillSwitchSection(data: data)
            Section {
                NavigationLink { SettingsSpendingPage(data: data) } label: {
                    SettingsRow("Spending and safety", icon: "gauge.with.dots.needle.33percent", color: .ember, value: spendValue)
                }
                NavigationLink { SettingsApprovalsPage(data: data) } label: {
                    SettingsRow("Approvals", icon: "checkmark.shield.fill", color: .orange, value: rulesValue)
                }
            }
            Section {
                NavigationLink { SettingsModelPage(data: data) } label: {
                    SettingsRow("Model", icon: "cpu", color: .indigo, value: modelValue)
                }
                NavigationLink { ConnectionsPage(data: data) } label: {
                    SettingsRow("Connections", icon: "powerplug.fill", color: .blue, value: connectionsValue)
                }
                NavigationLink { SettingsTelegramPage(data: data) } label: {
                    SettingsRow("Telegram", icon: "paperplane.fill", color: .cyan, value: telegramValue)
                }
            }
            Section {
                NavigationLink { SettingsNotificationsPage(data: data) } label: {
                    SettingsRow("Notifications", icon: "bell.badge.fill", color: .red, value: notificationsValue)
                }
                NavigationLink { SettingsSessionsPage(data: data) } label: {
                    SettingsRow("Signed-in browsers", icon: "key.fill", color: .gray, value: sessionsValue)
                }
                NavigationLink { SettingsAuditPage() } label: {
                    SettingsRow("Audit log", icon: "list.bullet.rectangle.portrait.fill", color: .teal)
                }
            }
            SettingsSignOutSection()
        }
        .navigationTitle("Settings")
        .task(id: app.stamp(.settings)) { await data.loadAll(app) }
        .refreshable { await data.loadAll(app) }
    }

    // MARK: Row values (nil while loading: the row shows a redacted placeholder)

    private var spendValue: SettingsValue {
        if data.health.value?.halted == true { return .text("Stopped", tone: .bad) }
        guard let health = data.health.value else { return .pending(data.health.error, sample: "$0.00 of $20.00") }
        guard let s = health.spend else { return .text("") }
        if s.blocked != nil { return .text("Cap reached", tone: .bad) }
        return .text(s.limits.dailyUsd > 0 ? "\(Format.usd(s.dayUsd)) of \(Format.usd(s.limits.dailyUsd))" : "\(Format.usd(s.dayUsd)) today")
    }

    private var rulesValue: SettingsValue {
        guard let rules = data.rules.value else { return .pending(data.rules.error, sample: "2 rules") }
        return .text(rules.isEmpty ? "No rules" : "\(rules.count) rule\(rules.count == 1 ? "" : "s")")
    }

    private var modelValue: SettingsValue {
        guard let p = data.provider.value else { return .pending(data.provider.error, sample: "Anthropic") }
        return p.hasKey ? .text(p.kind.label) : .text("No key", tone: .bad)
    }

    private var connectionsValue: SettingsValue {
        guard let list = data.connections.value else { return .pending(data.connections.error, sample: "3 connected") }
        let review = list.reduce(0) { $0 + $1.needsReview }
        if review > 0 { return .text("\(review) to review", tone: .warn) }
        if list.contains(where: { $0.status == "needs_auth" }) { return .text("Sign-in needed", tone: .warn) }
        let on = list.filter(\.enabled).count
        return .text(list.isEmpty ? "None" : "\(on) connected")
    }

    private var telegramValue: SettingsValue {
        guard let t = data.telegram.value else { return .pending(data.telegram.error, sample: "@forge_bot") }
        if !t.configured { return .text("Off") }
        return t.paired ? .text("@" + (t.bot ?? "")) : .text("Not paired", tone: .warn)
    }

    private var notificationsValue: SettingsValue {
        switch data.notifications {
        case .some(.authorized), .some(.provisional), .some(.ephemeral):
            return data.health.value?.push == false ? .text("No push key", tone: .warn) : .text("On")
        case .some(.denied): return .text("Off")
        case .some(.notDetermined): return .text("Not set up")
        default: return .pending(nil, sample: "On")
        }
    }

    private var sessionsValue: SettingsValue {
        guard let list = data.sessions.value else { return .pending(data.sessions.error, sample: "2") }
        return .text("\(list.count)")
    }
}

/// What a Settings index row shows on its trailing side.
enum SettingsValue: Equatable {
    case text(String, tone: Tone = .neutral)
    /// Still loading (a redacted sample) or failed (an alert glyph).
    case pending(String?, sample: String)
}

/// One index row: a coloured glyph tile, the title and the page's live value, as the iOS Settings app draws it.
/// `LabeledContent` stacks the value under the title at accessibility sizes.
struct SettingsRow: View {
    let title: String
    let icon: String
    let color: Color
    var value: SettingsValue?

    init(_ title: String, icon: String, color: Color, value: SettingsValue? = nil) {
        self.title = title; self.icon = icon; self.color = color; self.value = value
    }

    var body: some View {
        LabeledContent {
            valueView
        } label: {
            Label {
                Text(title).foregroundStyle(.primary)
            } icon: {
                SettingsIcon(symbol: icon, color: color)
            }
        }
        .accessibilityElement(children: .combine)
    }

    @ViewBuilder
    private var valueView: some View {
        switch value {
        case .text(let text, let tone):
            Text(text)
                .foregroundStyle(tone == .neutral ? Color.secondary : tone.text)
                .monospacedDigit()
                .lineLimit(1)
                .contentTransition(.numericText())
                .motion(Motion.snappy, value: text)
        case .pending(let error, let sample):
            if error != nil {
                Image(systemName: "exclamationmark.triangle.fill")
                    .foregroundStyle(Color.warn)
                    .accessibilityLabel("Couldn't load")
            } else {
                Text(sample).redacted(reason: .placeholder).shimmering().accessibilityLabel("Loading")
            }
        case nil:
            EmptyView()
        }
    }
}

/// The rounded colour tile behind a Settings glyph; grows with Dynamic Type, capped.
struct SettingsIcon: View {
    let symbol: String
    let color: Color
    @ScaledMetric(relativeTo: .body) private var side: CGFloat = 29

    var body: some View {
        let s = min(side, 40)
        Image(systemName: symbol)
            .font(.subheadline.weight(.semibold))
            .imageScale(.medium)
            .foregroundStyle(.white)
            .frame(width: s, height: s)
            .background(color.gradient, in: .forge(s * 0.24))
            .accessibilityHidden(true)
    }
}

// MARK: - The kill switch

/// At the top of the index: a red banner with Resume while everything is stopped, or "Stop everything" while runs
/// are running or queued. Nothing otherwise (the switch is always on the Spending and safety page).
struct SettingsKillSwitchSection: View {
    @Environment(AppModel.self) private var app
    let data: SettingsData

    private var halted: Bool { data.health.value?.halted == true }
    private var working: Int { data.working.value ?? 0 }

    var body: some View {
        if halted {
            SettingsHaltedSection(data: data)
        } else if working > 0 {
            Section {
                SettingsStopButton(data: data)
            } footer: {
                Text(verbatim: "\(working) run\(working == 1 ? " is" : "s are") working or queued.")
                    .contentTransition(.numericText(value: Double(working)))
            }
        }
    }
}

/// "Everything is stopped" with Resume, on `badSoft`.
struct SettingsHaltedSection: View {
    @Environment(AppModel.self) private var app
    let data: SettingsData

    var body: some View {
        Section {
            Label {
                VStack(alignment: .leading, spacing: Space.xxs) {
                    Text("Everything is stopped").font(.headline)
                    Text("Schedules, heartbeats and triggers are paused until you resume.")
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                }
            } icon: {
                Image(systemName: "exclamationmark.octagon.fill").foregroundStyle(Color.bad)
            }
            .accessibilityElement(children: .combine)
            ActButton {
                try await data.resumeEverything(app)
            } label: {
                Label("Resume everything", systemImage: "play.fill").frame(maxWidth: .infinity)
            }
            .emberProminent()
            .controlSize(.large)
            .listRowInsets(EdgeInsets(top: Space.s, leading: Space.l, bottom: Space.m, trailing: Space.l))
        }
        .listRowBackground(Color.badSoft)
        .listRowSeparator(.hidden)
    }
}

/// The full-width destructive "Stop everything" row, with its confirmation and the heavy haptic once it's done.
struct SettingsStopButton: View {
    @Environment(AppModel.self) private var app
    let data: SettingsData
    @State private var stopped = 0

    var body: some View {
        ActButton(role: .destructive,
                  confirm: "Stop everything?\n\nEvery run and loop stops, the queue empties and all schedules pause until you resume.",
                  confirmLabel: "Stop everything") {
            try await data.stopEverything(app)
            stopped += 1
        } label: {
            Label("Stop everything", systemImage: "stop.circle.fill")
                .frame(maxWidth: .infinity, alignment: .leading)
                .symbolEffect(.bounce, value: stopped)
        }
        .sensoryFeedback(.destructive, trigger: stopped)
    }
}

// MARK: - Shared pieces

/// A page's part that is loading (a redacted placeholder row) or failed (the reason with Retry).
struct SettingsPending<T>: View {
    let remote: Remote<T>
    var sample = "Loading this part of Settings"

    var body: some View {
        if let error = remote.error {
            InlineErrorRow(message: error) { await remote.retry() }
        } else {
            Text(sample).skeleton()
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

// MARK: - Sign out

struct SettingsSignOutSection: View {
    @Environment(AppModel.self) private var app
    @State private var asking = false

    var body: some View {
        Section {
            Button("Sign out of this iPhone", role: .destructive) { asking = true }
                .frame(maxWidth: .infinity)
                .confirmDestructive("Sign out of this iPhone?", isPresented: $asking, actionLabel: "Sign out",
                                    message: "To sign in again you need your server's address and app token.") {
                    app.signOut()
                }
        }
    }
}
