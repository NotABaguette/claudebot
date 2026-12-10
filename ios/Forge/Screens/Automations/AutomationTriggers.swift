import SwiftUI
import ForgeCore

/// Webhook triggers: web addresses that start a run in this chat when something calls them.
struct AutomationTriggersSection: View {
    let chatId: String
    let remote: Remote<[TriggerRow]>
    let onAdd: () -> Void
    let onSecret: (TriggerSecret) -> Void

    /// GET /triggers lists every chat's: this chat's only.
    private var mine: [TriggerRow]? { remote.value?.filter { $0.chatId == chatId } }

    var body: some View {
        Section {
            if let list = mine {
                if list.isEmpty {
                    AutomationNote(text: "A trigger is a web address that starts a run when something calls it: GitHub, a form, a script.")
                } else {
                    ForEach(list) { trigger in
                        TriggerItemRow(trigger: trigger, onSecret: onSecret)
                    }
                }
            } else if let error = remote.error {
                AutomationNote(text: error, tint: .bad)
            } else {
                ProgressView().frame(maxWidth: .infinity)
            }
        } header: {
            AutomationSectionHeader(title: "Triggers", icon: "link", onAdd: onAdd)
        }
    }
}

/// One trigger: its name, address and activity, and Test / Pause / New secret / Delete.
private struct TriggerItemRow: View {
    let trigger: TriggerRow
    let onSecret: (TriggerSecret) -> Void
    @Environment(AppModel.self) private var app

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 6) {
                Text(trigger.name).font(.body.weight(.medium))
                if !trigger.isEnabled { Pill("Paused") }
            }
            Text(trigger.url)
                .font(.caption.monospaced())
                .foregroundStyle(.secondary)
                .textSelection(.enabled)
                .contextMenu {
                    Button {
                        Clipboard.copy(trigger.url, app)
                    } label: {
                        Label("Copy URL", systemImage: "doc.on.doc")
                    }
                }
            AutomationNote(text: trigger.activityLine)
            actions
        }
        .padding(.vertical, 2)
    }

    private var actions: some View {
        HStack(spacing: 8) {
            ActButton(action: {
                try await app.api.testTrigger(id: trigger.id)
                app.show("Test event sent", kind: .success)
            }) {
                Label("Test", systemImage: "bolt.fill")
            }
            ActButton(action: {
                try await app.api.setTrigger(id: trigger.id, enabled: !trigger.isEnabled)
                app.touch(.automations)
            }) {
                Image(systemName: trigger.isEnabled ? "pause" : "play")
            }
            .accessibilityLabel(trigger.isEnabled ? "Pause" : "Resume")
            ActButton(confirm: "Make a new secret? The old one stops working.", confirmLabel: "New secret", action: {
                let secret = try await app.api.rotateTrigger(id: trigger.id)
                onSecret(TriggerSecret(url: trigger.url, secret: secret))
            }) {
                Image(systemName: "arrow.clockwise")
            }
            .accessibilityLabel("New secret")
            ActButton(role: .destructive, confirm: "Delete \"\(trigger.name)\"?", confirmLabel: "Delete", action: {
                try await app.api.deleteTrigger(id: trigger.id)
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

/// The web app's "New trigger" sheet; once it's made, the same sheet shows its URL and secret.
struct NewTriggerSheet: View {
    let chatId: String
    @Environment(AppModel.self) private var app
    @Environment(\.dismiss) private var dismiss
    @State private var name = ""
    @State private var kind = "generic"
    @State private var prompt = ""
    @State private var events = ""
    @State private var busy = false
    @State private var error: String?
    @State private var created: TriggerSecret?

    var body: some View {
        if let created {
            TriggerSecretSheet(secret: created)
        } else {
            form
        }
    }

    private var form: some View {
        NavigationStack {
            Form {
                Section("Name") {
                    TextField("", text: $name)
                }
                Section {
                    Picker("Kind", selection: $kind) {
                        Text("Any service").tag("generic")
                        Text("GitHub").tag("github")
                    }
                    .pickerStyle(.segmented)
                    .labelsHidden()
                }
                Section("What should the team do when it fires?") {
                    TextField("Review the new pull request and comment on risks.", text: $prompt, axis: .vertical)
                        .lineLimit(4...12)
                }
                if kind == "github" {
                    Section("Events (comma separated, empty for all)") {
                        TextField("pull_request, issues", text: $events)
                            .textInputAutocapitalization(.never)
                            .autocorrectionDisabled()
                    }
                }
                if let error {
                    Section { Text(error).foregroundStyle(Color.bad) }
                }
            }
            .navigationTitle("New trigger")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Cancel") { dismiss() }
                }
                ToolbarItem(placement: .confirmationAction) {
                    if busy {
                        ProgressView()
                    } else {
                        Button("Create") { create() }.disabled(!canCreate)
                    }
                }
            }
        }
    }

    private var canCreate: Bool { !name.trimmed.isEmpty && !prompt.trimmed.isEmpty }

    private func create() {
        let trigger = NewTrigger(chatId: chatId, name: name.trimmed, kind: kind, prompt: prompt.trimmed,
                                 events: kind == "github" ? NewTrigger.parseEvents(events) : nil)
        busy = true
        error = nil
        Task {
            do {
                let made = try await app.api.createTrigger(trigger)
                app.touch(.automations)
                created = TriggerSecret(url: made.trigger.url, secret: made.secret)
            } catch {
                self.error = app.message(error)
                app.fail(error, quiet: true)
            }
            busy = false
        }
    }
}

/// "Copy this now": a trigger's URL and secret. The secret is shown only here, once.
struct TriggerSecretSheet: View {
    let secret: TriggerSecret
    @Environment(AppModel.self) private var app
    @Environment(\.dismiss) private var dismiss
    @State private var copied: String?

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    Text("The secret is shown once. Send it as the `X-Forge-Key` header, or use it as the GitHub webhook secret.")
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                }
                Section("URL") {
                    Text(secret.url)
                        .font(.callout.monospaced())
                        .textSelection(.enabled)
                    copyButton("Copy URL", value: secret.url, key: "url")
                }
                Section("Secret") {
                    Text(secret.secret)
                        .font(.callout.monospaced())
                        .textSelection(.enabled)
                    copyButton("Copy secret", value: secret.secret, key: "secret")
                }
            }
            .navigationTitle("Copy this now")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("Done") { dismiss() }
                }
            }
        }
        .interactiveDismissDisabled()
    }

    /// Copies, and says so on the button (a toast would be hidden under the sheet).
    private func copyButton(_ title: String, value: String, key: String) -> some View {
        Button {
            Clipboard.copy(value, app)
            copied = key
        } label: {
            Label(copied == key ? "Copied" : title, systemImage: copied == key ? "checkmark" : "doc.on.doc")
        }
    }
}
