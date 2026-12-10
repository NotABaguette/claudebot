import SwiftUI
import ForgeCore

// Settings → Approvals (the web app's Approvals.tsx): Auto review, and your own rules that always block an action
// or always ask you first. Rules are added from the toolbar `+` and removed with a swipe.

struct SettingsApprovalsPage: View {
    @Environment(AppModel.self) private var app
    let data: SettingsData
    @State private var adding = false
    @State private var removing: SettingsRule?

    var body: some View {
        Form {
            Section {
                if data.review.value != nil {
                    SettingsReviewToggle(data: data)
                } else {
                    SettingsPending(remote: data.review, sample: "Auto review")
                }
            } footer: {
                Text("A reviewer checks a risky action against what you wrote in the chat before you're asked.")
            }
            rulesSection
        }
        .navigationTitle("Approvals")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .primaryAction) {
                Button { adding = true } label: { Label("New rule", systemImage: "plus") }
            }
        }
        .refreshable {
            async let a: Void = data.loadReview(app)
            async let b: Void = data.loadRules(app)
            _ = await (a, b)
        }
        .sheet(isPresented: $adding) {
            SettingsNewRuleSheet(data: data)
                .presentationDetents([.medium, .large])
                .presentationDragIndicator(.visible)
        }
        .confirmDestructive(item: $removing, title: { $0.removeQuestion }, actionLabel: "Remove rule",
                            message: { _ in "Bots stop following it from their next command." }) { rule in
            remove(rule)
        }
    }

    @ViewBuilder
    private var rulesSection: some View {
        Section {
            if let rules = data.rules.value {
                if rules.isEmpty {
                    Button { adding = true } label: {
                        Label("Add your first rule", systemImage: "plus.circle.fill")
                    }
                    .tint(Color.emberText)
                }
                ForEach(rules) { rule in
                    SettingsRuleRow(rule: rule)
                        .swipeActions(edge: .trailing) {
                            Button(role: .destructive) { removing = rule } label: {
                                Label("Remove", systemImage: "trash")
                            }
                        }
                        .contextMenu {
                            Button { Clipboard.copy(rule.pattern, app) } label: {
                                Label("Copy pattern", systemImage: "doc.on.doc")
                            }
                            Button(role: .destructive) { removing = rule } label: {
                                Label("Remove", systemImage: "trash")
                            }
                        }
                        .transition(.opacity)
                }
            } else {
                SettingsRuleRow(rule: nil).skeleton()
                SettingsPending(remote: data.rules, sample: "git push --force")
            }
        } header: {
            Text("Your rules")
        } footer: {
            if data.rules.value?.isEmpty == true {
                Text("For example, block `git push --force`, or ask first for any tool named `*send_email*`.")
            } else {
                Text("Every bot follows these, in chat and in background runs. **Ask first** waits for you even with Auto review on.")
            }
        }
    }

    private func remove(_ rule: SettingsRule) {
        Task {
            let ok = await app.perform {
                try await app.api.deleteSettingsRule(id: rule.id)
            }
            if ok {
                withMotion(Motion.smooth) { data.rules.value?.removeAll { $0.id == rule.id } }
                app.show("Rule removed", kind: .success)
            }
            await data.loadRules(app)
        }
    }
}

/// Auto review: a reviewer checks a flagged action against what you yourself wrote before you are asked.
struct SettingsReviewToggle: View {
    @Environment(AppModel.self) private var app
    let data: SettingsData
    @State private var saving = false

    private static let about = """
        Off: every risky action waits for your tap. On: a separate reviewer first checks the action against what you \
        yourself wrote in the chat. If your own words clearly ask for it, it runs and is logged; otherwise you are \
        asked as before, with the reviewer's reason. It only sees your messages, never what a bot, a web page or a \
        file said. It cannot refuse an action, and it is never asked about your rules, bots set to ask every time, or \
        code it cannot read.

        It is one extra call to your Build model for each flagged action, and it is only as careful as that model. \
        Leave it off with a weak or free model.
        """

    var body: some View {
        HStack(spacing: Space.s) {
            Toggle(isOn: isOn) {
                Text("Auto review")
            }
            .disabled(saving)
            InfoButton(text: Self.about, label: "About Auto review")
        }
    }

    private var isOn: Binding<Bool> {
        Binding(
            get: { data.review.value?.isOn ?? false },
            set: { on in change(on) }
        )
    }

    private func change(_ on: Bool) {
        data.review.value = SettingsReview(on: on)
        saving = true
        Task {
            let ok = await app.perform {
                data.review.value = try await app.api.setSettingsReview(on: on)
            }
            if !ok { await data.loadReview(app) }
            saving = false
        }
    }
}

/// A rule: its glyph, the pattern, what it matches and the action as a pill. A nil rule is the loading skeleton.
struct SettingsRuleRow: View {
    let rule: SettingsRule?

    var body: some View {
        let blocks = rule?.blocks ?? false
        HStack(alignment: .firstTextBaseline, spacing: Space.m) {
            Image(systemName: blocks ? "nosign" : "hand.raised.fill")
                .foregroundStyle(blocks ? Color.bad : Color.warn)
                .accessibilityHidden(true)
            VStack(alignment: .leading, spacing: Space.xxs) {
                Text(verbatim: rule?.pattern ?? "git push --force")
                    .font(.callout.monospaced())
                    .lineLimit(3)
                Text(verbatim: rule?.detail ?? "Command")
                    .font(.footnote)
                    .foregroundStyle(.secondary)
            }
            Spacer(minLength: Space.s)
            Pill(rule?.actionLabel ?? "Asks first", tone: blocks ? .bad : .warn)
        }
        .padding(.vertical, Space.xxs)
        .accessibilityElement(children: .combine)
    }
}

/// "New rule": what it applies to, the pattern, block or ask, and an optional note. Add from the toolbar or Return.
struct SettingsNewRuleSheet: View {
    @Environment(AppModel.self) private var app
    @Environment(\.dismiss) private var dismiss
    let data: SettingsData
    @State private var kind: SettingsRuleKind = .command
    @State private var action: SettingsRuleAction = .ask
    @State private var pattern = ""
    @State private var note = ""
    @State private var discarding = false
    @FocusState private var focus: Field?

    private enum Field: Hashable { case pattern, note }

    private var canAdd: Bool { pattern.trimmed.count >= 2 }
    private var dirty: Bool { !pattern.isEmpty || !note.isEmpty }

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    Picker("Applies to", selection: $kind) {
                        ForEach(SettingsRuleKind.allCases) { k in
                            Text(k.label).tag(k)
                        }
                    }
                    .pickerStyle(.segmented)
                    .listRowBackground(Color.clear)
                    .listRowInsets(EdgeInsets())
                }
                Section {
                    TextField(kind.placeholder, text: $pattern)
                        .font(.body.monospaced())
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .focused($focus, equals: .pattern)
                        .submitLabel(.next)
                        .onSubmit { focus = .note }
                        .onChange(of: pattern) { _, v in
                            if v.count > 500 { pattern = String(v.prefix(500)) }
                        }
                } header: {
                    Text(kind.fieldLabel)
                } footer: {
                    if kind == .command {
                        Text("Matches when the command contains this text, or matches `/a regex/`.")
                    } else {
                        Text("Matches a tool's name; `*` is a wildcard.")
                    }
                }
                Section {
                    Picker("Then", selection: $action) {
                        ForEach(SettingsRuleAction.allCases) { a in
                            Text(a.label).tag(a)
                        }
                    }
                    TextField("Note (optional)", text: $note)
                        .focused($focus, equals: .note)
                        .submitLabel(.done)
                        .onSubmit { if canAdd { Task { await addFromKeyboard() } } }
                        .onChange(of: note) { _, v in
                            if v.count > 200 { note = String(v.prefix(200)) }
                        }
                } footer: {
                    Text("**Block** refuses the action. **Ask me first** always waits for your tap.")
                }
            }
            .navigationTitle("New rule")
            .navigationBarTitleDisplayMode(.inline)
            .scrollDismissesKeyboard(.interactively)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Cancel") { if dirty { discarding = true } else { dismiss() } }
                }
                ToolbarItem(placement: .confirmationAction) {
                    ActButton { try await add() } label: { Text("Add").bold() }
                        .disabled(!canAdd)
                }
            }
            .confirmDestructive("Discard this rule?", isPresented: $discarding, actionLabel: "Discard") { dismiss() }
        }
        .interactiveDismissDisabled(dirty)
        .onAppear { focus = .pattern }
    }

    private func addFromKeyboard() async {
        _ = await app.perform { try await add() }
    }

    private func add() async throws {
        try await app.api.addSettingsRule(kind: kind, action: action, pattern: pattern, note: note)
        app.show("Rule added", kind: .success)
        dismiss()
        await data.loadRules(app)
    }
}
