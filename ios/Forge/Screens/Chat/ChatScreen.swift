import SwiftUI
import ForgeCore

/// A chat with one bot or a team: the live thread, open work, the composer, and the chat's menu.
struct ChatScreen: View {
    let chatId: String
    @Environment(AppModel.self) private var app
    @Environment(\.scenePhase) private var scenePhase
    @State private var lane: ChatController
    @State private var openWork = false
    @State private var editing: EditTarget?
    @State private var teaching: LaneItem?
    @State private var viewing: AttachmentRef?
    @State private var confirm: Confirm?
    @State private var voiceMode = false
    @State private var stick = true
    @State private var position = ScrollPosition(edge: .bottom)

    struct EditTarget: Identifiable {
        let item: LaneItem
        let after: Int
        var id: String { item.key }
    }

    enum Confirm: String, Identifiable {
        case yoloOn, clear, delete
        var id: String { rawValue }
    }

    init(chatId: String) {
        self.chatId = chatId
        _lane = State(initialValue: ChatController(chatId: chatId))
    }

    private var chat: Chat? { app.chat(chatId) }
    private var members: [Bot] { app.members(of: chat) }
    private var team: Bool { members.count > 1 }
    private var lead: Bot? { members.first { $0.id == chat?.leadId } ?? members.first }
    private var running: Bool { lane.state.running != nil || lane.state.items.contains { $0.live } }

    var body: some View {
        thread
            .safeAreaInset(edge: .top, spacing: 0) {
                OpenWorkPanel(chatId: chatId, open: $openWork)
            }
            .safeAreaInset(edge: .bottom, spacing: 0) {
                Composer(chatId: chatId,
                         placeholder: team ? "Message the team" : "Message \(members.first?.name ?? "the bot")",
                         running: running,
                         disabled: members.isEmpty,
                         onSend: { text, files in
                             stick = true
                             lane.send(text, files)
                         },
                         onStop: { try await lane.stopReply() })
            }
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { toolbar }
            .toolbar(.hidden, for: .tabBar)
            .sheet(item: $editing) { t in EditMessageSheet(entry: t.item.entry, after: t.after, lane: lane) }
            .sheet(item: $teaching) { item in TeachSheet(entry: item.entry, chatId: chatId) }
            .sheet(item: $viewing) { ref in AttachmentViewer(chatId: chatId, ref: ref) }
            .fullScreenCover(isPresented: $voiceMode) { VoiceModeView(lane: lane) }
            .alert(item: $confirm) { c in alert(c) }
            .onAppear {
                app.openChatId = chatId
                lane.start(app)
            }
            .onDisappear {
                if app.openChatId == chatId { app.openChatId = nil }
                lane.stop()
            }
            .onChange(of: scenePhase) { _, phase in if phase == .active { lane.resume() } }
            .onChange(of: lane.revision) { _, _ in
                if stick { position.scrollTo(edge: .bottom) }
            }
    }

    // MARK: thread

    private var thread: some View {
        let shown = lane.state.visibleItems
        let ctls = lane.state.controls(shown)
        return ScrollView {
            LazyVStack(alignment: .leading, spacing: 16) {
                if lane.state.connection != .live && lane.state.loaded {
                    HStack(spacing: 6) {
                        ProgressView().controlSize(.mini)
                        Text("Reconnecting").font(.caption).foregroundStyle(.secondary)
                    }
                    .frame(maxWidth: .infinity)
                }
                if lane.state.hasMore {
                    Button {
                        Task { await lane.loadOlder() }
                    } label: {
                        if lane.loadingOlder { ProgressView() } else { Text("Show earlier messages") }
                    }
                    .font(.footnote)
                    .frame(maxWidth: .infinity)
                }
                if !lane.state.loaded {
                    ProgressView().frame(maxWidth: .infinity, minHeight: 120)
                }
                if let error = lane.state.error {
                    Notice(icon: "exclamationmark.triangle", text: error, tint: .bad)
                }
                if lane.state.loaded && shown.isEmpty && lane.state.error == nil && chat != nil {
                    emptyState
                }
                ForEach(Array(shown.enumerated()), id: \.element.key) { i, item in
                    ItemView(item: item, ctl: ctls[i], lane: lane, actions: actions)
                }
                if lane.state.queued > 0 {
                    Notice(icon: "clock", text: "\(lane.state.queued) message\(lane.state.queued == 1 ? "" : "s") waiting their turn")
                }
            }
            .padding(.horizontal, 14)
            .padding(.vertical, 12)
        }
        .scrollPosition($position)
        .defaultScrollAnchor(.bottom)
        .scrollDismissesKeyboard(.interactively)
        .onScrollGeometryChange(for: Bool.self) { geo in
            geo.contentSize.height - (geo.contentOffset.y + geo.containerSize.height) < 80
        } action: { _, nearBottom in
            stick = nearBottom
        }
    }

    private var actions: ItemActions {
        ItemActions(
            edit: { item, after in editing = EditTarget(item: item, after: after) },
            teach: { item in teaching = item },
            openAttachment: { entry, i in viewing = AttachmentRef(entry: entry, index: i) }
        )
    }

    @ViewBuilder private var emptyState: some View {
        if members.isEmpty {
            EmptyState(icon: "person.2", title: "No bots in this chat", text: "Add at least one bot to start talking.") {
                NavigationLink(value: Route.teamSettings(chatId)) { Text("Add bots") }
                    .buttonStyle(.borderedProminent)
            }
        } else {
            VStack(spacing: 14) {
                HStack(spacing: 8) {
                    ForEach(members) { b in Avatar(bot: b, size: .xl) }
                }
                Text(chat?.title ?? "").font(.title2.bold()).multilineTextAlignment(.center)
                Text(team ? "\(lead?.name ?? "The Lead") leads and answers first. Mention @Name to ask someone directly, or @everyone." : (members.first?.role ?? ""))
                    .font(.subheadline).foregroundStyle(.secondary).multilineTextAlignment(.center)
                if let goal = chat?.goal, !goal.isEmpty {
                    Pill(goal, icon: "target", tint: .ember)
                }
                VStack(spacing: 8) {
                    ForEach(starters, id: \.self) { s in
                        Button(s) { stick = true; lane.send(s) }
                            .buttonStyle(.bordered)
                            .font(.subheadline)
                    }
                }
            }
            .frame(maxWidth: .infinity)
            .padding(.top, 40)
        }
    }

    private var starters: [String] {
        team
            ? ["What's the plan? Break it into steps and assign them.", "Introduce yourselves and tell me what you need from me.", "What should we do first today?"]
            : ["What can you help me with?", "Here's what I'm working on:", "Ask me three questions to get started."]
    }

    // MARK: header and menu

    @ToolbarContentBuilder private var toolbar: some ToolbarContent {
        ToolbarItem(placement: .principal) {
            HStack(spacing: 8) {
                if team { AvatarStack(bots: members, max: 3, size: .sm) } else if let b = members.first { Avatar(bot: b, size: .sm) }
                VStack(alignment: .leading, spacing: 0) {
                    Text(chat?.title ?? "Chat").font(.headline).lineLimit(1)
                    Text(team ? members.map(\.name).joined(separator: ", ") : (members.first?.role ?? ""))
                        .font(.caption2).foregroundStyle(.secondary).lineLimit(1)
                }
            }
        }
        ToolbarItemGroup(placement: .topBarTrailing) {
            if chat?.yoloOn == true {
                Button { app.go(.teamSettings(chatId)) } label: {
                    Text("🚀 YOLO").font(.caption.weight(.bold)).foregroundStyle(Color.ember)
                }
                .accessibilityHint("YOLO mode is on: the bots here act without asking you first. Tap to change it.")
            }
            menu
        }
    }

    private var menu: some View {
        Menu {
            Button { app.go(Route.teamSettings(chatId)) } label: { Label("Team settings", systemImage: "gearshape") }
            Button { withAnimation { openWork = true } } label: { Label("Open work", systemImage: "checklist") }
            if team {
                if chat?.yoloOn == true {
                    ActButton { try await setYolo(false) } label: { Label("Turn YOLO mode off", systemImage: "hand.raised") }
                } else {
                    Button { confirm = .yoloOn } label: { Label("Turn YOLO mode on", systemImage: "bolt") }
                }
            }
            Button { voiceMode = true } label: { Label("Voice mode", systemImage: "waveform") }
                .disabled(members.isEmpty)
            Section {
                Button { app.go(Route.chatRuns(chatId)) } label: { Label("Background runs", systemImage: "cloud") }
                Button { app.go(Route.goals(chatId)) } label: { Label("Goals", systemImage: "target") }
                Button { app.go(Route.automations(chatId)) } label: { Label("Automations", systemImage: "clock.arrow.circlepath") }
                Button { app.go(Route.memory(chatId)) } label: { Label("Memory", systemImage: "brain") }
                Button { app.go(Route.library(chatId)) } label: { Label("Library", systemImage: "books.vertical") }
                Button { app.go(Route.machine(chatId)) } label: { Label("Machine", systemImage: "terminal") }
            }
            Section {
                Button { confirm = .clear } label: { Label("Clear conversation", systemImage: "eraser") }
                Button(role: .destructive) { confirm = .delete } label: { Label("Delete chat", systemImage: "trash") }
            }
        } label: {
            Image(systemName: "ellipsis.circle")
        }
        .accessibilityLabel("Chat menu")
    }

    private func setYolo(_ on: Bool) async throws {
        try await app.api.setYolo(chatId: chatId, on: on)
        app.touch(.chats)
    }

    private func alert(_ c: Confirm) -> Alert {
        switch c {
        case .yoloOn:
            return Alert(
                title: Text("Turn on YOLO mode for this chat?"),
                message: Text("The bots will run commands, change files and use connected services without asking you first, and won't stop to ask questions. Your rules, tools you turned off, the spend caps and Stop everything still apply."),
                primaryButton: .destructive(Text("Turn on")) { Task { await app.perform { try await setYolo(true) } } },
                secondaryButton: .cancel())
        case .clear:
            return Alert(
                title: Text("Clear this conversation?"),
                message: Text("The bots forget it; their memory and skills stay."),
                primaryButton: .destructive(Text("Clear")) { Task { await app.perform { try await app.api.clearChat(chatId: chatId) } } },
                secondaryButton: .cancel())
        case .delete:
            return Alert(
                title: Text("Delete \"\(chat?.title ?? "this chat")\"?"),
                message: Text("Its conversation, pages, schedules and triggers are removed."),
                primaryButton: .destructive(Text("Delete")) {
                    Task {
                        let ok = await app.perform { try await app.api.deleteChat(id: chatId) }
                        if ok {
                            app.touch(.chats)
                            app.chatsPath = []
                        }
                    }
                },
                secondaryButton: .cancel())
        }
    }
}
