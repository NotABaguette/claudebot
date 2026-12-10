import SwiftUI
import ForgeCore

/// The heartbeat card: how often the team checks in, the daytime-only switch, the checklist and when it runs next.
struct AutomationHeartbeatSection: View {
    let chatId: String
    let remote: Remote<Heartbeat>
    let onChecklist: () -> Void
    @Environment(AppModel.self) private var app
    @State private var saving = false

    var body: some View {
        Section {
            if let h = remote.value {
                card(h)
            } else if let error = remote.error {
                AutomationNote(text: error, tint: .bad)
            } else {
                ProgressView().frame(maxWidth: .infinity)
            }
        } header: {
            AutomationSectionHeader(title: "Heartbeat", icon: "waveform.path.ecg")
        }
    }

    @ViewBuilder
    private func card(_ h: Heartbeat) -> some View {
        AutomationNote(text: "The team checks in on its own, works through its checklist, and stays quiet when nothing needs doing.")
        Picker("Heartbeat", selection: everyBinding(h)) {
            ForEach(HeartbeatEvery.allCases) { every in
                Text(every.short).tag(every)
            }
        }
        .pickerStyle(.segmented)
        .labelsHidden()
        .disabled(saving)
        if h.every != .off {
            Toggle("Only 8:00–22:00", isOn: daytimeBinding(h))
                .disabled(saving)
        }
        Button("Edit checklist", action: onChecklist)
        if h.every != .off && !h.statusLine().isEmpty {
            AutomationNote(text: h.statusLine())
        }
    }

    private func everyBinding(_ h: Heartbeat) -> Binding<HeartbeatEvery> {
        Binding(get: { h.every }, set: { every in
            var shown = h
            shown.every = every
            save(h.change(every: every, timezone: currentTimeZone()), shown: shown)
        })
    }

    private func daytimeBinding(_ h: Heartbeat) -> Binding<Bool> {
        Binding(get: { h.daytimeOnly }, set: { on in
            var shown = h
            shown.activeStart = on ? 8 : nil
            shown.activeEnd = on ? 22 : nil
            save(h.change(daytimeOnly: on, timezone: currentTimeZone()), shown: shown)
        })
    }

    /// Shows the change at once, sends it (PUT /chats/:id/heartbeat), then shows what the server made of it; puts the
    /// old settings back if it fails.
    private func save(_ request: Heartbeat, shown: Heartbeat) {
        let before = remote.value
        remote.value = shown
        saving = true
        Task {
            let ok = await app.perform {
                remote.value = try await app.api.setHeartbeat(chatId: chatId, request)
            }
            if ok {
                app.touch(.automations)
            } else {
                remote.value = before
            }
            saving = false
        }
    }
}

/// HEARTBEAT.md: the checklist every heartbeat reads (the starter text until there is one).
struct HeartbeatChecklistSheet: View {
    let chatId: String
    @Environment(AppModel.self) private var app
    @Environment(\.dismiss) private var dismiss
    @State private var text = ""
    @State private var loaded = false
    @State private var loadError: String?
    @State private var saving = false
    @State private var error: String?

    var body: some View {
        NavigationStack {
            content
                .navigationTitle("HEARTBEAT.md")
                .navigationBarTitleDisplayMode(.inline)
                .toolbar {
                    ToolbarItem(placement: .cancellationAction) {
                        Button("Cancel") { dismiss() }
                    }
                    ToolbarItem(placement: .confirmationAction) {
                        if saving {
                            ProgressView()
                        } else {
                            Button("Save") { save() }.disabled(!loaded)
                        }
                    }
                }
        }
        .task { await load() }
    }

    @ViewBuilder
    private var content: some View {
        if loaded {
            VStack(alignment: .leading, spacing: 0) {
                if let error {
                    Text(error)
                        .font(.footnote)
                        .foregroundStyle(Color.bad)
                        .padding(.horizontal, 16)
                        .padding(.vertical, 8)
                }
                TextEditor(text: $text)
                    .font(.system(.footnote, design: .monospaced))
                    .autocorrectionDisabled()
                    .textInputAutocapitalization(.never)
                    .padding(.horizontal, 12)
            }
        } else if let loadError {
            ContentUnavailableView("Couldn't load this", systemImage: "exclamationmark.triangle", description: Text(loadError))
        } else {
            ProgressView()
        }
    }

    private func load() async {
        do {
            text = try await app.api.heartbeatChecklist(chatId: chatId)
            loaded = true
        } catch {
            loadError = app.message(error)
            app.fail(error, quiet: true)
        }
    }

    private func save() {
        saving = true
        error = nil
        let content = text
        Task {
            do {
                try await app.api.setHeartbeatChecklist(chatId: chatId, content: content)
                app.show("Saved", kind: .success)
                dismiss()
            } catch {
                self.error = app.message(error)
                app.fail(error, quiet: true)
            }
            saving = false
        }
    }
}
