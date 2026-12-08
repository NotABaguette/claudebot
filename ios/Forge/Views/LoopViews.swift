import SwiftUI
import ForgeCore

/// Loop mode for a chat: the chat's loops, and a way to start one.
struct LoopHubView: View {
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    let chatId: String

    @State private var loops: [RunRow] = []
    @State private var loaded = false

    var body: some View {
        List {
            Section {
                NavigationLink { LoopStartView(chatId: chatId) } label: {
                    Label("Start a loop", systemImage: "repeat")
                }
            } footer: {
                Text("A Master owns the goal. It writes a checklist for \"done\", then pushes your bots in loops: each loop it reads their results, steers the next one, and stops when every check passes or a cap is hit. It runs on your server, so you can close the app; you get a notification after every loop.")
            }
            if !loops.isEmpty {
                Section("Loops") {
                    ForEach(loops) { run in
                        NavigationLink { LoopView(chatId: chatId, runId: run.id) } label: {
                            VStack(alignment: .leading, spacing: 2) {
                                Text(run.title ?? "Loop").lineLimit(2)
                                Text(LoopFormat.statusText(model.runStatus[run.id] ?? run.status)).font(.caption).foregroundStyle(.secondary)
                            }
                        }
                    }
                }
            } else if loaded {
                Section { Text("No loops in this chat yet.").foregroundStyle(.secondary) }
            }
        }
        .navigationTitle("Loop mode")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar { ToolbarItem(placement: .confirmationAction) { Button("Done") { dismiss() } } }
        .task { await load() }
        .refreshable { await load() }
    }

    private func load() async {
        guard let client = model.client else { return }
        do {
            loops = try await client.runs(chatId: chatId).filter { $0.kind == "loop" }
        } catch { model.show(error) }
        loaded = true
    }
}

struct LoopStartView: View {
    @Environment(AppModel.self) private var model
    let chatId: String

    @State private var goal = ""
    @State private var maxLoops = 10
    @State private var budget = 5.0
    @State private var starting = false
    @State private var runId: String?

    var body: some View {
        if let runId {
            LoopView(chatId: chatId, runId: runId)
        } else {
            form
        }
    }

    private var form: some View {
        let members = model.members(of: chatId)
        return Form {
            Section {
                TextField("What should be true when the loop is done?", text: $goal, axis: .vertical).lineLimit(3...10)
            } header: {
                Text("Goal")
            } footer: {
                Text("Be concrete about the outcome (\"the API is deployed and its tests pass\"), not the steps. The Master turns it into a checklist.")
            }
            Section {
                Stepper("At most \(maxLoops) loop\(maxLoops == 1 ? "" : "s")", value: $maxLoops, in: 1...50)
                Stepper("Budget: $\(budget, specifier: "%.0f")", value: $budget, in: 1...50, step: 1)
            } header: {
                Text("Caps")
            } footer: {
                Text("The loop stops at whichever cap comes first. You can add loops or budget later and resume.")
            }
            Section("Workers") {
                ForEach(members) { b in
                    Label { Text(b.name) + Text(" · \(b.role)").foregroundStyle(.secondary) } icon: { Text(b.emoji) }
                        .lineLimit(1)
                }
            }
        }
        .navigationTitle("New loop")
        .navigationBarTitleDisplayMode(.inline)
        .onAppear {
            if goal.isEmpty { goal = model.chat(chatId)?.info.goal ?? "" }
        }
        .toolbar {
            ToolbarItem(placement: .confirmationAction) {
                Button("Start") { start() }.disabled(starting || goal.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
            }
        }
    }

    private func start() {
        starting = true
        Task {
            do {
                runId = try await model.startLoop(chatId: chatId, goal: goal, maxLoops: maxLoops, budgetUsd: budget)
                Haptics.success()
            } catch { model.show(error) }
            starting = false
        }
    }
}

/// A loop as it runs: progress against the checklist, the Master's reviews, the workers' messages, and a steer box.
struct LoopView: View {
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    let chatId: String
    let runId: String

    @State private var state: LoopState?
    @State private var items: [RunItem] = []
    @State private var steer = ""
    @State private var answered: Set<String> = []
    @State private var showActivity = false
    @State private var resuming = false
    @State private var confirmStop = false

    private var status: String { state?.status ?? "running" }

    var body: some View {
        List {
            if let state { header(state) }
            Section {
                ForEach(visibleItems) { item in row(item) }
                if state?.active == true {
                    HStack { ProgressView(); Text(state?.paused == true ? "Pausing after this loop…" : "Working…").foregroundStyle(.secondary) }
                }
            } header: {
                HStack {
                    Text("Timeline")
                    Spacer()
                    Toggle("Tool steps", isOn: $showActivity).toggleStyle(.button).controlSize(.mini).font(.caption2)
                }
            }
        }
        .safeAreaInset(edge: .bottom) {
            if status != "done" {
                HStack {
                    TextField(state?.active == false ? "Steer (used when you resume)" : "Steer the Master", text: $steer, axis: .vertical)
                        .lineLimit(1...4)
                        .textFieldStyle(.roundedBorder)
                    Button("Send") { send() }.disabled(steer.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                }
                .padding()
                .background(.bar)
            }
        }
        .navigationTitle(LoopFormat.statusText(status))
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .confirmationAction) { Button("Done") { dismiss() } }
            ToolbarItem(placement: .topBarLeading) {
                Menu {
                    if state?.active == true && state?.paused == false {
                        Button { act { try await $0.pauseLoop(runId: runId) } } label: { Label("Pause after this loop", systemImage: "pause") }
                    }
                    if state?.active == true && state?.paused == true {
                        Button { act { try await $0.resumeLoop(runId: runId) } } label: { Label("Keep going", systemImage: "play") }
                    }
                    if state?.canResume == true {
                        Button { resuming = true } label: { Label("Resume…", systemImage: "play") }
                    }
                    if state.map({ !$0.isFinished }) ?? true {
                        Button(role: .destructive) { confirmStop = true } label: { Label("Stop now", systemImage: "stop") }
                    }
                } label: { Image(systemName: "ellipsis.circle") }
            }
        }
        .confirmationDialog("Stop this loop now?", isPresented: $confirmStop, titleVisibility: .visible) {
            Button("Stop", role: .destructive) { act { try await $0.stop(runId: runId) } }
        } message: {
            Text("Workers stop mid-task. You can resume later; the Master keeps its checklist.")
        }
        .sheet(isPresented: $resuming) {
            if let state { ResumeLoopSheet(state: state) { loops, dollars in act { try await $0.resumeLoop(runId: runId, extraLoops: loops, extraBudgetUsd: dollars) } } }
        }
        .task(id: runId) { await follow() }
    }

    private var visibleItems: [RunItem] {
        showActivity ? items : items.filter { $0.kind != "activity" }
    }

    // MARK: header

    @ViewBuilder private func header(_ s: LoopState) -> some View {
        Section {
            Text(s.goal).font(.headline)
            VStack(alignment: .leading, spacing: 6) {
                ProgressView(value: Double(min(s.loop, s.maxLoops)), total: Double(s.maxLoops)) {
                    Text("Loop \(s.loop) of \(s.maxLoops)").font(.caption)
                }
                ProgressView(value: min(s.spentUsd, s.budgetUsd), total: s.budgetUsd) {
                    Text("$\(s.spentUsd, specifier: "%.2f") of $\(s.budgetUsd, specifier: "%.0f")").font(.caption)
                }
                .tint(s.spentUsd > s.budgetUsd * 0.8 ? .orange : .accentColor)
            }
            if s.pendingSteers > 0 {
                Label("\(s.pendingSteers) steer\(s.pendingSteers == 1 ? "" : "s") waiting for the Master", systemImage: "arrow.turn.down.right").font(.caption).foregroundStyle(.secondary)
            }
        }
        if !s.checklist.isEmpty {
            Section("Done when (\(s.checklist.filter(\.done).count)/\(s.checklist.count))") {
                ForEach(Array(s.checklist.enumerated()), id: \.offset) { _, c in CheckRow(check: c) }
            }
        }
    }

    // MARK: rows

    @ViewBuilder private func row(_ item: RunItem) -> some View {
        switch item.kind {
        case "loop":
            if let info = item.loop { LoopCard(info: info, text: item.text ?? "", bot: botNamed) }
        case "message":
            if item.bot == "You" {
                Label { Text(item.text ?? "") } icon: { Image(systemName: "arrow.turn.down.right") }
                    .font(.subheadline)
                    .padding(8)
                    .background(.tint.opacity(0.1), in: RoundedRectangle(cornerRadius: 10))
            } else {
                VStack(alignment: .leading, spacing: 4) {
                    BotHeader(bot: botNamed(item.bot))
                    MarkdownText(text: item.text ?? "")
                }
                .padding(.vertical, 4)
            }
        case "handoff":
            HandoffChip(from: botNamed(item.bot), to: botNamed(item.to), task: item.text ?? "")
        case "activity":
            Text(item.text ?? "").font(.caption.monospaced()).foregroundStyle(.secondary).lineLimit(2)
        case "approval":
            VStack(alignment: .leading, spacing: 6) {
                Label("Approve this action?", systemImage: "hand.raised").font(.subheadline.bold())
                Text(item.text ?? "").font(.caption.monospaced())
                if let tu = item.toolUseId, !answered.contains(tu) {
                    HStack {
                        Button("Allow") { confirm(tu, true) }.buttonStyle(.borderedProminent)
                        Button("Deny", role: .destructive) { confirm(tu, false) }.buttonStyle(.bordered)
                    }
                    .controlSize(.small)
                }
            }
        case "status":
            VStack(spacing: 2) {
                Text(LoopFormat.statusText(item.status ?? "")).font(.caption).foregroundStyle(.secondary)
                if let t = item.text, !t.isEmpty { Text(t).font(.caption2).foregroundStyle(.red) }
            }
            .frame(maxWidth: .infinity)
        default:
            EmptyView()
        }
    }

    private func botNamed(_ name: String?) -> Bot? {
        guard let name else { return nil }
        if name == "Master" { return Bot(id: "master", name: "Master", emoji: "🧭", role: "") }
        return model.members(of: chatId).first { $0.name.caseInsensitiveCompare(name) == .orderedSame }
            ?? Bot(id: "cloud-\(name)", name: name, emoji: "☁️", role: "")
    }

    // MARK: live

    private func refresh() async {
        guard let client = model.client else { return }
        if let s = try? await client.loop(runId: runId) {
            state = s
            model.runStatus[runId] = s.status
        }
    }

    private func follow() async {
        guard let client = model.client else { return }
        await refresh()
        while !Task.isCancelled {
            do {
                for try await item in client.streamRun(runId: runId) {
                    if !items.contains(where: { $0.id == item.id }) { items.append(item) }
                    if item.kind == "loop" || item.kind == "status" { await refresh() }
                }
            } catch {
                if Task.isCancelled { return }
            }
            await refresh()
            if state?.active != true { return }
            try? await Task.sleep(for: .seconds(2))
        }
    }

    /// Run a control action, then reconnect to the stream (a resumed loop starts streaming again).
    private func act(_ f: @escaping (BackendClient) async throws -> Void) {
        guard let client = model.client else { return }
        Task {
            do {
                try await f(client)
                Haptics.tap()
            } catch { model.show(error) }
            await refresh()
            if state?.active == true { await follow() }
        }
    }

    private func confirm(_ toolUseId: String, _ allow: Bool) {
        answered.insert(toolUseId)
        model.approvals.removeAll { $0.id == toolUseId }
        act { try await $0.confirm(runId: runId, toolUseId: toolUseId, allow: allow) }
    }

    private func send() {
        let text = steer.trimmingCharacters(in: .whitespacesAndNewlines)
        steer = ""
        act { try await $0.steerLoop(runId: runId, text: text) }
    }
}

private struct CheckRow: View {
    let check: LoopCheck
    var body: some View {
        HStack(alignment: .top, spacing: 8) {
            Image(systemName: check.done ? "checkmark.circle.fill" : "circle")
                .foregroundStyle(check.done ? .green : .secondary)
            VStack(alignment: .leading, spacing: 2) {
                Text(check.item).font(.subheadline)
                if check.done, !check.evidence.isEmpty {
                    Text(check.evidence).font(.caption).foregroundStyle(.secondary).lineLimit(3)
                }
            }
        }
    }
}

/// The Master's plan or review, or the start of a loop.
private struct LoopCard: View {
    let info: LoopInfo
    let text: String
    let bot: (String?) -> Bot?

    var body: some View {
        if info.phase == "start" {
            VStack(alignment: .leading, spacing: 6) {
                Text("Loop \(info.n) of \(info.maxLoops)").font(.subheadline.bold()).frame(maxWidth: .infinity, alignment: .center)
                directions
            }
            .padding(.vertical, 4)
        } else {
            VStack(alignment: .leading, spacing: 8) {
                HStack {
                    Text("🧭 Master").font(.subheadline.bold())
                    Text(info.phase == "plan" ? "Plan" : "Review of loop \(info.n)").font(.caption).foregroundStyle(.secondary)
                    Spacer()
                    if info.achieved == true {
                        Label("Goal achieved", systemImage: "checkmark.seal.fill").font(.caption.bold()).foregroundStyle(.green)
                    } else if let c = info.checklist {
                        Text("\(info.doneCount)/\(c.count)").font(.caption.monospacedDigit()).foregroundStyle(.secondary)
                    }
                }
                MarkdownText(text: text)
                if info.achieved != true, !(info.directions ?? []).isEmpty {
                    Text("Next loop").font(.caption.bold()).foregroundStyle(.secondary)
                    directions
                }
            }
            .padding(10)
            .background(.tint.opacity(0.07), in: RoundedRectangle(cornerRadius: 12))
        }
    }

    @ViewBuilder private var directions: some View {
        ForEach(Array((info.directions ?? []).enumerated()), id: \.offset) { _, d in
            HStack(alignment: .top, spacing: 6) {
                Text(d.isTeam ? "👥 Team" : "\(bot(d.bot)?.emoji ?? "🤖") \(d.bot)").font(.caption.bold())
                Text(d.task).font(.caption).foregroundStyle(.secondary)
            }
        }
    }
}

private struct ResumeLoopSheet: View {
    @Environment(\.dismiss) private var dismiss
    let state: LoopState
    let resume: (Int, Double) -> Void

    @State private var loops = 0
    @State private var dollars = 0.0

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    Stepper("Add \(loops) loop\(loops == 1 ? "" : "s")", value: $loops, in: 0...20)
                    Stepper("Add $\(dollars, specifier: "%.0f")", value: $dollars, in: 0...20, step: 1)
                } footer: {
                    Text("Now: loop \(state.loop) of \(state.maxLoops), $\(state.spentUsd, specifier: "%.2f") of $\(state.budgetUsd, specifier: "%.0f") spent. The Master keeps its checklist and picks up from its last review.")
                }
            }
            .navigationTitle("Resume loop")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Resume") {
                        resume(loops, dollars)
                        dismiss()
                    }
                }
            }
            .onAppear {
                if state.status == "limit" { loops = 3 }
                if state.status == "budget" { dollars = 2 }
            }
        }
        .presentationDetents([.medium])
    }
}
