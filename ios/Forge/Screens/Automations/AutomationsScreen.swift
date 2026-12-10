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
            intro
            AutomationHeartbeatSection(chatId: chatId, remote: heartbeat, onChecklist: { sheet = .checklist })
            AutomationSchedulesSection(remote: schedules, onAdd: { sheet = .newSchedule })
            AutomationTriggersSection(chatId: chatId, remote: triggers, onAdd: { sheet = .newTrigger }, onSecret: { sheet = .secret($0) })
        }
        .navigationTitle("Automations")
        .task(id: app.stamp(.automations)) { await loadHeartbeat() }
        .task(id: app.stamp(.automations)) { await loadSchedules() }
        .task(id: app.stamp(.automations)) { await loadTriggers() }
        .refreshable {
            await loadHeartbeat()
            await loadSchedules()
            await loadTriggers()
        }
        .sheet(item: $sheet) { s in
            sheetContent(s).environment(app)
        }
    }

    private var intro: some View {
        Section {
            Text("Ways this team works without you asking: a regular check-in, scheduled jobs, and web addresses other services can call.")
                .font(.subheadline)
                .foregroundStyle(.secondary)
                .listRowBackground(Color.clear)
                .listRowInsets(EdgeInsets(top: 4, leading: 4, bottom: 4, trailing: 4))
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

/// A section title with its icon and, when there's something to add, "+ Add".
struct AutomationSectionHeader: View {
    let title: String
    let icon: String
    var onAdd: (() -> Void)?

    var body: some View {
        HStack {
            Label(title, systemImage: icon)
            Spacer()
            if let onAdd {
                Button(action: onAdd) {
                    Label("Add", systemImage: "plus")
                }
                .font(.subheadline.weight(.semibold))
            }
        }
        .textCase(nil)
    }
}

/// A short muted line inside a section: an empty list, or why it couldn't load.
struct AutomationNote: View {
    let text: String
    var tint: Color = .secondary

    var body: some View {
        Text(text)
            .font(.footnote)
            .foregroundStyle(tint)
    }
}
