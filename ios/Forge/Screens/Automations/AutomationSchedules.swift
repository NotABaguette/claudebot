import SwiftUI
import ForgeCore

/// Schedules: yours, the bots' own follow-ups and goal reviews (the heartbeat's is left out, as on the web).
struct AutomationSchedulesSection: View {
    let remote: Remote<[ScheduleRow]>

    private var visible: [ScheduleRow]? { remote.value?.filter { !$0.isHeartbeat } }

    var body: some View {
        Section {
            if let list = visible {
                if list.isEmpty {
                    AutomationNote(text: "Nothing scheduled yet. Tap + to add one; bots can also schedule their own follow-ups.")
                } else {
                    ForEach(list) { row in
                        ScheduleItemRow(row: row)
                    }
                }
            } else if let error = remote.error {
                InlineErrorRow(message: error) { await remote.retry() }
            } else {
                AutomationSkeletonRow()
                AutomationSkeletonRow()
            }
        } header: {
            Text("Schedules")
        } footer: {
            if let list = visible, !list.isEmpty {
                Text("Swipe right to run one now, left to delete it.")
            }
        }
    }
}

/// One schedule: its name, when it runs and who made it, and a switch for on or paused (the Clock app's alarms).
/// Run now and Delete are swipe actions, and all three are in the context menu.
private struct ScheduleItemRow: View {
    let row: ScheduleRow
    @Environment(AppModel.self) private var app
    /// The switch as you just set it, until the list reloads with it.
    @State private var pausedNow: Bool?
    @State private var deleting = false
    @State private var deleted = 0
    @State private var started = 0

    private var paused: Bool { pausedNow ?? row.isPaused }

    var body: some View {
        Toggle(isOn: on) {
            VStack(alignment: .leading, spacing: Space.xs) {
                Text(row.name)
                    .font(.body.weight(.medium))
                    .foregroundStyle(paused ? .secondary : .primary)
                subline
                    .font(.footnote)
                    .foregroundStyle(.secondary)
            }
            .padding(.vertical, Space.xxs)
        }
        .tint(Color.ember)
        .accessibilityValue(paused ? "Paused" : "On")
        .onChange(of: row.isPaused) { _, _ in pausedNow = nil }
        .swipeActions(edge: .leading, allowsFullSwipe: true) {
            Button { runNow() } label: { Label("Run now", systemImage: "play.fill") }
                .tint(Color.emberFill)
        }
        .swipeActions(edge: .trailing) {
            Button(role: .destructive) { deleting = true } label: { Label("Delete", systemImage: "trash") }
        }
        .contextMenu {
            Button { runNow() } label: { Label("Run now", systemImage: "play.fill") }
            Button { setPaused(!paused) } label: {
                Label(paused ? "Resume" : "Pause", systemImage: paused ? "play.circle" : "pause.circle")
            }
            Button(role: .destructive) { deleting = true } label: { Label("Delete", systemImage: "trash") }
        }
        .confirmDestructive("Delete \"\(row.name)\"?", isPresented: $deleting, actionLabel: "Delete schedule",
                            message: "It stops running. Past runs stay in the chat.") { delete() }
        .sensoryFeedback(.destructive, trigger: deleted)
        .sensoryFeedback(.impact(weight: .light), trigger: started)
    }

    private var on: Binding<Bool> {
        Binding(get: { !paused }, set: { setPaused(!$0) })
    }

    /// "Once, Dec 10, 2:00 PM · by a bot · next in 2h", or the cron line instead of "Once".
    private var subline: Text {
        var line: Text
        if let runAt = row.runAt, !runAt.isEmpty {
            let when = Format.date(runAt).map { $0.formatted(date: .abbreviated, time: .shortened) } ?? runAt
            line = Text(verbatim: "Once, \(when)")
        } else {
            line = Text(verbatim: row.cron).font(.footnote.monospaced())
        }
        line = line + Text(verbatim: " · by \(row.byText)")
        if paused {
            line = line + Text(verbatim: " · paused")
        } else if let next = row.nextText() {
            line = line + Text(verbatim: " · \(next)")
        }
        return line
    }

    private func setPaused(_ value: Bool) {
        withMotion(Motion.snappy) { pausedNow = value }
        Task {
            let ok = await app.perform {
                try await app.api.setRoutine(id: row.id, paused: value)
                app.touch(.automations)
            }
            if !ok { withMotion(Motion.snappy) { pausedNow = nil } }
        }
    }

    private func runNow() {
        started += 1
        Task {
            await app.perform {
                try await app.api.runRoutine(id: row.id)
                app.show("Started \(row.name)", kind: .success)
            }
        }
    }

    private func delete() {
        Task {
            let ok = await app.perform {
                try await app.api.deleteRoutine(id: row.id)
                app.touch(.automations)
            }
            if ok { deleted += 1 }
        }
    }
}

/// The web app's "New schedule" sheet.
struct NewScheduleSheet: View {
    let chatId: String
    @Environment(AppModel.self) private var app
    @Environment(\.dismiss) private var dismiss
    @State private var name = ""
    @State private var prompt = ""
    @State private var cron = "0 9 * * *"
    @State private var remember = true
    @State private var busy = false
    @State private var error: String?
    @State private var discarding = false
    @FocusState private var focus: Field?

    private enum Field: Hashable { case name, prompt, cron }

    private var dirty: Bool { !name.isEmpty || !prompt.isEmpty || cron != "0 9 * * *" }

    var body: some View {
        NavigationStack {
            Form {
                Section("Name") {
                    TextField("Morning check", text: $name)
                        .focused($focus, equals: .name)
                        .submitLabel(.next)
                        .onSubmit { focus = .prompt }
                }
                Section("What should the team do?") {
                    TextField("Look at yesterday's sales and tell me what changed.", text: $prompt, axis: .vertical)
                        .lineLimit(4...12)
                        .focused($focus, equals: .prompt)
                }
                Section("When") {
                    ForEach(SchedulePreset.all) { preset in
                        presetRow(preset)
                    }
                }
                cronSection
                Section {
                    Toggle("Remember the previous run", isOn: $remember)
                        .tint(Color.ember)
                }
                if let error {
                    Section {
                        Label(error, systemImage: "exclamationmark.triangle.fill")
                            .font(.footnote)
                            .foregroundStyle(Color.bad)
                    }
                }
            }
            .scrollDismissesKeyboard(.interactively)
            .navigationTitle("New schedule")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Cancel") { if dirty { discarding = true } else { dismiss() } }
                }
                ToolbarItem(placement: .confirmationAction) {
                    if busy {
                        ProgressView()
                    } else {
                        Button("Save") { save() }.disabled(!canSave)
                    }
                }
            }
            .confirmDestructive("Discard this schedule?", isPresented: $discarding, actionLabel: "Discard") { dismiss() }
            .onAppear { focus = .name }
        }
        .interactiveDismissDisabled(dirty)
        .sensoryFeedback(.selection, trigger: cron)
    }

    /// A preset: tapping it fills in the cron line; the one in use is ticked.
    private func presetRow(_ preset: SchedulePreset) -> some View {
        let chosen = cron == preset.cron
        return Button {
            withMotion(Motion.snappy) { cron = preset.cron }
        } label: {
            HStack {
                Text(preset.label).foregroundStyle(Color.primary)
                Spacer()
                if chosen {
                    Image(systemName: "checkmark")
                        .font(.body.weight(.semibold))
                        .foregroundStyle(Color.ember)
                        .transition(.opacity.combined(with: .scale(scale: 0.6)))
                        .accessibilityHidden(true)
                }
            }
            .contentShape(Rectangle())
        }
        .accessibilityAddTraits(chosen ? .isSelected : [])
    }

    private var cronSection: some View {
        Section {
            TextField("0 9 * * *", text: $cron)
                .font(.body.monospaced())
                .textInputAutocapitalization(.never)
                .autocorrectionDisabled()
                .focused($focus, equals: .cron)
                .submitLabel(.done)
                .accessibilityLabel("Cron line")
        } header: {
            Text("Or a cron line (minute hour day month weekday)")
        } footer: {
            Text(verbatim: "In your time zone, \(currentTimeZone()).")
        }
    }

    private var canSave: Bool { !name.trimmed.isEmpty && !prompt.trimmed.isEmpty }

    private func save() {
        let schedule = NewSchedule(chatId: chatId, name: name.trimmed, prompt: prompt.trimmed, cron: cron.trimmed,
                                   timezone: currentTimeZone(), continueThread: remember)
        focus = nil
        busy = true
        withMotion(Motion.fade) { error = nil }
        Task {
            do {
                try await app.api.createSchedule(schedule)
                app.touch(.automations)
                app.show("Scheduled \(schedule.name)", kind: .success)
                dismiss()
            } catch {
                withMotion(Motion.smooth) { self.error = app.message(error) }
                app.fail(error, quiet: true)
            }
            busy = false
        }
    }
}
