import SwiftUI
import ForgeCore

// What the team still owes you in this chat (GET /chats/:id/todos): a compact capsule under the nav bar
// ("3 open · 1 waiting on you ›", hidden when nothing is open) that opens a sheet to close, drop or add items.

/// The capsule under the nav bar. The screen hides it when nothing is open.
struct OpenWorkCapsule: View {
    let todos: [Todo]
    let open: () -> Void

    var body: some View {
        let waiting = todos.filter(\.waitingOnYou).count
        Button(action: open) {
            HStack(spacing: 6) {
                Image(systemName: "checklist").foregroundStyle(Color.emberText)
                Text("\(todos.count) open")
                    .contentTransition(.numericText(value: Double(todos.count)))
                if waiting > 0 {
                    Text("·").foregroundStyle(.secondary)
                    Text("\(waiting) waiting on you")
                        .foregroundStyle(Color.warn)
                        .contentTransition(.numericText(value: Double(waiting)))
                }
                Image(systemName: "chevron.right").imageScale(.small).foregroundStyle(.secondary)
            }
            .font(.footnote.weight(.semibold))
            .lineLimit(1)
            .padding(.horizontal, 14)
            .frame(minHeight: 36)
            .floatingGlass(in: Capsule(), interactive: true, dense: true)
            .padding(.vertical, 4)
            .contentShape(Capsule())
        }
        .buttonStyle(.plain)
        .accessibilityLabel("\(todos.count) open" + (waiting > 0 ? ", \(waiting) waiting on you" : ""))
        .accessibilityHint("Shows what the team still owes you")
    }
}

/// The sheet: one row per open item, done and drop as swipes and in the context menu, the add field at the bottom.
/// Opens at 320 pt so the thread stays usable above it.
struct OpenWorkSheet: View {
    @Environment(AppModel.self) private var app
    @Environment(\.dismiss) private var dismiss
    let chatId: String
    let todos: Remote<[Todo]>
    @State private var newTitle = ""
    @State private var adding = false
    @State private var done = 0
    @FocusState private var fieldFocused: Bool

    var body: some View {
        NavigationStack {
            List {
                let items = todos.value ?? []
                if items.isEmpty, todos.value != nil {
                    Section {
                        EmptyState(icon: "checklist", title: "Nothing open",
                                   text: "When a bot starts background work or promises a follow-up, it shows up here until the result has reached you.")
                    }
                    .listRowBackground(Color.clear)
                }
                ForEach(items) { t in row(t) }
                if let error = todos.error, todos.value == nil {
                    InlineErrorRow(message: error) { await todos.retry() }
                }
            }
            .listStyle(.insetGrouped)
            .navigationTitle("What's open")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .confirmationAction) { Button("Done") { dismiss() } }
            }
            .forgeBar(.bottom) { addField.barPadding() }
            .sensoryFeedback(.success, trigger: done)
        }
        .presentationDetents([.height(320), .large])
        .presentationBackgroundInteraction(.enabled(upThrough: .height(320)))
        .presentationDragIndicator(.visible)
    }

    private func reload() async {
        await todos.load(app) { try await app.api.todos(chatId: chatId) }
    }

    private var addField: some View {
        HStack(spacing: Space.s) {
            TextField("Add something the team should not forget", text: $newTitle)
                .focused($fieldFocused)
                .submitLabel(.done)
                .onSubmit(add)
                .padding(.horizontal, 14)
                .frame(minHeight: 44)
                .background(Color.surface, in: Capsule())
                .onChange(of: newTitle) { _, v in if v.count > 160 { newTitle = String(v.prefix(160)) } }
            Button(action: add) {
                Image(systemName: "plus.circle.fill")
                    .font(.title)
                    .symbolRenderingMode(.palette)
                    .foregroundStyle(Color.onEmber, Color.emberFill)
                    .frame(width: 44, height: 44)
            }
            .buttonStyle(.plain)
            .disabled(newTitle.trimmed.count < 3 || adding)
            .opacity(newTitle.trimmed.count < 3 ? 0.4 : 1)
            .accessibilityLabel("Add")
        }
    }

    private func add() {
        let title = newTitle.trimmed
        guard title.count >= 3, !adding else { return }
        adding = true
        Task {
            let ok = await app.perform { try await app.api.addTodo(chatId: chatId, title: title) }
            if ok {
                newTitle = ""
                await reload()
            }
            adding = false
        }
    }

    private func set(_ t: Todo, _ status: String, note: String) {
        Task {
            let ok = await app.perform { try await app.api.setTodo(chatId: chatId, n: t.n, status: status, note: note) }
            if ok {
                if status == "done" { done += 1 }
                await reload()
            }
        }
    }

    private func row(_ t: Todo) -> some View {
        let owner = app.bot(t.owner)
        return VStack(alignment: .leading, spacing: 4) {
            HStack(alignment: .firstTextBaseline, spacing: Space.s) {
                Text("#\(t.n)").foregroundStyle(.secondary).monospacedDigit()
                Text(t.title).fixedSize(horizontal: false, vertical: true)
                Spacer(minLength: 4)
                state(t)
            }
            .font(.subheadline)
            HStack(spacing: 4) {
                if let owner {
                    Avatar(bot: owner, size: .xs)
                    Text(owner.name)
                } else {
                    Text("Added by you")
                }
                if t.isTask, let line = t.statusLine, !line.isEmpty {
                    Text("· \(line)").lineLimit(2)
                } else if let note = t.note, !note.isEmpty {
                    Text("· \(note)").lineLimit(1)
                }
            }
            .font(.caption).foregroundStyle(.secondary)
            if t.isTask, t.stage == "queued", let wake = t.wake, !wake.isEmpty {
                Text("Wakes when: \(wake)").font(.caption).foregroundStyle(.secondary)
            }
            if t.isTask, t.stage == "for_review", let q = t.question {
                VStack(alignment: .leading, spacing: 2) {
                    Text(q.question).font(.footnote.weight(.semibold))
                    ForEach(Array(q.options.enumerated()), id: \.offset) { i, o in
                        Text(i == q.recommended ? "• \(o) (recommended)" : "• \(o)").font(.caption)
                    }
                    Text("Answer with the buttons in the chat.").font(.caption2).foregroundStyle(.secondary)
                }
            }
            if t.isTask, let body = t.body, !body.isEmpty {
                DisclosureGroup("Details") {
                    Text(body).font(.caption.monospaced()).textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading)
                }
                .font(.caption)
            }
        }
        .padding(.vertical, 2)
        .accessibilityElement(children: .combine)
        .swipeActions(edge: .leading) {
            Button { set(t, "done", note: "closed by you") } label: { Label("Done", systemImage: "checkmark") }
                .tint(Color.ok)
        }
        .swipeActions(edge: .trailing) {
            Button(role: .destructive) { set(t, "dropped", note: "dropped by you") } label: { Label("Drop", systemImage: "xmark") }
                .tint(Color.bad)
        }
        .contextMenu {
            if t.isTask, t.stage == "queued", t.runStatus == nil {
                Button { startWorker(t) } label: { Label("Start a worker", systemImage: "play") }
            }
            Button { set(t, "done", note: "closed by you") } label: { Label("Done: it reached me", systemImage: "checkmark") }
            if let runId = t.runId {
                Button {
                    dismiss()
                    app.go(Route.run(runId))
                } label: { Label("Open run", systemImage: "cloud") }
            }
            Button(role: .destructive) { set(t, "dropped", note: "dropped by you") } label: {
                Label("Drop it", systemImage: "xmark")
            }
        }
    }

    private func startWorker(_ t: Todo) {
        Task {
            if await app.perform({ try await app.api.startTask(chatId: chatId, n: t.n) }) { await reload() }
        }
    }

    @ViewBuilder private func state(_ t: Todo) -> some View {
        if t.isTask, t.runStatus != "waiting", let stage = t.stage {
            switch stage {
            case "in_progress": Pill("In progress", icon: "circle.fill", tone: .ember)
            case "for_review": Pill("For review", tone: .warn)
            case "done": Pill("Done")
            case "canceled": Pill("Canceled")
            default: Pill("Queued")
            }
        } else if t.status == "waiting" {
            Pill("Waiting on you", tone: .warn)
        } else if t.runStatus == "running" {
            Pill("Running", icon: "circle.fill", tone: .ember)
        } else if t.runStatus == "queued" {
            Pill("Queued")
        } else if t.runStatus == "waiting" {
            Pill("Needs your OK", tone: .warn)
        } else {
            Pill("Open")
        }
    }
}
