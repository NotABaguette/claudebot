import SwiftUI
import ForgeCore

/// Scheduled cloud runs: the team keeps working while your phone is in your pocket.
struct RoutinesView: View {
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    @State private var routines: [RoutineRow] = []
    @State private var loading = true
    @State private var creating = false

    var body: some View {
        List {
            ForEach(routines) { r in
                VStack(alignment: .leading, spacing: 6) {
                    HStack {
                        Text(r.name).font(.headline)
                        Spacer()
                        Toggle("", isOn: Binding(get: { !r.isPaused }, set: { on in Task { await setPaused(r, !on) } })).labelsHidden()
                    }
                    Text("\(model.chat(r.chatId)?.info.title ?? "Chat") · \(RoutineSchedule.describe(r.cron)) (\(r.timezone))")
                        .font(.caption).foregroundStyle(.secondary)
                    Text(r.prompt).font(.callout).lineLimit(3)
                    Button("Run now") { Task { await runNow(r) } }.controlSize(.small).buttonStyle(.bordered)
                }
                .padding(.vertical, 4)
            }
            .onDelete { idx in
                let targets = idx.map { routines[$0] }
                Task { for r in targets { await delete(r) } }
            }
        }
        .overlay {
            if loading && routines.isEmpty { ProgressView() }
            else if routines.isEmpty {
                ContentUnavailableView {
                    Label("No routines", systemImage: "clock.arrow.circlepath")
                } description: {
                    Text("Schedule a team to run in the cloud: a daily standup, a weekly report, a nightly check.")
                } actions: {
                    Button("New routine") { creating = true }.buttonStyle(.borderedProminent).disabled(model.chats.isEmpty)
                }
            }
        }
        .navigationTitle("Routines")
        .toolbar {
            ToolbarItem(placement: .confirmationAction) { Button("Done") { dismiss() } }
            ToolbarItem(placement: .topBarLeading) { Button { creating = true } label: { Image(systemName: "plus") }.disabled(model.chats.isEmpty) }
        }
        .task { await load() }
        .refreshable { await load() }
        .sheet(isPresented: $creating, onDismiss: { Task { await load() } }) {
            NavigationStack { NewRoutineView() }
        }
    }

    private func load() async {
        guard let client = model.client else { return }
        do { routines = try await client.routines() } catch { model.show(error) }
        loading = false
    }
    private func setPaused(_ r: RoutineRow, _ paused: Bool) async {
        do { try await model.client?.setRoutine(id: r.id, paused: paused); await load() } catch { model.show(error) }
    }
    private func runNow(_ r: RoutineRow) async {
        do { try await model.client?.runRoutine(id: r.id); model.banner = "Started \(r.name). Results arrive in the chat." } catch { model.show(error) }
    }
    private func delete(_ r: RoutineRow) async {
        do { try await model.client?.deleteRoutine(id: r.id); await load() } catch { model.show(error) }
    }
}

enum RoutineSchedule: String, CaseIterable, Identifiable {
    case weekdayMorning, everyMorning, mondayMorning, hourly, custom
    var id: String { rawValue }

    var label: String {
        switch self {
        case .weekdayMorning: return "Weekdays at 9:00"
        case .everyMorning: return "Every day at 9:00"
        case .mondayMorning: return "Mondays at 9:00"
        case .hourly: return "Every hour"
        case .custom: return "Custom (cron)"
        }
    }

    var cron: String {
        switch self {
        case .weekdayMorning: return "0 9 * * 1-5"
        case .everyMorning: return "0 9 * * *"
        case .mondayMorning: return "0 9 * * 1"
        case .hourly: return "0 * * * *"
        case .custom: return ""
        }
    }

    static func describe(_ cron: String) -> String {
        allCases.first { $0.cron == cron }?.label ?? cron
    }
}

struct NewRoutineView: View {
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    @State private var chatId = ""
    @State private var name = ""
    @State private var schedule = RoutineSchedule.weekdayMorning
    @State private var customCron = "0 9 * * *"
    @State private var prompt = ""
    @State private var saving = false

    var body: some View {
        Form {
            Section("Team") {
                Picker("Chat", selection: $chatId) {
                    ForEach(model.sortedChats) { c in Text(c.info.title).tag(c.id) }
                }
            }
            Section("What") {
                TextField("Name, e.g. Morning standup", text: $name)
                TextField("Instructions for each run", text: $prompt, axis: .vertical).lineLimit(3...8)
            }
            Section {
                Picker("When", selection: $schedule) {
                    ForEach(RoutineSchedule.allCases) { s in Text(s.label).tag(s) }
                }
                if schedule == .custom {
                    TextField("minute hour day month weekday", text: $customCron)
                        .font(.body.monospaced()).textInputAutocapitalization(.never).autocorrectionDisabled()
                }
            } footer: {
                Text("Runs in your time zone (\(TimeZone.current.identifier)). Each run has a spending cap set on your backend.")
            }
        }
        .navigationTitle("New routine")
        .navigationBarTitleDisplayMode(.inline)
        .onAppear { if chatId.isEmpty { chatId = model.sortedChats.first?.id ?? "" } }
        .toolbar {
            ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
            ToolbarItem(placement: .confirmationAction) {
                Button("Create") { Task { await create() } }
                    .disabled(saving || chatId.isEmpty || name.isEmpty || prompt.isEmpty)
            }
        }
    }

    private func create() async {
        guard let client = model.client, let chat = model.chat(chatId) else { return }
        saving = true
        defer { saving = false }
        let cron = schedule == .custom ? customCron.trimmingCharacters(in: .whitespaces) : schedule.cron
        do {
            let botId = chat.info.isGroup ? nil : chat.info.botIds.first
            _ = try await client.createRoutine(chatId: chatId, botId: botId, name: name, cron: cron, timezone: TimeZone.current.identifier, prompt: prompt)
            Haptics.success()
            dismiss()
        } catch { model.show(error) }
    }
}
