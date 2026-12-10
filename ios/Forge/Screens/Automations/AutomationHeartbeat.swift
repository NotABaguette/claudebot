import SwiftUI
import ForgeCore

/// The heartbeat card: how often the team checks in, the daytime-only switch, the checklist and when it runs next.
struct AutomationHeartbeatSection: View {
    let chatId: String
    let remote: Remote<Heartbeat>
    let onChecklist: () -> Void
    @Environment(AppModel.self) private var app
    @Environment(\.dynamicTypeSize) private var type
    @State private var saving = false

    var body: some View {
        Section {
            if let h = remote.value {
                card(h)
            } else if let error = remote.error {
                InlineErrorRow(message: error) { await remote.retry() }
            } else {
                skeleton
            }
        } header: {
            Text("Heartbeat")
        } footer: {
            Text("The team checks in on its own, works through its checklist, and stays quiet when nothing needs doing.")
        }
    }

    @ViewBuilder
    private func card(_ h: Heartbeat) -> some View {
        every(h)
        if h.every != .off {
            Toggle("Only 8:00–22:00", isOn: daytimeBinding(h))
                .tint(Color.ember)
                .disabled(saving)
                .transition(.opacity)
        }
        Button(action: onChecklist) {
            Label("Edit checklist", systemImage: "checklist")
        }
        .tint(Color.emberText)
        if h.every != .off && !h.statusLine().isEmpty {
            AutomationNote(text: h.statusLine())
                .contentTransition(.opacity)
                .transition(.opacity)
        }
    }

    /// Segmented with short labels; a menu with the long ones at accessibility sizes, where the segments truncate.
    @ViewBuilder
    private func every(_ h: Heartbeat) -> some View {
        if type.isAccessibilitySize {
            Picker("Check in", selection: everyBinding(h)) {
                ForEach(HeartbeatEvery.allCases) { every in
                    Text(every.label).tag(every)
                }
            }
            .pickerStyle(.menu)
            .disabled(saving)
        } else {
            Picker("Check in", selection: everyBinding(h)) {
                ForEach(HeartbeatEvery.allCases) { every in
                    Text(every.short).tag(every)
                        .accessibilityLabel(every.label)
                }
            }
            .pickerStyle(.segmented)
            .labelsHidden()
            .disabled(saving)
        }
    }

    private var skeleton: some View {
        VStack(alignment: .leading, spacing: Space.s) {
            Capsule().frame(height: 32)
            Text("Only 8:00–22:00")
        }
        .padding(.vertical, Space.xxs)
        .skeleton()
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
        withMotion(Motion.smooth) { remote.value = shown }
        saving = true
        Task {
            let ok = await app.perform {
                let saved = try await app.api.setHeartbeat(chatId: chatId, request)
                withMotion(Motion.smooth) { remote.value = saved }
            }
            if ok {
                app.touch(.automations)
            } else {
                withMotion(Motion.smooth) { remote.value = before }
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
    @State private var original = ""
    @State private var loaded = false
    @State private var loadError: String?
    @State private var retrying = false
    @State private var saving = false
    @State private var error: String?
    @State private var discarding = false

    private var dirty: Bool { loaded && text != original }

    var body: some View {
        NavigationStack {
            content
                .navigationTitle("Heartbeat checklist")
                .navigationBarTitleDisplayMode(.inline)
                .toolbar {
                    ToolbarItem(placement: .cancellationAction) {
                        Button("Cancel") { if dirty { discarding = true } else { dismiss() } }
                    }
                    ToolbarItem(placement: .confirmationAction) {
                        if saving {
                            ProgressView()
                        } else {
                            Button("Save") { save() }.disabled(!dirty)
                        }
                    }
                }
                .confirmDestructive("Discard your changes?", isPresented: $discarding, actionLabel: "Discard changes") {
                    dismiss()
                }
        }
        .presentationDetents([.large])
        .presentationDragIndicator(.visible)
        .interactiveDismissDisabled(dirty)
        .task { await load() }
    }

    @ViewBuilder
    private var content: some View {
        if loaded {
            VStack(alignment: .leading, spacing: 0) {
                if let error {
                    Label(error, systemImage: "exclamationmark.triangle.fill")
                        .font(.footnote)
                        .foregroundStyle(Color.bad)
                        .padding(.horizontal, Space.l)
                        .padding(.vertical, Space.s)
                        .transition(.opacity)
                }
                TextEditor(text: $text)
                    .font(.system(.footnote, design: .monospaced))
                    .autocorrectionDisabled()
                    .textInputAutocapitalization(.never)
                    .padding(.horizontal, Space.m)
                    .scrollDismissesKeyboard(.interactively)
                    .accessibilityLabel("Checklist")
                Text("Saved as HEARTBEAT.md. Every check-in reads it.")
                    .font(.footnote)
                    .foregroundStyle(.secondary)
                    .padding(.horizontal, Space.l)
                    .padding(.vertical, Space.s)
            }
            .transition(.opacity)
        } else if let loadError {
            LoadErrorView(message: loadError, retrying: retrying) {
                retrying = true
                await load()
                retrying = false
            }
        } else {
            VStack(alignment: .leading, spacing: Space.s) {
                Text("# Every check-in")
                Text("- Look at what changed since the last check-in")
                Text("- Anything waiting on you?")
                Text("- Anything overdue?")
            }
            .font(.system(.footnote, design: .monospaced))
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
            .padding(Space.l)
            .skeleton()
        }
    }

    private func load() async {
        do {
            let t = try await app.api.heartbeatChecklist(chatId: chatId)
            withMotion(Motion.fade) {
                text = t
                original = t
                loadError = nil
                loaded = true
            }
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
                withMotion(Motion.smooth) { self.error = app.message(error) }
                app.fail(error, quiet: true)
            }
            saving = false
        }
    }
}
