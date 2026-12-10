import SwiftUI
import ForgeCore

/// Your chats: teams and solo chats, newest first, with what's new and what's working.
struct ChatListScreen: View {
    @Environment(AppModel.self) private var app
    @State private var query = ""

    private var filtered: [Chat] {
        let q = query.trimmed.lowercased()
        guard !q.isEmpty else { return app.chats }
        return app.chats.filter { c in
            c.title.lowercased().contains(q) || app.members(of: c).contains { $0.name.lowercased().contains(q) }
        }
    }

    var body: some View {
        List {
            Section {
                Button { app.tab = .build } label: {
                    HStack(spacing: 12) {
                        Image(systemName: "hammer.fill").font(.title3).foregroundStyle(Color.ember)
                            .frame(width: 40, height: 40)
                            .background(Color.ember.opacity(0.14), in: RoundedRectangle(cornerRadius: 12))
                        VStack(alignment: .leading, spacing: 2) {
                            Text("Build a team").font(.headline)
                            Text("Describe the work; Forge picks the bots.").font(.subheadline).foregroundStyle(.secondary)
                        }
                        Spacer()
                        Image(systemName: "chevron.right").foregroundStyle(.tertiary)
                    }
                }
                .buttonStyle(.plain)
            }
            content
        }
        .navigationTitle("Chats")
        .toolbar {
            ToolbarItem(placement: .topBarTrailing) {
                NavigationLink(value: Route.newChat) { Image(systemName: "plus") }
                    .accessibilityLabel("New chat with bots you pick")
            }
        }
        .searchable(text: $query, prompt: "Find a chat")
        .refreshable {
            await app.refreshChats()
            await app.refreshBots()
        }
    }

    @ViewBuilder private var content: some View {
        if !app.chatsLoaded {
            HStack { Spacer(); ProgressView(); Spacer() }.listRowBackground(Color.clear)
        } else if let error = app.chatsError, app.chats.isEmpty {
            Text(error).foregroundStyle(Color.bad)
        } else if app.chats.isEmpty {
            EmptyState(icon: "bubble.left.and.bubble.right", title: "No chats yet", text: "Build a team above, or tap + to pick bots yourself.")
                .listRowBackground(Color.clear)
        } else if filtered.isEmpty {
            Text("No chat matches \"\(query)\".").foregroundStyle(.secondary)
        } else {
            let teams = filtered.filter { $0.botIds.count > 1 }
            let solo = filtered.filter { $0.botIds.count <= 1 }
            if !teams.isEmpty {
                Section("Teams") { ForEach(teams) { c in row(c) } }
            }
            if !solo.isEmpty {
                Section("Solo") { ForEach(solo) { c in row(c) } }
            }
        }
    }

    private func row(_ c: Chat) -> some View {
        NavigationLink(value: Route.chat(c.id)) {
            ChatRow(chat: c, members: app.members(of: c), unread: app.unread.contains(c.id), snippetBot: app.bot(c.last?.botId))
        }
    }
}

struct ChatRow: View {
    let chat: Chat
    let members: [Bot]
    let unread: Bool
    let snippetBot: Bot?

    private var snippet: String {
        if let last = chat.last {
            let who = last.botId != nil ? "\(snippetBot?.name ?? "Bot"): " : "You: "
            return who + last.text
        }
        return members.isEmpty ? "No messages yet" : members.map(\.name).joined(separator: ", ")
    }

    var body: some View {
        HStack(spacing: 12) {
            Group {
                if members.count > 1 {
                    AvatarStack(bots: members, max: 3, size: .sm)
                } else if let b = members.first {
                    Avatar(bot: b, size: .md)
                } else {
                    Image(systemName: "bubble.left").frame(width: Avatar.Size.md.side, height: Avatar.Size.md.side)
                }
            }
            .frame(minWidth: 44, alignment: .leading)
            VStack(alignment: .leading, spacing: 3) {
                HStack(spacing: 6) {
                    Text(chat.title).font(.body.weight(unread ? .bold : .semibold)).lineLimit(1)
                    if chat.telegram == true {
                        Image(systemName: "paperplane").font(.caption).foregroundStyle(.secondary).accessibilityLabel("Linked to Telegram")
                    }
                    Spacer(minLength: 4)
                    Text(Format.ago(chat.last?.at ?? chat.updatedAt)).font(.caption).foregroundStyle(.secondary)
                }
                HStack(spacing: 6) {
                    Text(snippet).font(.subheadline).foregroundStyle(unread ? .primary : .secondary).lineLimit(2)
                    Spacer(minLength: 4)
                    if chat.busy == true {
                        Circle().fill(Color.ember).frame(width: 9, height: 9)
                            .phaseAnimator([1.0, 0.3]) { dot, phase in dot.opacity(phase) } animation: { _ in .easeInOut(duration: 0.8) }
                            .accessibilityLabel("Working")
                    } else if unread {
                        Circle().fill(Color.ember).frame(width: 9, height: 9).accessibilityLabel("New")
                    }
                }
            }
        }
        .padding(.vertical, 2)
    }
}
