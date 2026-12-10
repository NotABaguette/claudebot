import SwiftUI
import ForgeCore

/// Schedules: yours, the bots' own follow-ups and goal reviews (the heartbeat's is left out, as on the web).
struct AutomationSchedulesSection: View {
    let remote: Remote<[ScheduleRow]>
    let onAdd: () -> Void

    private var visible: [ScheduleRow]? { remote.value?.filter { !$0.isHeartbeat } }

    var body: some View {
        Section {
            if let list = visible {
                if list.isEmpty {
                    AutomationNote(text: "Nothing scheduled yet. Bots can also schedule their own follow-ups.")
                } else {
                    ForEach(list) { row in
                        ScheduleItemRow(row: row)
                    }
                }
            } else if let error = remote.error {
                AutomationNote(text: error, tint: .bad)
            } else {
                ProgressView().frame(maxWidth: .infinity)
            }
        } header: {
            AutomationSectionHeader(title: "Schedules", icon: "clock", onAdd: onAdd)
        }
    }
}

/// One schedule: its name, when it runs and who made it, and Run now / Pause / Delete.
private struct ScheduleItemRow: View {
    let row: ScheduleRow
    @Environment(AppModel.self) private var app

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 6) {
                Text(row.name).font(.body.weight(.medium))
                if row.isPaused { Pill("Paused") }
            }
            subline
                .font(.footnote)
                .foregroundStyle(.secondary)
            actions
        }
        .padding(.vertical, 2)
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
        if let next = row.nextText() {
            line = line + Text(verbatim: " · \(next)")
        }
        return line
    }

    private var actions: some View {
        HStack(spacing: 8) {
            ActButton(action: {
                try await app.api.runRoutine(id: row.id)
                app.show("Started", kind: .success)
            }) {
                Label("Run now", systemImage: "play.fill")
            }
            ActButton(action: {
                try await app.api.setRoutine(id: row.id, paused: !row.isPaused)
                app.touch(.automations)
            }) {
                Image(systemName: row.isPaused ? "play" : "pause")
            }
            .accessibilityLabel(row.isPaused ? "Resume" : "Pause")
            ActButton(role: .destructive, confirm: "Delete \"\(row.name)\"?", confirmLabel: "Delete", action: {
                try await app.api.deleteRoutine(id: row.id)
                app.touch(.automations)
            }) {
                Image(systemName: "trash")
            }
            .accessibilityLabel("Delete")
        }
        .buttonStyle(.bordered)
        .controlSize(.small)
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

    var body: some View {
        NavigationStack {
            Form {
                Section("Name") {
                    TextField("Morning check", text: $name)
                }
                Section("What should the team do?") {
                    TextField("", text: $prompt, axis: .vertical)
                        .lineLimit(4...12)
                }
                Section {
                    ForEach(SchedulePreset.all) { preset in
                        presetRow(preset)
                    }
                }
                cronSection
                Section {
                    Toggle("Remember the previous run", isOn: $remember)
                }
                if let error {
                    Section { Text(error).foregroundStyle(Color.bad) }
                }
            }
            .navigationTitle("New schedule")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Cancel") { dismiss() }
                }
                ToolbarItem(placement: .confirmationAction) {
                    if busy {
                        ProgressView()
                    } else {
                        Button("Save") { save() }.disabled(!canSave)
                    }
                }
            }
        }
    }

    /// A preset: tapping it fills in the cron line; the one in use is ticked.
    private func presetRow(_ preset: SchedulePreset) -> some View {
        Button {
            cron = preset.cron
        } label: {
            HStack {
                Text(preset.label).foregroundStyle(Color.primary)
                Spacer()
                if cron == preset.cron {
                    Image(systemName: "checkmark").foregroundStyle(Color.ember)
                }
            }
        }
        .accessibilityAddTraits(cron == preset.cron ? AccessibilityTraits.isSelected : AccessibilityTraits())
    }

    private var cronSection: some View {
        Section {
            TextField("", text: $cron)
                .font(.body.monospaced())
                .textInputAutocapitalization(.never)
                .autocorrectionDisabled()
        } header: {
            Text("Cron (minute hour day month weekday)")
        } footer: {
            Text(verbatim: "In your time zone, \(currentTimeZone()).")
        }
    }

    private var canSave: Bool { !name.trimmed.isEmpty && !prompt.trimmed.isEmpty }

    private func save() {
        let schedule = NewSchedule(chatId: chatId, name: name.trimmed, prompt: prompt.trimmed, cron: cron.trimmed,
                                   timezone: currentTimeZone(), continueThread: remember)
        busy = true
        error = nil
        Task {
            do {
                try await app.api.createSchedule(schedule)
                app.touch(.automations)
                dismiss()
            } catch {
                self.error = app.message(error)
                app.fail(error, quiet: true)
            }
            busy = false
        }
    }
}
