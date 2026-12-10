import SwiftUI
import ForgeCore

/// What the team still owes you in this chat (GET /chats/:id/todos), under the header: collapsed to one line,
/// opened to close, drop or add items.
struct OpenWorkPanel: View {
    @Environment(AppModel.self) private var app
    let chatId: String
    @Binding var open: Bool
    @State private var todos = Remote<[Todo]>()
    @State private var newTitle = ""

    var body: some View {
        let items = todos.value ?? []
        Group {
            if !items.isEmpty || open {
                VStack(alignment: .leading, spacing: 10) {
                    header(items)
                    if open { content(items) }
                }
                .padding(12)
                .background(.bar)
                .overlay(alignment: .bottom) { Divider() }
            }
        }
        .task(id: app.stamp(.todos)) { await load() }
    }

    private func load() async {
        await todos.load(app) { try await app.api.todos(chatId: chatId) }
    }

    private func header(_ items: [Todo]) -> some View {
        let waiting = items.filter(\.waitingOnYou).count
        return Button {
            withAnimation(.snappy) { open.toggle() }
        } label: {
            HStack(spacing: 8) {
                Image(systemName: "checklist")
                Text(items.isEmpty ? "Nothing open" : "\(items.count) open").font(.subheadline.weight(.semibold))
                if !open {
                    Text(items.map(\.title).joined(separator: " · ")).font(.footnote).foregroundStyle(.secondary).lineLimit(1)
                    if waiting > 0 { Pill("⏳ \(waiting) waiting on you", tint: .warn) }
                }
                Spacer(minLength: 4)
                Image(systemName: "chevron.down").rotationEffect(.degrees(open ? 180 : 0)).foregroundStyle(.secondary)
            }
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
    }

    @ViewBuilder private func content(_ items: [Todo]) -> some View {
        if items.isEmpty {
            Text("Nothing is owed right now. When a bot starts background work or promises a follow-up, it shows up here until the result has reached you.")
                .font(.footnote).foregroundStyle(.secondary)
        }
        ForEach(items) { t in row(t) }
        HStack {
            TextField("Add something the team should not forget", text: $newTitle)
                .textFieldStyle(.roundedBorder)
                .onChange(of: newTitle) { _, v in if v.count > 160 { newTitle = String(v.prefix(160)) } }
            ActButton {
                try await app.api.addTodo(chatId: chatId, title: newTitle.trimmed)
                newTitle = ""
                await load()
            } label: {
                Label("Add", systemImage: "plus")
            }
            .disabled(newTitle.trimmed.count < 3)
        }
    }

    private func row(_ t: Todo) -> some View {
        let owner = app.bot(t.owner)
        return HStack(alignment: .top, spacing: 8) {
            VStack(alignment: .leading, spacing: 3) {
                Text("#\(t.n) \(t.title)").font(.subheadline)
                HStack(spacing: 4) {
                    if let owner {
                        Avatar(bot: owner, size: .xs)
                        Text(owner.name)
                    } else {
                        Text("Added by you")
                    }
                    if let note = t.note, !note.isEmpty { Text("· \(note)").lineLimit(1) }
                    if let runId = t.runId {
                        NavigationLink(value: Route.run(runId)) { Text("· open run") }
                    }
                }
                .font(.caption).foregroundStyle(.secondary)
            }
            Spacer(minLength: 4)
            state(t)
            ActButton {
                try await app.api.setTodo(chatId: chatId, n: t.n, status: "done", note: "closed by you")
                await load()
            } label: { Image(systemName: "checkmark") }
                .accessibilityLabel("Done: its result has reached me")
            ActButton {
                try await app.api.setTodo(chatId: chatId, n: t.n, status: "dropped", note: "dropped by you")
                await load()
            } label: { Image(systemName: "xmark") }
                .accessibilityLabel("Drop it: I no longer want this")
        }
        .buttonStyle(.borderless)
    }

    @ViewBuilder private func state(_ t: Todo) -> some View {
        if t.status == "waiting" {
            Pill("Waiting on you", tint: .warn)
        } else if t.runStatus == "running" {
            Pill("Running", tint: .ember)
        } else if t.runStatus == "queued" {
            Pill("Queued")
        } else if t.runStatus == "waiting" {
            Pill("Needs your approval", tint: .warn)
        } else {
            Pill("Open")
        }
    }
}
