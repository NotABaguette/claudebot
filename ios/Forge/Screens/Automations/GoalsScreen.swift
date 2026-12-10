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
        RemoteContent(goals, placeholder: { GoalsSkeleton() }) { list in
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
            .emberProminent()
            .controlSize(.large)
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
        Binding(get: { openHistory == id }, set: { open in withMotion(Motion.smooth) { openHistory = open ? id : nil } })
    }
}

/// Two goal cards while the list first loads.
private struct GoalsSkeleton: View {
    var body: some View {
        List {
            ForEach(0..<2, id: \.self) { _ in
                Section {
                    VStack(alignment: .leading, spacing: Space.s) {
                        HStack { Text("Grow newsletter signups").font(.headline); Spacer(); Pill("Active") }
                        Capsule().frame(height: 6)
                        Text("weekly signups: 140 signups (target ≥ 200)").font(.subheadline)
                    }
                    .padding(.vertical, Space.xs)
                    Text("History (4)").font(.subheadline)
                }
            }
        }
    }
}

// MARK: - One goal

/// The web app's goal card: title, status and a menu of what you can do with it, the meter, the metric line, why it
/// matters and the measurements so far. Swipe to archive.
private struct GoalCardSection: View {
    let goal: Goal
    @Binding var historyOpen: Bool
    @Environment(AppModel.self) private var app
    @Environment(\.dynamicTypeSize) private var type
    @State private var archiving = false
    @State private var archived = 0

    var body: some View {
        Section {
            VStack(alignment: .leading, spacing: Space.s) {
                header
                if let fraction = goal.progress {
                    GoalMeter(fraction: fraction, met: goal.status == .met)
                }
                valueLine
                    .font(.subheadline)
                    .contentTransition(.numericText(value: goal.value ?? 0))
                    .motion(Motion.smooth, value: goal.value)
                if let outcome = goal.outcome, !outcome.isEmpty {
                    Text(outcome).font(.footnote).foregroundStyle(.secondary)
                }
            }
            .padding(.vertical, Space.xs)
            .swipeActions(edge: .trailing) {
                Button(role: .destructive) { archiving = true } label: { Label("Archive", systemImage: "archivebox") }
            }
            .swipeActions(edge: .leading, allowsFullSwipe: true) {
                Button { review() } label: { Label("Review now", systemImage: "arrow.clockwise") }
                    .tint(Color.emberFill)
            }
            .contextMenu { actions }
            DisclosureGroup(isExpanded: $historyOpen) {
                ForEach(Array(goal.history.enumerated()), id: \.offset) { _, measurement in
                    GoalHistoryLine(measurement: measurement)
                }
            } label: {
                Text("History (\(goal.history.count))")
                    .font(.subheadline)
                    .contentTransition(.numericText(value: Double(goal.history.count)))
            }
        }
        .confirmDestructive("Archive \"\(goal.title)\"?", isPresented: $archiving, actionLabel: "Archive goal",
                            message: "The team stops reviewing it. Its history is kept.") { archive() }
        .sensoryFeedback(.destructive, trigger: archived)
    }

    private var header: some View {
        let layout = type.isAccessibilitySize ? AnyLayout(VStackLayout(alignment: .leading, spacing: Space.xs))
                                              : AnyLayout(HStackLayout(alignment: .firstTextBaseline, spacing: Space.s))
        return layout {
            Text(goal.title).font(.headline)
                .accessibilityAddTraits(.isHeader)
            if !type.isAccessibilitySize { Spacer(minLength: Space.s) }
            HStack(spacing: Space.xs) {
                StatusPill(status: goal.status.rawValue)
                Menu {
                    actions
                } label: {
                    Image(systemName: "ellipsis.circle")
                        .font(.title3)
                        .foregroundStyle(Color.emberText)
                        .hitTarget()
                }
                .accessibilityLabel("Goal actions")
            }
        }
    }

    @ViewBuilder private var actions: some View {
        Button { review() } label: { Label("Review now", systemImage: "arrow.clockwise") }
        Button { setPaused(goal.status != .paused) } label: {
            Label(goal.status == .paused ? "Resume" : "Pause", systemImage: goal.status == .paused ? "play.circle" : "pause.circle")
        }
        Divider()
        Button(role: .destructive) { archiving = true } label: { Label("Archive", systemImage: "archivebox") }
    }

    /// "weekly signups: **140** signups (target ≥ 200 signups)", the target muted.
    private var valueLine: Text {
        var line: Text = Text(verbatim: "\(goal.metric): ") + Text(verbatim: goal.valueText).bold().monospacedDigit() + Text(verbatim: goal.unitSuffix)
        if let target = goal.targetText {
            line = line + Text(verbatim: " \(target)").foregroundStyle(Color.secondary)
        }
        return line
    }

    private func review() {
        Task {
            await app.perform {
                try await app.api.reviewGoal(id: goal.id)
                app.show("Review started", kind: .success)
            }
        }
    }

    private func setPaused(_ paused: Bool) {
        Task {
            await app.perform {
                try await app.api.updateGoal(id: goal.id, GoalPatch(status: paused ? .paused : .active))
                app.touch(.goals)
                app.show(paused ? "Paused" : "Resumed", kind: .success)
            }
        }
    }

    private func archive() {
        Task {
            let ok = await app.perform {
                try await app.api.updateGoal(id: goal.id, GoalPatch(status: .archived))
                app.touch(.goals)
            }
            if ok { archived += 1 }
        }
    }
}

/// How far the goal is from its first measurement to the target: ember while working, green once met. The fill
/// glides to a new value.
private struct GoalMeter: View {
    let fraction: Double
    let met: Bool

    var body: some View {
        Gauge(value: fraction) {
            EmptyView()
        }
        .gaugeStyle(.linearCapacity)
        .tint(met ? Color.ok : Color.ember)
        .motion(Motion.smooth, value: fraction)
        .motion(Motion.smooth, value: met)
        .accessibilityLabel("Progress to the target")
        .accessibilityValue(met ? "Met" : "\(Int((fraction * 100).rounded())) percent")
    }
}

/// One measurement: when, the value, and the evidence the bot gave.
private struct GoalHistoryLine: View {
    let measurement: GoalValue
    @Environment(\.dynamicTypeSize) private var type

    var body: some View {
        let layout = type.isAccessibilitySize ? AnyLayout(VStackLayout(alignment: .leading, spacing: Space.xs))
                                              : AnyLayout(HStackLayout(alignment: .firstTextBaseline, spacing: 10))
        layout {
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
        .accessibilityElement(children: .combine)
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
    @State private var discarding = false
    @FocusState private var focus: Field?

    private enum Field: Hashable { case title, outcome, metric, unit, target, cadence }

    private var dirty: Bool { !title.isEmpty || !outcome.isEmpty || !metric.isEmpty || !unit.isEmpty || !target.isEmpty }

    var body: some View {
        NavigationStack {
            Form {
                Section("Goal") {
                    TextField("Grow newsletter signups", text: $title)
                        .focused($focus, equals: .title)
                        .submitLabel(.next)
                        .onSubmit { focus = .outcome }
                }
                Section("Why it matters (optional)") {
                    TextField("So the launch has an audience", text: $outcome, axis: .vertical)
                        .focused($focus, equals: .outcome)
                }
                metricSection
                targetSection
                cadenceSection
                if let error {
                    Section {
                        Label(error, systemImage: "exclamationmark.triangle.fill")
                            .font(.footnote)
                            .foregroundStyle(Color.bad)
                    }
                }
            }
            .scrollDismissesKeyboard(.interactively)
            .navigationTitle("New goal")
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
                ToolbarItemGroup(placement: .keyboard) {
                    if focus == .target {
                        Spacer()
                        Button("Done") { focus = nil }
                    }
                }
            }
            .confirmDestructive("Discard this goal?", isPresented: $discarding, actionLabel: "Discard") { dismiss() }
            .onAppear { focus = .title }
        }
        .interactiveDismissDisabled(dirty)
    }

    private var metricSection: some View {
        Section("Metric") {
            TextField("weekly signups", text: $metric)
                .focused($focus, equals: .metric)
                .submitLabel(.next)
                .onSubmit { focus = .unit }
                .accessibilityLabel("Metric")
            LabeledContent("Unit") {
                TextField("signups", text: $unit)
                    .multilineTextAlignment(.trailing)
                    .textInputAutocapitalization(.never)
                    .focused($focus, equals: .unit)
                    .submitLabel(.next)
                    .onSubmit { focus = .target }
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
                TextField("200", text: $target)
                    .keyboardType(.decimalPad)
                    .multilineTextAlignment(.trailing)
                    .monospacedDigit()
                    .focused($focus, equals: .target)
            }
        }
    }

    private var cadenceSection: some View {
        Section {
            TextField("0 9 * * 1", text: $cadence)
                .font(.body.monospaced())
                .textInputAutocapitalization(.never)
                .autocorrectionDisabled()
                .focused($focus, equals: .cadence)
                .submitLabel(.done)
                .accessibilityLabel("Review cadence, as a cron line")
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
        focus = nil
        busy = true
        error = nil
        Task {
            do {
                _ = try await app.api.createGoal(goal)
                app.touch(.goals)
                app.show("Goal set", kind: .success)
                dismiss()
            } catch {
                withMotion(Motion.smooth) { self.error = app.message(error) }
                app.fail(error, quiet: true)
            }
            busy = false
        }
    }
}
