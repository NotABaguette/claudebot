import SwiftUI
import ForgeCore

struct NewChatView: View {
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    var onCreate: (String) -> Void

    @State private var selected: [String] = []
    @State private var leadId: String?
    @State private var title = ""
    @State private var editingBot: Bot?

    var body: some View {
        NavigationStack {
            List {
                Section {
                    ForEach(TeamTemplate.all) { t in
                        Button {
                            finish(model.createChat(from: t))
                        } label: {
                            HStack(spacing: 12) {
                                Text(t.make().map(\.emoji).joined()).font(.title3)
                                VStack(alignment: .leading) {
                                    Text(t.name).font(.headline)
                                    Text(t.summary).font(.caption).foregroundStyle(.secondary)
                                }
                            }
                        }
                        .tint(.primary)
                    }
                } header: {
                    Text("Start a team")
                } footer: {
                    Text("Each team has a Lead who plans and hands work to specialists. You can edit every bot later.")
                }

                if !model.bots.isEmpty {
                    Section {
                        ForEach(model.bots) { b in
                            Button { toggle(b.id) } label: {
                                HStack {
                                    Text(b.emoji)
                                    VStack(alignment: .leading) {
                                        Text(b.name)
                                        Text(b.role).font(.caption).foregroundStyle(.secondary).lineLimit(1)
                                    }
                                    Spacer()
                                    if leadId == b.id && selected.count > 1 { Text("Lead").font(.caption.bold()).foregroundStyle(.tint) }
                                    Image(systemName: selected.contains(b.id) ? "checkmark.circle.fill" : "circle")
                                        .foregroundStyle(selected.contains(b.id) ? Color.accentColor : Color.secondary)
                                }
                            }
                            .tint(.primary)
                            .contextMenu {
                                if selected.contains(b.id) { Button("Make Lead") { leadId = b.id } }
                            }
                        }
                        if !selected.isEmpty {
                            TextField("Chat name (optional)", text: $title)
                            Button(selected.count == 1 ? "Chat with \(model.bot(selected[0])?.name ?? "bot")" : "Create team of \(selected.count)") {
                                finish(model.createChat(title: title, botIds: selected, leadId: leadId))
                            }
                            .bold()
                        }
                    } header: {
                        Text("Or pick your own bots")
                    } footer: {
                        Text("One bot for a 1:1 chat, 2–5 for a team. Long-press a selected bot to make it the Lead.")
                    }
                }

                Section {
                    Button { editingBot = Bot(name: "", role: "") } label: { Label("New bot", systemImage: "plus") }
                }
            }
            .navigationTitle("New chat")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } } }
            .sheet(item: $editingBot) { b in
                NavigationStack { BotEditor(bot: b) { saved in toggle(saved.id) } }
            }
        }
    }

    private func toggle(_ id: String) {
        if let i = selected.firstIndex(of: id) {
            selected.remove(at: i)
            if leadId == id { leadId = selected.first }
        } else if selected.count < 5 {
            selected.append(id)
            if leadId == nil { leadId = id }
        }
    }

    private func finish(_ id: String) {
        dismiss()
        onCreate(id)
    }
}
