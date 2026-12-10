import SwiftUI
import ForgeCore

/// A chat's goals (the web app's /chats/:id/goals): outcomes with a number the team measures, reviews on a schedule
/// and keeps improving.
struct GoalsScreen: View {
    let chatId: String
    @Environment(AppModel.self) private var app
    @State private var goals = Remote<[Goal]>()
    @State private var adding = false
    /// The goal whose history is open (one at a time, as on the web).
    @State private var openHistory: String?

    var body: some View {
        RemoteContent(goals) { list in
            if list.isEmpty {
                empty
            } else {
                goalList(list)
            }
        }
        .navigationTitle("Goals")
        .toolbar {
            ToolbarItem(placement: .primaryAction) {
                Button {
                    adding = true
                } label: {
                    Label("New goal", systemImage: "plus")
                }
            }
        }
        .task(id: app.stamp(.goals)) { await load() }
        .refreshable { await load() }
        .sheet(isPresented: $adding) {
            NewGoalSheet(chatId: chatId).environment(app)
        }
    }

    private func load() async {
        await goals.load(app) { try await app.api.goals(chatId: chatId) }
    }

    private var empty: some View {
        EmptyState(icon: "target", title: "No goals yet",
                   text: "A goal is an outcome with a number the team measures, reviews on a schedule and keeps improving.") {
            Button {
                adding = true
            } label: {
                Label("Set a goal", systemImage: "plus")
            }
            .buttonStyle(.borderedProminent)
            .tint(Color.ember)
        }
    }

    private func goalList(_ list: [Goal]) -> some View {
        List {
            ForEach(list) { g in
                GoalCardSection(goal: g, historyOpen: historyBinding(g.id))
            }
        }
    }

    private func historyBinding(_ id: String) -> Binding<Bool> {
        Binding(get: { openHistory == id }, set: { openHistory = $0 ? id : nil })
    }
}

// MARK: - One goal

/// The web app's goal card: title and status, the meter, the metric line, why it matters, the actions and the
/// measurements so far.
private struct GoalCardSection: View {
    let goal: Goal
    @Binding var historyOpen: Bool
    @Environment(AppModel.self) private var app

    var body: some View {
        Section {
            VStack(alignment: .leading, spacing: 8) {
                header
                if let fraction = goal.progress {
                    GoalMeterBar(fraction: fraction, met: goal.status == .met)
                }
                valueLine.font(.subheadline)
                if let outcome = goal.outcome, !outcome.isEmpty {
                    Text(outcome).font(.footnote).foregroundStyle(.secondary)
                }
                actions
            }
            .padding(.vertical, 4)
            DisclosureGroup(isExpanded: $historyOpen) {
                ForEach(Array(goal.history.enumerated()), id: \.offset) { _, measurement in
                    GoalHistoryLine(measurement: measurement)
                }
            } label: {
                Text("History (\(goal.history.count))").font(.subheadline)
            }
        }
    }

    private var header: some View {
        HStack(alignment: .firstTextBaseline, spacing: 8) {
            Text(goal.title).font(.headline)
            Spacer(minLength: 8)
            StatusPill(status: goal.status.rawValue)
        }
    }

    /// "weekly signups: **140** signups (target ≥ 200 signups)", the target muted.
    private var valueLine: Text {
        var line: Text = Text(verbatim: "\(goal.metric): ") + Text(verbatim: goal.valueText).bold() + Text(verbatim: goal.unitSuffix)
        if let target = goal.targetText {
            line = line + Text(verbatim: " \(target)").foregroundStyle(Color.secondary)
        }
        return line
    }

    private var actions: some View {
        HStack(spacing: 8) {
            ActButton("Review now") {
                try await app.api.reviewGoal(id: goal.id)
                app.show("Review started")
            }
            ActButton(goal.status == .paused ? "Resume" : "Pause") {
                try await app.api.updateGoal(id: goal.id, GoalPatch(status: goal.status == .paused ? .active : .paused))
                app.touch(.goals)
            }
            ActButton("Archive", role: .destructive, confirm: "Archive this goal?", confirmLabel: "Archive") {
                try await app.api.updateGoal(id: goal.id, GoalPatch(status: .archived))
                app.touch(.goals)
            }
        }
        .buttonStyle(.bordered)
        .controlSize(.small)
    }
}

/// How far the goal is from its first measurement to the target: ember while working, plain once met.
private struct GoalMeterBar: View {
    let fraction: Double
    let met: Bool

    var body: some View {
        let label = "\(Int((fraction * 100).rounded()))% of the way to the target"
        ProgressView(value: fraction)
            .tint(met ? Color.primary : Color.ember)
            .accessibilityLabel(label)
    }
}

/// One measurement: when, the value, and the evidence the bot gave.
private struct GoalHistoryLine: View {
    let measurement: GoalValue

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 10) {
            Text(Format.ago(measurement.at))
                .font(.footnote)
                .foregroundStyle(.secondary)
                .frame(minWidth: 40, alignment: .leading)
            Text(Goal.number(measurement.value))
                .font(.subheadline.bold())
                .monospacedDigit()
            MarkdownText(text: measurement.evidence)
                .font(.footnote)
                .frame(maxWidth: .infinity, alignment: .leading)
        }
    }
}

// MARK: - New goal

/// The web app's "New goal" sheet.
private struct NewGoalSheet: View {
    let chatId: String
    @Environment(AppModel.self) private var app
    @Environment(\.dismiss) private var dismiss
    @State private var title = ""
    @State private var outcome = ""
    @State private var metric = ""
    @State private var unit = ""
    @State private var target = ""
    @State private var direction: Goal.Direction = .up
    @State private var cadence = "0 9 * * 1"
    @State private var busy = false
    @State private var error: String?

    var body: some View {
        NavigationStack {
            Form {
                Section("Goal") {
                    TextField("Grow newsletter signups", text: $title)
                }
                Section("Why it matters (optional)") {
                    TextField("", text: $outcome, axis: .vertical)
                }
                metricSection
                targetSection
                cadenceSection
                if let error {
                    Section { Text(error).foregroundStyle(Color.bad) }
                }
            }
            .navigationTitle("New goal")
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

    private var metricSection: some View {
        Section("Metric") {
            TextField("weekly signups", text: $metric)
            LabeledContent("Unit") {
                TextField("", text: $unit)
                    .multilineTextAlignment(.trailing)
                    .textInputAutocapitalization(.never)
            }
        }
    }

    private var targetSection: some View {
        Section {
            Picker("Direction", selection: $direction) {
                Text("Higher is better").tag(Goal.Direction.up)
                Text("Lower is better").tag(Goal.Direction.down)
            }
            .pickerStyle(.segmented)
            .labelsHidden()
            LabeledContent("Target") {
                TextField("", text: $target)
                    .keyboardType(.decimalPad)
                    .multilineTextAlignment(.trailing)
            }
        }
    }

    private var cadenceSection: some View {
        Section {
            TextField("", text: $cadence)
                .font(.body.monospaced())
                .textInputAutocapitalization(.never)
                .autocorrectionDisabled()
        } header: {
            Text("Review cadence (cron)")
        } footer: {
            Text("Default: Mondays at 9:00.")
        }
    }

    private var canCreate: Bool { !title.trimmed.isEmpty && !metric.trimmed.isEmpty }

    private func create() {
        let goal = NewGoal.fromForm(chatId: chatId, title: title, outcome: outcome, metric: metric, unit: unit, target: target,
                                    direction: direction, cadence: cadence, timezone: currentTimeZone())
        busy = true
        error = nil
        Task {
            do {
                _ = try await app.api.createGoal(goal)
                app.touch(.goals)
                dismiss()
            } catch {
                self.error = app.message(error)
                app.fail(error, quiet: true)
            }
            busy = false
        }
    }
}
