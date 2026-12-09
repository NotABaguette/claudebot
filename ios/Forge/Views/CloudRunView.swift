import SwiftUI
import ForgeCore

/// Hand the goal to the team on your server: they keep working on the team machine after you close the app.
struct CloudRunStartView: View {
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    let chatId: String

    @State private var prompt = ""
    @State private var who = "team"
    @State private var deliverable = true
    @State private var budget = 2.0
    @State private var starting = false
    @State private var runId: String?

    var body: some View {
        if let runId {
            CloudRunView(chatId: chatId, runId: runId)
        } else {
            form
        }
    }

    private var form: some View {
        let chat = model.chat(chatId)
        let members = model.members(of: chatId)
        return Form {
            Section {
                TextField("What should the team get done?", text: $prompt, axis: .vertical).lineLimit(3...10)
            } footer: {
                Text("The team works on its machine as Claude Code sessions (shell, files, web), with your memory and skills, and keeps going after you close the app. You'll get a notification when they finish or need approval.")
            }
            if chat?.info.isGroup == true {
                Section("Who") {
                    Picker("Who", selection: $who) {
                        Text("Whole team (Lead coordinates)").tag("team")
                        ForEach(members) { b in Text("\(b.emoji) \(b.name) only").tag(b.id) }
                    }
                    .pickerStyle(.inline)
                    .labelsHidden()
                }
            }
            Section {
                Toggle("Check against a rubric", isOn: $deliverable)
                Stepper("Budget: $\(budget, specifier: "%.0f")", value: $budget, in: 1...20, step: 1)
            } footer: {
                Text("With a rubric, the run is graded against what \"done\" means and keeps going until it passes. The run stops at the budget.")
            }
            if chat?.info.repo != nil {
                Section { Label("Your repo is at /workspace/repo; work lands on a forge/ branch.", systemImage: "arrow.triangle.branch").font(.caption) }
            }
        }
        .navigationTitle("Background run")
        .navigationBarTitleDisplayMode(.inline)
        .onAppear {
            if prompt.isEmpty {
                let lastUser = model.thread(chatId).last { $0.kind == .user }?.text
                prompt = chat?.info.goal ?? lastUser ?? ""
            }
        }
        .toolbar {
            ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
            ToolbarItem(placement: .confirmationAction) {
                Button("Start") { start() }.disabled(starting || prompt.trimmingCharacters(in: .whitespaces).isEmpty)
            }
        }
    }

    private func start() {
        starting = true
        Task {
            do {
                let botId: String? = model.chat(chatId)?.info.isGroup == true ? (who == "team" ? nil : who) : model.chat(chatId)?.info.botIds.first
                runId = try await model.startCloudRun(chatId: chatId, botId: botId, prompt: prompt, deliverable: deliverable, budgetUsd: budget)
                Haptics.success()
            } catch { model.show(error) }
            starting = false
        }
    }
}

/// Live view of a background run while the app is open. Results also land in the chat via the feed.
struct CloudRunView: View {
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    let chatId: String
    let runId: String

    @State private var items: [RunItem] = []
    @State private var status = "running"
    @State private var reply = ""
    @State private var answered: Set<String> = []
    @State private var mode: ReplyMode = .queue
    @State private var rated: RunOutcome?

    var body: some View {
        List {
            ForEach(items) { item in row(item) }
            if status == "running" {
                HStack { ProgressView(); Text("Working…").foregroundStyle(.secondary) }
            } else if status == "queued" {
                HStack { Image(systemName: "hourglass"); Text("Queued: starts when a slot is free").foregroundStyle(.secondary) }
            }
            if ["done", "budget", "failed", "limit"].contains(status) {
                // the result often only proves itself later (a merged PR does this on its own)
                HStack {
                    Text(rated == nil ? "How did it turn out?" : "Thanks, noted.").font(.subheadline).foregroundStyle(.secondary)
                    Spacer()
                    Button { rated = .good; model.setOutcome(runId: runId, .good) } label: {
                        Label("Good", systemImage: rated == .good ? "checkmark.seal.fill" : "checkmark.seal")
                    }
                    Button { rated = .bad; model.setOutcome(runId: runId, .bad) } label: {
                        Label("Bad", systemImage: rated == .bad ? "xmark.seal.fill" : "xmark.seal")
                    }
                }
                .buttonStyle(.bordered).controlSize(.small)
                .listRowSeparator(.hidden)
            }
        }
        .listStyle(.plain)
        .safeAreaInset(edge: .bottom) {
            if ["waiting", "done", "running", "queued"].contains(status) {
                HStack {
                    TextField(status == "running" ? "Message while it works" : "Reply to the team", text: $reply)
                        .textFieldStyle(.roundedBorder)
                    if status == "running" {
                        Menu {
                            ForEach(ReplyMode.allCases, id: \.self) { m in
                                Button(m.label) { mode = m; send() }
                            }
                        } label: {
                            Text("Send")
                        } primaryAction: { send() }
                        .disabled(reply.isEmpty)
                    } else {
                        Button("Send") { send() }.disabled(reply.isEmpty)
                    }
                }
                .padding()
                .background(.bar)
            }
        }
        .navigationTitle(title)
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .confirmationAction) { Button("Done") { dismiss() } }
            if status == "running" || status == "queued" {
                ToolbarItem(placement: .topBarLeading) {
                    Button("Stop", role: .destructive) { Task { try? await model.client?.stop(runId: runId) } }
                }
            }
        }
        .task(id: runId) { await follow() }
    }

    private var title: String {
        switch status {
        case "done": return "Finished"
        case "waiting": return "Needs you"
        case "failed", "stream_error": return "Failed"
        case "budget": return "Budget reached"
        case "queued": return "Queued"
        case "stopped": return "Stopped"
        default: return "Running on your server"
        }
    }

    @ViewBuilder private func row(_ item: RunItem) -> some View {
        switch item.kind {
        case "message":
            VStack(alignment: .leading, spacing: 4) {
                BotHeader(bot: botNamed(item.bot))
                MarkdownText(text: item.text ?? "")
            }
            .padding(.vertical, 4)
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
            Text(statusText(item.status)).font(.caption).foregroundStyle(.secondary).frame(maxWidth: .infinity)
        default:
            EmptyView()
        }
    }

    private func botNamed(_ name: String?) -> Bot? {
        guard let name else { return nil }
        return model.members(of: chatId).first { $0.name.caseInsensitiveCompare(name) == .orderedSame }
            ?? Bot(id: "cloud-\(name)", name: name, emoji: "☁️", role: "")
    }

    private func statusText(_ s: String?) -> String {
        switch s {
        case "running": return "Running"
        case "done": return "✅ Done"
        case "waiting": return "⏸ Waiting for you"
        case "budget": return "💸 Stopped at budget"
        case "failed": return "❌ Failed"
        case "queued": return "⏳ Queued"
        case "stopped": return "⏹ Stopped"
        default: return s ?? ""
        }
    }

    private func follow() async {
        guard let client = model.client else { return }
        // reconnect while the run is live (streams can drop on network changes)
        while !Task.isCancelled {
            do {
                for try await item in client.streamRun(runId: runId) {
                    if !items.contains(where: { $0.id == item.id }) { items.append(item) }
                    if item.kind == "status", let s = item.status { status = s }
                }
            } catch {
                if Task.isCancelled { return }
            }
            if ["done", "failed", "budget", "waiting", "stopped", "limit"].contains(status) { return }
            try? await Task.sleep(for: .seconds(2))
        }
    }

    private func confirm(_ toolUseId: String, _ allow: Bool) {
        answered.insert(toolUseId)
        model.approvals.removeAll { $0.id == toolUseId }
        Task {
            do { try await model.client?.confirm(runId: runId, toolUseId: toolUseId, allow: allow) } catch { model.show(error) }
            status = "running"
            await follow()
        }
    }

    private func send() {
        let text = reply
        let how = mode
        reply = ""
        mode = .queue
        Task {
            do {
                if status == "running" { try await model.client?.reply(runId: runId, text: text, mode: how) }
                else { try await model.client?.reply(runId: runId, text: text) }
                status = "running"
                await follow()
            } catch { model.show(error) }
        }
    }
}
