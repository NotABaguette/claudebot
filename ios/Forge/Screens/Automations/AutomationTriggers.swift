import SwiftUI
import ForgeCore

/// Webhook triggers: web addresses that start a run in this chat when something calls them.
struct AutomationTriggersSection: View {
    let chatId: String
    let remote: Remote<[TriggerRow]>
    let onSecret: (TriggerSecret) -> Void

    /// GET /triggers lists every chat's: this chat's only.
    private var mine: [TriggerRow]? { remote.value?.filter { $0.chatId == chatId } }

    var body: some View {
        Section {
            if let list = mine {
                if list.isEmpty {
                    AutomationNote(text: "A trigger is a web address that starts a run when something calls it: GitHub, a form, a script. Tap + to make one.")
                } else {
                    ForEach(list) { trigger in
                        TriggerItemRow(trigger: trigger, onSecret: onSecret)
                    }
                }
            } else if let error = remote.error {
                InlineErrorRow(message: error) { await remote.retry() }
            } else {
                AutomationSkeletonRow()
            }
        } header: {
            Text("Triggers")
        } footer: {
            if let list = mine, !list.isEmpty {
                Text("Tap one to copy its address. Touch and hold for more.")
            }
        }
    }
}

/// One trigger: its name, address and activity. Tapping it copies the address; Test, Pause, New secret and Delete
/// are in the context menu, Test and Delete also as swipes.
private struct TriggerItemRow: View {
    let trigger: TriggerRow
    let onSecret: (TriggerSecret) -> Void
    @Environment(AppModel.self) private var app
    @State private var deleting = false
    @State private var rotating = false
    @State private var deleted = 0

    var body: some View {
        Button {
            Clipboard.copy(trigger.url, app)
        } label: {
            VStack(alignment: .leading, spacing: Space.xs) {
                HStack(spacing: 6) {
                    Text(trigger.name).font(.body.weight(.medium)).foregroundStyle(.primary)
                    if !trigger.isEnabled { Pill("Paused", icon: "pause.fill") }
                }
                Text(trigger.url)
                    .font(.footnote.monospaced())
                    .foregroundStyle(.secondary)
                    .lineLimit(2)
                    .truncationMode(.middle)
                AutomationNote(text: trigger.activityLine)
            }
            .padding(.vertical, Space.xxs)
            .frame(maxWidth: .infinity, alignment: .leading)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityHint("Copies its address")
        .swipeActions(edge: .leading, allowsFullSwipe: true) {
            Button { test() } label: { Label("Test", systemImage: "bolt.fill") }
                .tint(Color.emberFill)
        }
        .swipeActions(edge: .trailing) {
            Button(role: .destructive) { deleting = true } label: { Label("Delete", systemImage: "trash") }
        }
        .contextMenu {
            Button { Clipboard.copy(trigger.url, app) } label: { Label("Copy URL", systemImage: "doc.on.doc") }
            Button { test() } label: { Label("Send a test event", systemImage: "bolt.fill") }
            Button { setEnabled(!trigger.isEnabled) } label: {
                Label(trigger.isEnabled ? "Pause" : "Resume", systemImage: trigger.isEnabled ? "pause.circle" : "play.circle")
            }
            Button { rotating = true } label: { Label("New secret", systemImage: "arrow.clockwise") }
            Button(role: .destructive) { deleting = true } label: { Label("Delete", systemImage: "trash") }
        }
        .accessibilityActions {
            Button("Send a test event") { test() }
            Button(trigger.isEnabled ? "Pause" : "Resume") { setEnabled(!trigger.isEnabled) }
            Button("New secret") { rotating = true }
            Button("Delete") { deleting = true }
        }
        .alert("Make a new secret?", isPresented: $rotating) {
            Button("New secret") { rotate() }
            Button("Cancel", role: .cancel) {}
        } message: {
            Text("The old one stops working.")
        }
        .confirmDestructive("Delete \"\(trigger.name)\"?", isPresented: $deleting, actionLabel: "Delete trigger",
                            message: "Its address stops working.") { delete() }
        .sensoryFeedback(.destructive, trigger: deleted)
    }

    private func test() {
        Task {
            await app.perform {
                try await app.api.testTrigger(id: trigger.id)
                app.show("Test event sent", kind: .success)
            }
        }
    }

    private func setEnabled(_ on: Bool) {
        Task {
            await app.perform {
                try await app.api.setTrigger(id: trigger.id, enabled: on)
                app.touch(.automations)
                app.show(on ? "Resumed" : "Paused", kind: .success)
            }
        }
    }

    private func rotate() {
        Task {
            await app.perform {
                let secret = try await app.api.rotateTrigger(id: trigger.id)
                onSecret(TriggerSecret(url: trigger.url, secret: secret))
            }
        }
    }

    private func delete() {
        Task {
            let ok = await app.perform {
                try await app.api.deleteTrigger(id: trigger.id)
                app.touch(.automations)
            }
            if ok { deleted += 1 }
        }
    }
}

/// The web app's "New trigger" sheet; once it's made, the same sheet shows its URL and secret.
struct NewTriggerSheet: View {
    let chatId: String
    @Environment(AppModel.self) private var app
    @Environment(\.dismiss) private var dismiss
    @Environment(\.accessibilityReduceMotion) private var reduce
    @State private var name = ""
    @State private var kind = "generic"
    @State private var prompt = ""
    @State private var events = ""
    @State private var busy = false
    @State private var error: String?
    @State private var created: TriggerSecret?
    @State private var discarding = false
    @FocusState private var focus: Field?

    private enum Field: Hashable { case name, prompt, events }

    private var dirty: Bool { !name.isEmpty || !prompt.isEmpty || !events.isEmpty }

    var body: some View {
        Group {
            if let created {
                TriggerSecretSheet(secret: created)
                    .transition(.swap(reduce: reduce))
            } else {
                form
                    .transition(.swap(reduce: reduce))
            }
        }
        .motion(Motion.smooth, value: created != nil)
    }

    private var form: some View {
        NavigationStack {
            Form {
                Section("Name") {
                    TextField("New pull requests", text: $name)
                        .focused($focus, equals: .name)
                        .submitLabel(.next)
                        .onSubmit { focus = .prompt }
                }
                Section {
                    Picker("Kind", selection: $kind.animation(Motion.smooth)) {
                        Text("Any service").tag("generic")
                        Text("GitHub").tag("github")
                    }
                    .pickerStyle(.segmented)
                    .labelsHidden()
                }
                Section("What should the team do when it fires?") {
                    TextField("Review the new pull request and comment on risks.", text: $prompt, axis: .vertical)
                        .lineLimit(4...12)
                        .focused($focus, equals: .prompt)
                }
                if kind == "github" {
                    Section {
                        TextField("pull_request, issues", text: $events)
                            .textInputAutocapitalization(.never)
                            .autocorrectionDisabled()
                            .focused($focus, equals: .events)
                            .submitLabel(.done)
                    } header: {
                        Text("Events")
                    } footer: {
                        Text("Comma separated; leave it empty for all.")
                    }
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
            .navigationTitle("New trigger")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Cancel") { if dirty { discarding = true } else { dismiss() } }
                }
                ToolbarItem(placement: .confirmationAction) {
                    if busy {
                        ProgressView()
                    } else {
                        Button("Create") { create() }.disabled(!canCreate)
                    }
                }
            }
            .confirmDestructive("Discard this trigger?", isPresented: $discarding, actionLabel: "Discard") { dismiss() }
            .onAppear { focus = .name }
        }
        .interactiveDismissDisabled(dirty)
    }

    private var canCreate: Bool { !name.trimmed.isEmpty && !prompt.trimmed.isEmpty }

    private func create() {
        let trigger = NewTrigger(chatId: chatId, name: name.trimmed, kind: kind, prompt: prompt.trimmed,
                                 events: kind == "github" ? NewTrigger.parseEvents(events) : nil)
        focus = nil
        busy = true
        error = nil
        Task {
            do {
                let made = try await app.api.createTrigger(trigger)
                app.touch(.automations)
                created = TriggerSecret(url: made.trigger.url, secret: made.secret)
            } catch {
                withMotion(Motion.smooth) { self.error = app.message(error) }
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
                    Text(secret.url)
                        .font(.callout.monospaced())
                        .textSelection(.enabled)
                    copyButton("Copy URL", value: secret.url, key: "url")
                } header: {
                    Text("URL")
                }
                Section {
                    Text(secret.secret)
                        .font(.callout.monospaced())
                        .textSelection(.enabled)
                    copyButton("Copy secret", value: secret.secret, key: "secret")
                } header: {
                    Text("Secret")
                } footer: {
                    Text("Shown only once. Send it as the X-Forge-Key header, or use it as the GitHub webhook secret.")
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
        .presentationDetents([.medium, .large])
        .presentationDragIndicator(.visible)
        .interactiveDismissDisabled()
    }

    /// Copies (the toast and its haptic confirm it), and says so on the button for a moment.
    private func copyButton(_ title: String, value: String, key: String) -> some View {
        let done = copied == key
        return Button {
            Clipboard.copy(value, app)
            withMotion(Motion.snappy) { copied = key }
            Task {
                try? await Task.sleep(for: .seconds(1.5))
                if copied == key { withMotion(Motion.snappy) { copied = nil } }
            }
        } label: {
            Label(done ? "Copied" : title, systemImage: done ? "checkmark" : "doc.on.doc")
                .contentTransition(.symbolEffect(.replace))
        }
        .tint(done ? Color.ok : Color.emberText)
    }
}
