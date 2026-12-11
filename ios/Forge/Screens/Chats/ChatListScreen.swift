import SwiftUI
import ForgeCore

/// Your chats: teams and solo chats, newest first, with what's new and what's working. Rows swipe (read / unread,
/// delete) and long-press (settings, background work, delete); the list reorders with a spring when a chat gets a
/// new message, but not while you're scrolling it.
struct ChatListScreen: View {
    @Environment(AppModel.self) private var app
    @State private var query = ""
    /// New chat with bots you pick: a sheet, the compose idiom.
    @State private var composing = false
    @State private var deleting: Chat?
    /// Chats deleted from here (the heavy haptic).
    @State private var deleted = 0
    /// The order shown when you started scrolling; a reorder waits until the list is still again.
    @State private var frozenOrder: [String]?

    /// The chats in the order shown: the app's order, or the order frozen while you scroll.
    private var ordered: [Chat] {
        guard let frozenOrder else { return app.chats }
        let byId = Dictionary(app.chats.map { ($0.id, $0) }, uniquingKeysWith: { a, _ in a })
        let kept = frozenOrder.compactMap { byId[$0] }
        let known = Set(frozenOrder)
        return app.chats.filter { !known.contains($0.id) } + kept
    }

    private var filtered: [Chat] {
        let q = query.trimmed.lowercased()
        guard !q.isEmpty else { return ordered }
        return ordered.filter { c in
            c.title.lowercased().contains(q) || app.members(of: c).contains { $0.name.lowercased().contains(q) }
        }
    }

    /// The "Build a team" card shows while you have only a chat or two; after that it lives in the compose menu.
    private var showsBuildCard: Bool {
        app.chatsLoaded && (1...2).contains(app.chats.count) && query.trimmed.isEmpty
    }

    var body: some View {
        List {
            if showsBuildCard {
                Section { BuildTeamCard { app.tab = .build } }
            }
            content
        }
        .motion(Motion.smooth, value: filtered.map(\.id))
        .motion(Motion.smooth, value: showsBuildCard)
        .onScrollPhaseChange { _, phase in
            if phase == .idle {
                if frozenOrder != nil { withMotion(Motion.smooth) { frozenOrder = nil } }
            } else if frozenOrder == nil {
                frozenOrder = app.chats.map(\.id)
            }
        }
        .navigationTitle("Chats")
        .toolbar {
            ToolbarItem(placement: .primaryAction) { composeMenu }
        }
        .searchable(text: $query, placement: .navigationBarDrawer(displayMode: .always), prompt: "Find a chat")
        .refreshable {
            await app.refreshChats()
            await app.refreshBots()
        }
        .sheet(isPresented: $composing) { newChatSheet }
        // A chat was created (or another screen opened): the sheet goes, the chat shows.
        .onChange(of: app.chatsPath) { if composing { composing = false } }
        .confirmDestructive(item: $deleting, title: { "Delete \"\($0.title)\"?" }, actionLabel: "Delete chat",
                            message: { _ in "Its conversation, pages, schedules and triggers are removed." }) { chat in
            delete(chat)
        }
        .sensoryFeedback(.destructive, trigger: deleted)
    }

    // MARK: parts

    private var composeMenu: some View {
        Menu {
            Button { app.tab = .build } label: {
                Label("Build a team", systemImage: "hammer")
                Text("Forge picks the bots")
            }
            Button { composing = true } label: {
                Label("Pick bots yourself", systemImage: "person.2")
            }
        } label: {
            Image(systemName: "square.and.pencil")
        }
        .accessibilityLabel("New chat")
    }

    private var newChatSheet: some View {
        NavigationStack {
            TeamEditorScreen(chatId: nil)
                .toolbar {
                    ToolbarItem(placement: .cancellationAction) {
                        Button("Cancel") { composing = false }
                    }
                }
        }
        .environment(app)
        .presentationDetents([.large])
    }

    @ViewBuilder private var content: some View {
        if !app.chatsLoaded {
            Section {
                ForEach(0..<6, id: \.self) { i in
                    ChatRow.placeholder(i).skeleton()
                }
            }
        } else if let error = app.chatsError, app.chats.isEmpty {
            LoadErrorView(message: error, retry: { await app.refreshChats() })
                .listRowBackground(Color.clear)
        } else if app.chats.isEmpty {
            WelcomeState(build: { app.tab = .build }, pick: { composing = true })
                .listRowBackground(Color.clear)
        } else if filtered.isEmpty {
            ContentUnavailableView.search(text: query)
                .listRowBackground(Color.clear)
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
        let unread = app.unread.contains(c.id)
        return NavigationLink(value: Route.chat(c.id)) {
            ChatRow(chat: c, members: app.members(of: c), unread: unread, snippetBot: app.bot(c.last?.botId))
        }
        .swipeActions(edge: .leading, allowsFullSwipe: true) {
            Button { toggleUnread(c) } label: {
                Label(unread ? "Read" : "Unread", systemImage: unread ? "envelope.open.fill" : "envelope.badge.fill")
            }
            .tint(.blue)
        }
        .swipeActions(edge: .trailing, allowsFullSwipe: false) {
            Button { deleting = c } label: {
                Label("Delete", systemImage: "trash.fill")
            }
            .tint(.red)
        }
        .contextMenu {
            Button { app.go(.teamSettings(c.id)) } label: {
                Label(c.isTeam ? "Team settings" : "Chat settings", systemImage: "slider.horizontal.3")
            }
            Button { app.go(.chatRuns(c.id)) } label: {
                Label("Background work", systemImage: "cloud")
            }
            Button { toggleUnread(c) } label: {
                Label(unread ? "Mark as read" : "Mark as unread", systemImage: unread ? "envelope.open" : "envelope.badge")
            }
            Divider()
            Button(role: .destructive) { deleting = c } label: {
                Label("Delete", systemImage: "trash")
            }
        } preview: {
            ChatPreview(chat: c, members: app.members(of: c), snippetBot: app.bot(c.last?.botId))
                .environment(app)
        }
    }

    // MARK: actions

    private func toggleUnread(_ c: Chat) {
        withMotion(Motion.snappy) {
            if app.unread.contains(c.id) { app.unread.remove(c.id) } else { app.unread.insert(c.id) }
        }
    }

    /// Removes the row at once (it animates out), deletes on the server, and puts it back if that failed.
    private func delete(_ c: Chat) {
        withMotion(Motion.smooth) {
            app.chats.removeAll { $0.id == c.id }
            app.unread.remove(c.id)
        }
        Task {
            let ok = await app.perform { try await app.api.deleteChat(id: c.id) }
            if ok { deleted += 1 }
            app.touch(.chats)
        }
    }
}

// MARK: - Build a team

/// The ember card at the top of a short chat list: describe the work and Forge picks the bots.
private struct BuildTeamCard: View {
    let open: () -> Void

    var body: some View {
        Button(action: open) {
            HStack(spacing: Space.m) {
                Image(systemName: "hammer.fill")
                    .font(.title3)
                    .foregroundStyle(Color.onEmber)
                    .frame(width: 40, height: 40)
                    .background(Color.emberFill, in: .forge(Radius.field))
                    .accessibilityHidden(true)
                VStack(alignment: .leading, spacing: Space.xxs) {
                    Text("Build a team").font(.headline)
                    Text("Describe the work; Forge picks the bots.")
                        .font(.subheadline)
                        .foregroundStyle(.secondary)
                }
                Spacer(minLength: 0)
                Image(systemName: "chevron.right")
                    .font(.footnote.weight(.semibold))
                    .foregroundStyle(.tertiary)
                    .accessibilityHidden(true)
            }
            .padding(.vertical, Space.xs)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .listRowBackground(Color.emberSoft)
        .accessibilityElement(children: .combine)
        .accessibilityAddTraits(.isButton)
        .accessibilityHint("Opens Build")
    }
}

/// No chats at all: a welcome, with Build a team (the one primary) and Pick bots yourself.
private struct WelcomeState: View {
    let build: () -> Void
    let pick: () -> Void

    var body: some View {
        ContentUnavailableView {
            VStack(spacing: Space.l) {
                BrandMark(size: 64)
                Text("Let's build your first team")
                    .font(.title3.weight(.semibold))
            }
        } description: {
            Text("Describe the work and Forge lines up the bots for it. Or pick them yourself.")
        } actions: {
            VStack(spacing: Space.s) {
                Button("Build a team", action: build).buttonStyle(.forgePrimary)
                Button("Pick bots yourself", action: pick)
                    .buttonStyle(.borderless)
                    .tint(Color.emberText)
                    .hitTarget()
            }
        }
    }
}

// MARK: - A chat row

/// One chat: its bots (one avatar, or two overlapping for a team) in a fixed column, the title and when, the last
/// message, and a dot for new (or a pulsing one while it works). Read rows are regular weight, unread semibold.
struct ChatRow: View {
    let chat: Chat
    let members: [Bot]
    let unread: Bool
    let snippetBot: Bot?
    @Environment(\.dynamicTypeSize) private var typeSize
    @Environment(\.accessibilityReduceMotion) private var reduce

    private var snippet: String {
        if let last = chat.last {
            let who = last.botId != nil ? "\(snippetBot?.name ?? "Bot"): " : "You: "
            return who + last.text
        }
        return members.isEmpty ? "No messages yet" : members.map(\.name).joined(separator: ", ")
    }

    private var when: String { Format.ago(chat.last?.at ?? chat.updatedAt) }

    var body: some View {
        let ax = typeSize.isAccessibilitySize
        HStack(spacing: Space.m) {
            ChatAvatar(members: members)
            VStack(alignment: .leading, spacing: 3) {
                let head = ax ? AnyLayout(VStackLayout(alignment: .leading, spacing: 2)) : AnyLayout(HStackLayout(spacing: 6))
                head {
                    HStack(spacing: 6) {
                        Text(chat.title)
                            .font(.body.weight(unread ? .semibold : .regular))
                            .lineLimit(ax ? 3 : 1)
                        if chat.telegram == true {
                            Image(systemName: "paperplane").font(.caption).foregroundStyle(.secondary)
                                .accessibilityLabel("Linked to Telegram")
                        }
                    }
                    if !ax { Spacer(minLength: Space.xs) }
                    Text(when)
                        .font(.caption)
                        .monospacedDigit()
                        .foregroundStyle(.secondary)
                }
                HStack(alignment: .firstTextBaseline, spacing: 6) {
                    Text(snippet)
                        .font(.subheadline)
                        .foregroundStyle(unread ? .primary : .secondary)
                        .lineLimit(2)
                    Spacer(minLength: Space.xs)
                    marker
                }
            }
        }
        .padding(.vertical, Space.xxs)
        .accessibilityElement(children: .combine)
        .accessibilityLabel(accessibilityText)
    }

    @ViewBuilder private var marker: some View {
        if chat.busy == true {
            Image(systemName: "circle.fill")
                .font(.caption2)
                .imageScale(.small)
                .foregroundStyle(Color.ember)
                .symbolEffect(.pulse, options: .repeating, isActive: !reduce)
                .transition(.opacity)
        } else if unread {
            Image(systemName: "circle.fill")
                .font(.caption2)
                .imageScale(.small)
                .foregroundStyle(Color.ember)
                .transition(.pop(reduce: reduce))
        }
    }

    private var accessibilityText: String {
        var parts = [chat.title]
        if unread { parts.append("unread") }
        if chat.busy == true { parts.append("working") }
        parts.append(snippet)
        if !when.isEmpty { parts.append(when) }
        return parts.joined(separator: ", ")
    }

    /// A row of the first-load skeleton.
    static func placeholder(_ i: Int) -> ChatRow {
        var c = Chat(id: "placeholder-\(i)", title: i.isMultiple(of: 2) ? "A team chat" : "A chat with one bot", botIds: [])
        c.updatedAt = nil
        return ChatRow(chat: c, members: [], unread: false, snippetBot: nil)
    }
}

/// The fixed leading column of a chat row (46 pt, scaling with text): a solo bot's large avatar, or a team's first
/// two overlapping diagonally, so solo and team rows line up.
private struct ChatAvatar: View {
    let members: [Bot]
    @ScaledMetric(relativeTo: .body) private var scale: CGFloat = 1

    var body: some View {
        let side = Avatar.Size.lg.side * min(scale, 1.35)
        Group {
            if members.count > 1 {
                ZStack {
                    Avatar(bot: members[0], size: .sm)
                        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
                    Avatar(bot: members[1], size: .sm)
                        .padding(1.5)
                        .background(.background, in: RoundedRectangle.forge(Avatar.Size.sm.side * min(scale, 1.35) * 0.3 + 1.5))
                        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .bottomTrailing)
                }
            } else if let b = members.first {
                Avatar(bot: b, size: .lg)
            } else {
                Image(systemName: "bubble.left.fill")
                    .symbolRenderingMode(.hierarchical)
                    .font(.title3)
                    .foregroundStyle(.secondary)
                    .frame(width: side, height: side)
                    .background(Color(.tertiarySystemFill), in: .forge(side * 0.3))
            }
        }
        .frame(width: side, height: side)
        .accessibilityHidden(true)
    }
}

/// A long-press preview: the chat's bots, title and its last message in full.
private struct ChatPreview: View {
    let chat: Chat
    let members: [Bot]
    let snippetBot: Bot?

    var body: some View {
        VStack(alignment: .leading, spacing: Space.m) {
            HStack(spacing: Space.m) {
                ChatAvatar(members: members)
                VStack(alignment: .leading, spacing: Space.xxs) {
                    Text(chat.title).font(.headline).lineLimit(2)
                    Text(members.map(\.name).joined(separator: ", "))
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                        .lineLimit(1)
                }
            }
            if let last = chat.last {
                VStack(alignment: .leading, spacing: Space.xs) {
                    Text(last.botId != nil ? (snippetBot?.name ?? "Bot") : "You")
                        .font(.subheadline.weight(.semibold))
                    Text(last.text)
                        .font(.body)
                        .lineLimit(10)
                    Text(Format.ago(last.at))
                        .font(.caption)
                        .monospacedDigit()
                        .foregroundStyle(.secondary)
                }
                .card()
            } else {
                Text("No messages yet").font(.subheadline).foregroundStyle(.secondary)
            }
        }
        .padding(Space.l)
        .frame(width: 340, alignment: .leading)
    }
}
