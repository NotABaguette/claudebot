import SwiftUI
import ForgeCore

/// A chat's automations (the web app's /chats/:id/automations): the heartbeat, schedules and webhook triggers.
struct AutomationsScreen: View {
    let chatId: String
    @Environment(AppModel.self) private var app
    @State private var heartbeat = Remote<Heartbeat>()
    @State private var schedules = Remote<[ScheduleRow]>()
    @State private var triggers = Remote<[TriggerRow]>()
    @State private var sheet: AutomationSheet?

    var body: some View {
        List {
            AutomationHeartbeatSection(chatId: chatId, remote: heartbeat, onChecklist: { sheet = .checklist })
            AutomationSchedulesSection(remote: schedules)
            AutomationTriggersSection(chatId: chatId, remote: triggers, onSecret: { sheet = .secret($0) })
        }
        .navigationTitle("Automations")
        .toolbar {
            ToolbarItem(placement: .topBarTrailing) {
                InfoButton(text: "Ways this team works without you asking: a regular check-in, scheduled jobs, and web addresses other services can call.",
                           label: "About automations")
            }
            ToolbarItem(placement: .primaryAction) {
                Menu {
                    Button { sheet = .newSchedule } label: { Label("New schedule", systemImage: "clock") }
                    Button { sheet = .newTrigger } label: { Label("New trigger", systemImage: "link") }
                } label: {
                    Label("Add", systemImage: "plus")
                }
            }
        }
        .task(id: app.stamp(.automations)) { await loadHeartbeat() }
        .task(id: app.stamp(.automations)) { await loadSchedules() }
        .task(id: app.stamp(.automations)) { await loadTriggers() }
        .refreshable {
            async let h: Void = loadHeartbeat()
            async let s: Void = loadSchedules()
            async let t: Void = loadTriggers()
            _ = await (h, s, t)
        }
        .sheet(item: $sheet) { s in
            sheetContent(s).environment(app)
        }
    }

    @ViewBuilder
    private func sheetContent(_ s: AutomationSheet) -> some View {
        switch s {
        case .checklist: HeartbeatChecklistSheet(chatId: chatId)
        case .newSchedule: NewScheduleSheet(chatId: chatId)
        case .newTrigger: NewTriggerSheet(chatId: chatId)
        case .secret(let secret): TriggerSecretSheet(secret: secret)
        }
    }

    private func loadHeartbeat() async {
        await heartbeat.load(app) { try await app.api.heartbeat(chatId: chatId) }
    }

    private func loadSchedules() async {
        await schedules.load(app) { try await app.api.schedules(chatId: chatId) }
    }

    private func loadTriggers() async {
        await triggers.load(app) { try await app.api.triggers() }
    }
}

/// The sheets the Automations screen opens.
enum AutomationSheet: Identifiable {
    case checklist
    case newSchedule
    case newTrigger
    /// A trigger's URL and its new secret, shown once.
    case secret(TriggerSecret)

    var id: String {
        switch self {
        case .checklist: "checklist"
        case .newSchedule: "new-schedule"
        case .newTrigger: "new-trigger"
        case .secret(let s): "secret-" + s.secret
        }
    }
}

/// A short muted line inside a section: an empty list.
struct AutomationNote: View {
    let text: String

    var body: some View {
        Text(text)
            .font(.footnote)
            .foregroundStyle(.secondary)
    }
}

/// A row's shape while a section first loads (redacted by `.skeleton()`).
struct AutomationSkeletonRow: View {
    var body: some View {
        VStack(alignment: .leading, spacing: Space.xs) {
            Text("Morning check").font(.body.weight(.medium))
            Text("0 9 * * * · by you · next in 2h").font(.footnote)
        }
        .padding(.vertical, Space.xxs)
        .skeleton()
    }
}
