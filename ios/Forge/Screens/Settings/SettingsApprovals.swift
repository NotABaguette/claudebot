import SwiftUI
import ForgeCore

// Settings → Approvals (the web app's Approvals.tsx): Auto review, and your own rules that always block an
// action or always ask you first.

struct SettingsApprovalSections: View {
    let data: SettingsData

    var body: some View {
        Section {
            if data.review.value != nil {
                SettingsReviewToggle(data: data)
            } else {
                SettingsLoadingRow(error: data.review.error)
            }
        } header: {
            Label("Approvals", systemImage: "checkmark.shield")
        }
        SettingsRulesSection(data: data)
        SettingsAddRuleSection(data: data)
    }
}

/// Auto review: a reviewer checks a flagged action against what you yourself wrote before you are asked.
struct SettingsReviewToggle: View {
    @Environment(AppModel.self) private var app
    let data: SettingsData
    @State private var saving = false

    var body: some View {
        Toggle(isOn: isOn) {
            VStack(alignment: .leading, spacing: 6) {
                Text("Auto review").bold()
                Text(verbatim: "Off: every risky action waits for your tap. On: a separate reviewer first checks the action against what you yourself wrote in the chat. If your own words clearly ask for it, it runs and is logged; otherwise you are asked as before, with the reviewer's reason. It only sees your messages, never what a bot, a web page or a file said. It cannot refuse an action, and it is never asked about your rules below, bots set to ask every time, or code it cannot read.")
                    .font(.footnote)
                    .foregroundStyle(.secondary)
                Text(verbatim: "It is one extra call to your Build model for each flagged action, and it is only as careful as that model. Leave it off with a weak or free model.")
                    .font(.footnote)
                    .foregroundStyle(.secondary)
            }
        }
        .disabled(saving)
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

struct SettingsRulesSection: View {
    let data: SettingsData

    var body: some View {
        Section {
            Text("A rule applies to every bot, in chat and in background runs, from the next command on. **Block** refuses the action. **Ask first** always waits for you, even with Auto review on. A command rule matches when the command contains the text (or matches `/a regex/`); a tool rule matches a tool's name, with `*` as a wildcard.")
                .font(.footnote)
                .foregroundStyle(.secondary)
            if let rules = data.rules.value {
                if rules.isEmpty {
                    Text("No rules yet. Examples: block `git push --force`, or ask first for any tool named `*send_email*`.")
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                }
                ForEach(rules) { rule in
                    SettingsRuleRow(rule: rule, data: data)
                }
            } else {
                SettingsLoadingRow(error: data.rules.error)
            }
        } header: {
            Text("Your rules")
        }
    }
}

struct SettingsRuleRow: View {
    @Environment(AppModel.self) private var app
    let rule: SettingsRule
    let data: SettingsData

    var body: some View {
        HStack(alignment: .center, spacing: 10) {
            Image(systemName: rule.blocks ? "nosign" : "hand.raised")
                .foregroundStyle(rule.blocks ? Color.bad : Color.warn)
            VStack(alignment: .leading, spacing: 2) {
                Text(verbatim: rule.pattern).font(.callout.monospaced())
                Text(verbatim: rule.detail).font(.caption).foregroundStyle(.secondary)
            }
            Spacer(minLength: 6)
            Pill(rule.actionLabel, tone: rule.blocks ? .bad : .warn)
            ActButton(role: .destructive, confirm: rule.removeQuestion, confirmLabel: "Remove") {
                try await app.api.deleteSettingsRule(id: rule.id)
                await data.loadRules(app)
            } label: {
                Image(systemName: "trash")
            }
            .buttonStyle(.borderless)
            .accessibilityLabel("Remove this rule")
        }
    }
}

struct SettingsAddRuleSection: View {
    @Environment(AppModel.self) private var app
    let data: SettingsData
    @State private var kind: SettingsRuleKind = .command
    @State private var action: SettingsRuleAction = .ask
    @State private var pattern = ""
    @State private var note = ""

    var body: some View {
        Section {
            Picker("Applies to", selection: $kind) {
                ForEach(SettingsRuleKind.allCases) { k in
                    Text(k.label).tag(k)
                }
            }
            LabeledContent(kind.fieldLabel) {
                TextField(kind.placeholder, text: $pattern)
                    .font(.body.monospaced())
                    .multilineTextAlignment(.trailing)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                    .onChange(of: pattern) { _, v in
                        if v.count > 500 { pattern = String(v.prefix(500)) }
                    }
            }
            Picker("Then", selection: $action) {
                ForEach(SettingsRuleAction.allCases) { a in
                    Text(a.label).tag(a)
                }
            }
            LabeledContent("Note (optional)") {
                TextField("why", text: $note)
                    .multilineTextAlignment(.trailing)
                    .onChange(of: note) { _, v in
                        if v.count > 200 { note = String(v.prefix(200)) }
                    }
            }
            ActButton {
                try await add()
            } label: {
                Label("Add rule", systemImage: "plus")
            }
            .disabled(pattern.trimmed.count < 2)
        } header: {
            Text("Add a rule")
        }
    }

    private func add() async throws {
        try await app.api.addSettingsRule(kind: kind, action: action, pattern: pattern, note: note)
        pattern = ""
        note = ""
        await data.loadRules(app)
        app.show("Rule added", kind: .success)
    }
}
