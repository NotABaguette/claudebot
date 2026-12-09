import SwiftUI
import ForgeCore

/// Standing goals for one chat: outcomes the team keeps working toward, measured on a cadence.
struct GoalsView: View {
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    let chatId: String

    @State private var goals: [Goal] = []
    @State private var loading = true
    @State private var creating = false

    var body: some View {
        List {
            Section {
                ForEach(goals) { g in
                    NavigationLink {
                        GoalDetailView(goal: g) { updated in replace(updated) }
                    } label: {
                        GoalRow(goal: g)
                    }
                }
                Button { creating = true } label: { Label("New goal", systemImage: "plus") }
            } footer: {
                Text("Every bot in this chat sees its goals. On the goal's schedule a review run measures the metric (with evidence), picks the next actions and works on them. You get a notification when a target is met.")
            }
        }
        .overlay {
            if loading { ProgressView() }
            else if goals.isEmpty {
                ContentUnavailableView("No standing goals", systemImage: "target", description: Text("Give the team an outcome to keep moving, like \"weekly signups above 100\" or \"p95 load time under 800 ms\"."))
            }
        }
        .navigationTitle("Standing goals")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar { ToolbarItem(placement: .confirmationAction) { Button("Done") { dismiss() } } }
        .sheet(isPresented: $creating) {
            NavigationStack { NewGoalView(chatId: chatId) { goals.append($0) } }
        }
        .task { await load() }
        .refreshable { await load() }
    }

    private func load() async {
        defer { loading = false }
        guard let client = model.client else { return }
        do { goals = try await client.goals(chatId: chatId) } catch { model.show(error) }
    }

    private func replace(_ g: Goal) {
        if g.status == .archived { goals.removeAll { $0.id == g.id } }
        else if let i = goals.firstIndex(where: { $0.id == g.id }) { goals[i] = g }
    }
}

struct GoalRow: View {
    let goal: Goal
    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack {
                Text(goal.title).font(.headline)
                Spacer()
                GoalStatusBadge(status: goal.status)
            }
            Text(goal.progressLine).font(.caption).foregroundStyle(.secondary)
            if let p = goal.progress { ProgressView(value: p).tint(goal.status == .met ? .green : .accentColor) }
        }
        .padding(.vertical, 4)
    }
}

struct GoalStatusBadge: View {
    let status: Goal.Status
    var body: some View {
        Text(label)
            .font(.caption2.bold())
            .padding(.horizontal, 6).padding(.vertical, 2)
            .background(color.opacity(0.15), in: Capsule())
            .foregroundStyle(color)
    }
    private var label: String {
        switch status {
        case .active: return "Active"
        case .paused: return "Paused"
        case .met: return "Met 🎯"
        case .archived: return "Archived"
        }
    }
    private var color: Color {
        switch status {
        case .active: return .accentColor
        case .paused: return .secondary
        case .met: return .green
        case .archived: return .secondary
        }
    }
}

struct GoalDetailView: View {
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    @State var goal: Goal
    let onChange: (Goal) -> Void

    @State private var targetDraft = ""
    @State private var editingTarget = false
    @State private var confirmArchive = false
    @State private var reviewRun: RunLink?

    var body: some View {
        List {
            Section {
                if let outcome = goal.outcome, !outcome.isEmpty { Text(outcome) }
                LabeledContent("Metric", value: goal.metric)
                LabeledContent("Latest", value: goal.format(goal.value))
                Button {
                    targetDraft = goal.target.map { goal.format($0).components(separatedBy: " ").first ?? "" } ?? ""
                    editingTarget = true
                } label: {
                    LabeledContent("Target", value: goal.target.map { goal.format($0) } ?? "None")
                }
                .foregroundStyle(.primary)
                LabeledContent("Better", value: goal.direction == .down ? "Lower" : "Higher")
                Picker("Review", selection: Binding(get: { goal.cadence }, set: { c in Task { await patch(GoalPatch(cadence: c)) } })) {
                    ForEach(CadencePreset.allCases) { p in Text(p.label).tag(p.cron) }
                    if CadencePreset.allCases.allSatisfy({ $0.cron != goal.cadence }) { Text(goal.cadence).tag(goal.cadence) }
                }
            } header: {
                GoalStatusBadge(status: goal.status)
            }

            Section {
                Button { Task { await review() } } label: { Label("Review now", systemImage: "play.circle") }
                    .disabled(goal.status == .archived)
                if goal.status == .paused {
                    Button { Task { await patch(GoalPatch(status: .active)) } } label: { Label("Resume", systemImage: "play") }
                } else {
                    Button { Task { await patch(GoalPatch(status: .paused)) } } label: { Label("Pause reviews", systemImage: "pause") }
                }
                Button(role: .destructive) { confirmArchive = true } label: { Label("Archive", systemImage: "archivebox") }
            }

            Section("History") {
                if goal.history.isEmpty {
                    Text("Not measured yet. The first review will measure it.").foregroundStyle(.secondary)
                }
                ForEach(goal.history) { v in
                    VStack(alignment: .leading, spacing: 4) {
                        HStack {
                            Text(goal.format(v.value)).font(.headline.monospacedDigit())
                            Spacer()
                            Text(v.when).font(.caption).foregroundStyle(.secondary)
                        }
                        Text(v.evidence).font(.caption).foregroundStyle(.secondary).textSelection(.enabled)
                        if let bot = v.bot { Text("by \(bot)").font(.caption2).foregroundStyle(.tertiary) }
                    }
                    .padding(.vertical, 2)
                }
            }
        }
        .navigationTitle(goal.title)
        .navigationBarTitleDisplayMode(.inline)
        .alert("Target", isPresented: $editingTarget) {
            TextField("e.g. 100", text: $targetDraft).keyboardType(.decimalPad)
            Button("Save") {
                let t = Double(targetDraft.replacingOccurrences(of: ",", with: "."))
                Task { await patch(GoalPatch(target: t)) }
            }
            Button("Cancel", role: .cancel) {}
        } message: {
            Text(goal.unit.map { "In \($0)." } ?? "")
        }
        .confirmationDialog("Archive this goal?", isPresented: $confirmArchive, titleVisibility: .visible) {
            Button("Archive", role: .destructive) {
                Task {
                    await patch(GoalPatch(status: .archived))
                    dismiss()
                }
            }
        } message: {
            Text("Its reviews stop and bots no longer see it. The history is kept on the server.")
        }
        .sheet(item: $reviewRun) { r in NavigationStack { CloudRunView(chatId: goal.chatId, runId: r.id) } }
        .refreshable {
            if let g = try? await model.client?.goal(id: goal.id) { goal = g; onChange(g) }
        }
    }

    private func patch(_ p: GoalPatch) async {
        guard let client = model.client else { return }
        do {
            goal = try await client.updateGoal(id: goal.id, p)
            onChange(goal)
        } catch { model.show(error) }
    }

    private func review() async {
        guard let client = model.client else { return }
        do {
            if let runId = try await client.reviewGoal(id: goal.id) { reviewRun = RunLink(id: runId) }
        } catch { model.show(error) }
    }
}

struct NewGoalView: View {
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    let chatId: String
    let onCreate: (Goal) -> Void

    @State private var title = ""
    @State private var outcome = ""
    @State private var metric = ""
    @State private var unit = ""
    @State private var target = ""
    @State private var direction: Goal.Direction = .up
    @State private var cadence: CadencePreset = .weekly
    @State private var saving = false

    var body: some View {
        Form {
            Section {
                TextField("Goal, e.g. Grow signups", text: $title)
                TextField("What success looks like (optional)", text: $outcome, axis: .vertical).lineLimit(2...4)
            }
            Section {
                TextField("Metric, e.g. weekly signups", text: $metric)
                TextField("Unit (optional), e.g. signups", text: $unit).textInputAutocapitalization(.never)
                TextField("Target (optional)", text: $target).keyboardType(.decimalPad)
                Picker("Better", selection: $direction) {
                    Text("Higher").tag(Goal.Direction.up)
                    Text("Lower").tag(Goal.Direction.down)
                }
                .pickerStyle(.segmented)
            } header: {
                Text("How it's measured")
            } footer: {
                Text("Bots report each measurement with evidence: the command, query or source they used.")
            }
            Section("Review") {
                Picker("Schedule", selection: $cadence) {
                    ForEach(CadencePreset.allCases) { p in Text(p.label).tag(p) }
                }
            }
        }
        .navigationTitle("New goal")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
            ToolbarItem(placement: .confirmationAction) {
                Button("Create") { Task { await create() } }
                    .disabled(saving || title.trimmingCharacters(in: .whitespaces).isEmpty || metric.trimmingCharacters(in: .whitespaces).isEmpty)
            }
        }
    }

    private func create() async {
        guard let client = model.client else { return }
        saving = true
        defer { saving = false }
        let g = NewGoal(
            chatId: chatId, title: title, outcome: outcome.isEmpty ? nil : outcome, metric: metric, unit: unit.isEmpty ? nil : unit,
            target: Double(target.replacingOccurrences(of: ",", with: ".")), direction: direction, cadence: cadence.cron
        )
        do {
            onCreate(try await client.createGoal(g))
            dismiss()
        } catch { model.show(error) }
    }
}

/// "Edit to teach": rewrite a bot's reply the way it should have been; the Coach learns the preference.
struct TeachView: View {
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    let entry: ThreadEntry
    let chatId: String
    @State private var text = ""

    var body: some View {
        Form {
            Section {
                TextEditor(text: $text).frame(minHeight: 240).font(.body)
            } footer: {
                Text("Rewrite it the way \(model.bot(entry.botId)?.name ?? "the bot") should have answered. The Coach works out what your edit says about how you like things (tone, length, format, facts) and saves it to the bot's memory. One-off fixes aren't saved.")
            }
        }
        .navigationTitle("Edit to teach")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
            ToolbarItem(placement: .confirmationAction) {
                Button("Teach") {
                    model.teach(entry, chatId: chatId, better: text)
                    dismiss()
                }
                .disabled(text.trimmingCharacters(in: .whitespacesAndNewlines) == original.trimmingCharacters(in: .whitespacesAndNewlines))
            }
        }
        .onAppear { if text.isEmpty { text = original } }
    }

    private var original: String {
        let t = entry.turn?.displayText ?? entry.text
        return t.hasPrefix("☁️ ") ? String(t.dropFirst(3)) : t
    }
}
