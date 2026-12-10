import SwiftUI
import ForgeCore

/// "Getting better" on the Skills screen: what happens overnight (a practice session, a quick review, or nothing),
/// what a session may spend, what bots may change without asking, and a practice session now.
struct SkillPracticeSection: View {
    @Environment(AppModel.self) private var app
    let improve: Remote<SkillImproveSettings>
    @State private var budget = ""
    @State private var chatId = ""
    @FocusState private var budgetFocused: Bool

    private var settings: SkillImproveSettings { improve.value ?? SkillImproveSettings() }

    var body: some View {
        Section {
            Text("Bots write down what they learn as they work. Overnight, each team that did something can also look back over the day (what you corrected, what failed, which skills helped) and improve its skills, tools and notes.")
                .font(.subheadline)
            Picker("Overnight", selection: modeBinding) {
                ForEach(SkillImproveMode.allCases) { (m: SkillImproveMode) in
                    Text(m.label).tag(m)
                }
            }
            .pickerStyle(.segmented)
            .labelsHidden()
            if settings.mode == .practice {
                budgetRow
            }
            Toggle(isOn: autoSkillsBinding) {
                SkillToggleLabel(
                    title: "Let bots change what a skill says without asking me.",
                    detail: "Off: changes to skills wait for you in Learning. A bot with its own Skills setting keeps it. Every change can be undone, and a version that does worse is put back.")
            }
            Toggle(isOn: autoToolsBinding) {
                SkillToggleLabel(
                    title: "Also let them publish scripts and tools without asking me.",
                    detail: "Off: anything with code in it waits for you first. Published code runs on every team's machine.")
            }
            if !app.chats.isEmpty {
                practiceRow
            }
        } header: {
            Label("Getting better", systemImage: "dumbbell")
        }
    }

    // MARK: the budget of a session

    private var budgetRow: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 8) {
                Text("Most a session may spend (USD)")
                Spacer(minLength: 8)
                TextField("USD", text: $budget)
                    .keyboardType(.decimalPad)
                    .multilineTextAlignment(.trailing)
                    .focused($budgetFocused)
                    .frame(maxWidth: 90)
            }
            Text("A session runs on the team's machine like any background task and counts toward your spending limits. Nights with nothing to learn from are skipped.")
                .font(.footnote)
                .foregroundStyle(.secondary)
        }
        .onAppear {
            if !budgetFocused { budget = settings.budgetText }
        }
        .onChange(of: settings.budgetUsd) { _, value in
            if !budgetFocused { budget = SkillImproveSettings.budgetText(value) }
        }
        // saved when you leave the field, as on the web
        .onChange(of: budgetFocused) { _, focused in
            if !focused { saveBudget() }
        }
        .toolbar {
            ToolbarItemGroup(placement: .keyboard) {
                Spacer()
                Button("Done") { budgetFocused = false }
            }
        }
    }

    private func saveBudget() {
        guard let value = SkillImproveSettings.parseBudget(budget) else {
            budget = settings.budgetText
            return
        }
        if value != settings.budgetUsd { save(SkillImprovePatch(budgetUsd: value)) }
    }

    // MARK: practice now

    private var practiceRow: some View {
        HStack(spacing: 10) {
            if app.chats.count > 1 {
                Picker("Team", selection: chatBinding) {
                    ForEach(app.chats) { (c: Chat) in
                        Text(c.title).tag(c.id)
                    }
                }
                .pickerStyle(.menu)
                .labelsHidden()
            }
            Spacer(minLength: 0)
            ActButton {
                let r = try await app.api.startSkillPractice(chatId: target)
                app.show(r.toast)
            } label: {
                Label("Practice now", systemImage: "dumbbell")
            }
            .buttonStyle(.bordered)
            .controlSize(.small)
        }
    }

    /// The chat picked, or the first one.
    private var target: String {
        app.chats.contains(where: { $0.id == chatId }) ? chatId : (app.chats.first?.id ?? "")
    }

    private var chatBinding: Binding<String> {
        Binding(get: { target }, set: { chatId = $0 })
    }

    // MARK: saving

    private var modeBinding: Binding<SkillImproveMode> {
        Binding(get: { settings.mode }, set: { save(SkillImprovePatch(mode: $0)) })
    }

    private var autoSkillsBinding: Binding<Bool> {
        Binding(get: { settings.autoSkills }, set: { save(SkillImprovePatch(autoSkills: $0)) })
    }

    private var autoToolsBinding: Binding<Bool> {
        Binding(get: { settings.autoTools }, set: { save(SkillImprovePatch(autoTools: $0)) })
    }

    /// Shows the change at once, sends it (PUT /improve), then shows what the server kept.
    private func save(_ patch: SkillImprovePatch) {
        if var s = improve.value {
            if let m = patch.mode { s.mode = m }
            if let b = patch.budgetUsd { s.budgetUsd = b }
            if let v = patch.autoSkills { s.autoSkills = v }
            if let v = patch.autoTools { s.autoTools = v }
            improve.value = s
        }
        Task {
            do {
                improve.value = try await app.api.setSkillImprove(patch)
            } catch {
                app.fail(error)
                await improve.load(app) { try await app.api.skillImprove() }
            }
        }
    }
}

/// A switch's text: what it allows, and what happens when it's off.
private struct SkillToggleLabel: View {
    let title: String
    let detail: String

    var body: some View {
        VStack(alignment: .leading, spacing: 3) {
            Text(title).font(.subheadline)
            Text(detail).font(.footnote).foregroundStyle(.secondary)
        }
    }
}
