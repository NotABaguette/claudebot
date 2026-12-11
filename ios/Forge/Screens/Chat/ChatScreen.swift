import SwiftUI

import ForgeCore

/// A chat with one bot or a team: the live thread, open work, the composer, and the chat's menu.
///
/// Scrolling rules (the thread must never fight your finger):
/// - It opens at the bottom and stays pinned there while replies stream, but only while you are at the bottom.
///   Pinning is done by the scroll view's own size-change anchor, so streamed text never scrolls programmatically.
/// - Scroll up and it stays exactly where you are; new arrivals count on the "new messages" button instead.
/// - Nothing scrolls by code while your finger is down or the list is still decelerating.
/// - Older messages load by themselves near the top, and what you are reading stays put while they do.
/// - The one animated scroll is after you send (and the jump button).
struct ChatScreen: View {
    let chatId: String
    @Environment(AppModel.self) private var app
    @Environment(\.scenePhase) private var scenePhase
    @Environment(\.accessibilityReduceMotion) private var reduce
    @Environment(\.dynamicTypeSize) private var typeSize
    @Environment(\.zoomNS) private var zoomNS
    @Namespace private var rotor
    @State private var lane: ChatController
    @State private var todos = Remote<[Todo]>()
    @State private var openWork = false
    @State private var editing: EditTarget?
    @State private var teaching: LaneItem?
    @State private var viewing: AttachmentRef?
    @State private var selecting: SelectableText?
    @State private var askingYolo = false
    @State private var askingClear = false
    @State private var askingDelete = false
    @State private var deleted = 0
    @State private var starterTaps = 0
    @State private var voiceMode = false
    @State private var reconnecting = false

    // scrolling
    @State private var position = ScrollPosition(edge: .bottom)
    /// You are at the bottom (within 60 pt): the thread follows new content.
    @State private var stick = true
    @State private var phase: ScrollPhase = .idle
    /// Items that arrived while you were scrolled up.
    @State private var unseen = 0
    /// The first load is on screen; from here on, arrivals animate and older messages may load.
    @State private var settled = false
    /// Older messages are being put in above: the scroll view keeps its bottom edge still meanwhile.
    @State private var prepending = false
    @State private var nearTop = false
    /// The distance from the bottom, updated every frame without re-rendering.
    @State private var geo = ScrollGeometryBox()

    struct EditTarget: Identifiable {
        let item: LaneItem
        let after: Int
        var id: String { item.key }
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
            .overlay(alignment: .bottomTrailing) { jumpButton.motion(Motion.lively, value: !stick && settled) }
            .forgeBar(.top) { topBar }
            .forgeBar(.bottom) { bottomBar }
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { toolbar }
            .toolbar(.hidden, for: .tabBar)
            .sheet(item: $editing) { t in EditMessageSheet(entry: t.item.entry, after: t.after, lane: lane) }
            .sheet(item: $teaching) { item in TeachSheet(entry: item.entry, chatId: chatId) }
            .sheet(item: $selecting) { s in SelectTextSheet(text: s.text) }
            .sheet(item: $viewing) { ref in
                AttachmentViewer(chatId: chatId, ref: ref)
                    .zoomIn(id: ref.zoomID)
                    .environment(\.zoomNS, zoomNS)
            }
            .sheet(isPresented: $openWork) { OpenWorkSheet(chatId: chatId, todos: todos) }
            .fullScreenCover(isPresented: $voiceMode) {
                VoiceModeView(lane: lane)
                    .zoomIn(id: "voice")
                    .environment(\.zoomNS, zoomNS)
            }
            .alert("Turn on YOLO mode for this chat?", isPresented: $askingYolo) {
                Button("Turn on", role: .destructive) { Task { await app.perform { try await setYolo(true) } } }
                Button("Cancel", role: .cancel) {}
            } message: {
                Text("The bots will run commands, change files and use connected services without asking you first, and won't stop to ask questions. Your rules, tools you turned off, the spend caps and Stop everything still apply.")
            }
            .confirmDestructive("Clear this conversation?", isPresented: $askingClear, actionLabel: "Clear conversation",
                                message: "The bots forget it; their memory and skills stay.") {
                Task { await app.perform { try await app.api.clearChat(chatId: chatId) } }
            }
            .confirmDestructive("Delete \u{201C}\(chat?.title ?? "this chat")\u{201D}?", isPresented: $askingDelete,
                                actionLabel: "Delete chat", message: "Its conversation, pages, schedules and triggers are removed.") {
                delete()
            }
            .sensoryFeedback(.destructive, trigger: deleted)
            .task(id: app.stamp(.todos)) { await todos.load(app) { try await app.api.todos(chatId: chatId) } }
            .task(id: lane.state.connection != .live && lane.state.loaded) {
                // A quick blip of the stream never shows; only one that lasts 1.5 s.
                guard lane.state.connection != .live, lane.state.loaded else {
                    withMotion(Motion.fade) { reconnecting = false }
                    return
                }
                try? await Task.sleep(for: .seconds(1.5))
                guard !Task.isCancelled else { return }
                withMotion(Motion.fade) { reconnecting = true }
            }
            .onAppear {
                app.openChatId = chatId
                lane.start(app)
            }
            .onDisappear {
                if app.openChatId == chatId { app.openChatId = nil }
                lane.stop()
            }
            .onChange(of: scenePhase) { _, phase in if phase == .active { lane.resume() } }
    }

    // MARK: thread

    private var thread: some View {
        let shown = lane.state.visibleItems
        let ctls = lane.state.controls(shown)
        let places = Self.places(shown)
        let lastKey = shown.last?.key
        let lastIsYours = shown.last.map { $0.system == nil && $0.entry.kind == "user" } ?? false
        return ScrollView {
            LazyVStack(alignment: .leading, spacing: 0) {
                if lane.loadingOlder {
                    ProgressView()
                        .frame(maxWidth: .infinity, minHeight: 44)
                        .accessibilityLabel("Loading earlier messages")
                }
                if !lane.state.loaded {
                    ThreadSkeleton()
                }
                if let error = lane.state.error {
                    Notice(icon: "exclamationmark.triangle.fill", text: error, tint: .bad).card(tone: .bad)
                }
                if lane.state.loaded && shown.isEmpty && lane.state.error == nil && chat != nil {
                    emptyState
                }
                ForEach(Array(shown.enumerated()), id: \.element.key) { i, item in
                    ItemView(item: item, ctl: ctls[i], place: places[i], lane: lane, actions: actions)
                        .equatable()
                        .padding(.top, i == 0 ? 0 : places[i].grouped ? Space.s : Space.l)
                        .accessibilityRotorEntry(id: item.key, in: rotor)
                        // Only a row that arrived a moment ago fades in; see `Arrival`.
                        .arrival(fresh: settled && lane.isFresh(item.key),
                                 yours: item.system == nil && item.entry.kind == "user", reduce: reduce)
                }
            }
            .scrollTargetLayout()
            .padding(.horizontal, Space.l)
            .padding(.vertical, Space.m)
        }
        .accessibilityIdentifier("thread")
        .scrollPosition($position)
        .defaultScrollAnchor(.bottom, for: .initialOffset)
        .defaultScrollAnchor((stick && phase == .idle) || prepending ? .bottom : .top, for: .sizeChanges)
        .scrollDismissesKeyboard(.interactively)
        .modifier(SoftScrollEdges())
        .onScrollPhaseChange { old, new in
            phase = new
            // Let go near the bottom while it grew under your finger: settle back onto it.
            if new == .idle, stick, abs(geo.distance) > 1 { withMotion(Motion.smooth) { position.scrollTo(edge: .bottom) } }
        }
        .onScrollGeometryChange(for: CGFloat.self) { g in
            g.distanceFromBottom
        } action: { _, distance in
            geo.distance = distance
            // Rows above finished laying out shorter than estimated: the view is past the end, a blank strip under
            // the last message. Pinned and untouched, step back onto the bottom.
            if distance < -1, stick, phase == .idle { scrollToBottom() }
        }
        .onScrollGeometryChange(for: ThreadEdges.self) { g in
            ThreadEdges(
                nearBottom: g.distanceFromBottom < 60,
                nearTop: g.contentOffset.y + g.contentInsets.top < 400)
        } action: { _, edges in
            if edges.nearBottom {
                if !stick { stick = true }
                if unseen != 0 { unseen = 0 }
            } else if phase == .interacting || phase == .decelerating || phase == .tracking {
                // only your scrolling unpins the thread, never content growing
                if stick { stick = false }
            }
            if nearTop != edges.nearTop { nearTop = edges.nearTop }
            if edges.nearTop { loadOlder() }
        }
        .onScrollGeometryChange(for: CGFloat.self) { $0.containerSize.height } action: { _, _ in
            // The keyboard or a taller composer: stay on the last line. Never while a finger is on the thread: an
            // interactive keyboard dismissal resizes the view on every frame of your drag, and pinning then would
            // undo the drag, so the thread could not be scrolled at all while the keyboard was up.
            if stick, phase == .idle { scrollToBottom() }
        }
        .onChange(of: lastKey) { old, new in
            if !stick, settled, new != nil, old != new, !lastIsYours { unseen += 1 }
        }
        .onChange(of: lane.revision) {
            // Safety net for the size-change anchor: pinned, untouched and a little off the bottom.
            if stick, phase == .idle, abs(geo.distance) > 1 { scrollToBottom() }
        }
        .onChange(of: lane.state.loaded) { _, loaded in
            guard loaded, !settled else { return }
            scrollToBottom()
            Task {
                try? await Task.sleep(for: .milliseconds(350))
                settled = true
            }
        }
        .accessibilityRotor("Messages") {
            ForEach(shown.filter { $0.system == nil && ($0.entry.kind == "user" || $0.entry.kind == "bot") }, id: \.key) { item in
                AccessibilityRotorEntry(rotorLabel(item), id: item.key, in: rotor)
            }
        }
        .accessibilityRotor("Approvals") {
            ForEach(shown.filter { $0.approvals.contains { $0.state == .pending } || $0.system?.approval?.state == .pending }, id: \.key) { item in
                AccessibilityRotorEntry(Text("Approval: \(item.approvals.first?.command ?? item.system?.approval?.command ?? item.entry.text)"), id: item.key, in: rotor)
            }
        }
    }

    private func rotorLabel(_ item: LaneItem) -> Text {
        let who = item.entry.kind == "user" ? "You" : (app.bot(item.entry.botId)?.name ?? item.bot?.name ?? "Bot")
        return Text("\(who): \(item.entry.text.prefix(80))")
    }

    private func scrollToBottom() {
        var t = Transaction()
        t.disablesAnimations = true
        withTransaction(t) { position.scrollTo(edge: .bottom) }
    }

    private func loadOlder() {
        guard settled, lane.state.hasMore, !lane.loadingOlder, !prepending else { return }
        prepending = true
        Task {
            await lane.loadOlder()
            // keep the bottom edge still until the new rows have laid out
            try? await Task.sleep(for: .milliseconds(400))
            prepending = false
            if nearTop { loadOlder() }
        }
    }

    /// Speaker groups: a bot's reply right after its own reply (within 5 minutes) drops its avatar and name. The
    /// newest group of each bot carries the avatar the bot's settings zoom out of.
    static func places(_ shown: [LaneItem]) -> [ItemPlace] {
        func botId(_ it: LaneItem) -> String? {
            guard it.system == nil, !["user", "handoff", "note", "goal"].contains(it.entry.kind) else { return nil }
            return it.entry.botId ?? it.bot?.id
        }
        var out = Array(repeating: ItemPlace(), count: shown.count)
        for i in shown.indices.dropFirst() {
            guard let id = botId(shown[i]), botId(shown[i - 1]) == id else { continue }
            if let a = Format.date(shown[i - 1].entry.at), let b = Format.date(shown[i].entry.at), b.timeIntervalSince(a) > 300 { continue }
            out[i].grouped = true
        }
        var seen = Set<String>()
        for i in shown.indices.reversed() where !out[i].grouped {
            if let id = botId(shown[i]), seen.insert(id).inserted { out[i].zoomAvatar = true }
        }
        return out
    }

    private var actions: ItemActions {
        ItemActions(
            edit: { item, after in editing = EditTarget(item: item, after: after) },
            teach: { item in teaching = item },
            openAttachment: { entry, i in viewing = AttachmentRef(entry: entry, index: i) },
            selectText: { text in selecting = SelectableText(text: text) }
        )
    }

    private func send(_ text: String, _ files: [OutgoingAttachment] = []) {
        lane.send(text, files)
        stick = true
        unseen = 0
        withMotion(Motion.smooth) { position.scrollTo(edge: .bottom) }
    }

    // MARK: floating and edge chrome

    /// "New messages": shown while you are scrolled up, with a count of what arrived since.
    @ViewBuilder private var jumpButton: some View {
        if !stick && settled {
            Button {
                stick = true
                unseen = 0
                withMotion(Motion.smooth) { position.scrollTo(edge: .bottom) }
            } label: {
                Image(systemName: "arrow.down")
                    .font(.body.weight(.semibold))
                    .frame(width: 44, height: 44)
                    .contentShape(Circle())
                    .overlay(alignment: .topTrailing) {
                        if unseen > 0 {
                            Text("\(unseen)")
                                .font(.caption2.bold()).monospacedDigit()
                                .contentTransition(.numericText(value: Double(unseen)))
                                .padding(.horizontal, 5)
                                .frame(minWidth: 18, minHeight: 18)
                                .background(Color.emberFill, in: Capsule())
                                .foregroundStyle(Color.onEmber)
                                .offset(x: 4, y: -4)
                                .transition(.pop(reduce: reduce))
                        }
                    }
            }
            .buttonStyle(.plain)
            .foregroundStyle(.primary)
            .floatingGlass(in: Circle(), interactive: true)
            .padding(.trailing, Space.l)
            .padding(.bottom, Space.s)
            .transition(.pop(reduce: reduce))
            .motion(Motion.lively, value: unseen)
            .accessibilityLabel(unseen > 0 ? "\(unseen) new message\(unseen == 1 ? "" : "s"), scroll to bottom" : "Scroll to bottom")
        }
    }

    /// Under the nav bar: what's open (hidden when nothing is) and, after 1.5 s without the stream, "Reconnecting".
    @ViewBuilder private var topBar: some View {
        let open = todos.value ?? []
        if !open.isEmpty || reconnecting {
            HStack(spacing: Space.s) {
                if !open.isEmpty {
                    OpenWorkCapsule(todos: open) { openWork = true }
                        .transition(.opacity)
                }
                if reconnecting {
                    HStack(spacing: 6) {
                        ProgressView().controlSize(.mini)
                        Text("Reconnecting").font(.footnote.weight(.medium)).foregroundStyle(.secondary)
                    }
                    .padding(.horizontal, 12)
                    .frame(minHeight: 36)
                    .floatingGlass(in: Capsule())
                    .padding(.vertical, 4)
                    .transition(.opacity)
                    .accessibilityElement(children: .combine)
                }
            }
            .frame(maxWidth: .infinity)
            .padding(.horizontal, Space.l)
            .padding(.bottom, Space.xs)
            .motion(Motion.fade, value: reconnecting)
        }
    }

    @ViewBuilder private var bottomBar: some View {
        if chat != nil && members.isEmpty {
            HStack(spacing: Space.m) {
                Text("Add a bot to start").font(.subheadline).foregroundStyle(.secondary)
                Spacer(minLength: 0)
                NavigationLink(value: Route.teamSettings(chatId)) { Text("Add bots") }
                    .emberProminent()
            }
            .barPadding()
        } else {
            Composer(chatId: chatId,
                     placeholder: team ? "Message the team" : "Message \(members.first?.name ?? "the bot")",
                     running: running,
                     queued: lane.state.queued,
                     onSend: { text, files in send(text, files) },
                     onStop: { try await lane.stopReply() },
                     onVoice: { if !members.isEmpty { voiceMode = true } })
        }
    }

    // MARK: empty state

    @ViewBuilder private var emptyState: some View {
        if members.isEmpty {
            EmptyState(icon: "person.2", title: "No bots in this chat", text: "Add at least one bot to start talking.") {
                NavigationLink(value: Route.teamSettings(chatId)) { Text("Add bots") }
                    .emberProminent()
            }
        } else {
            VStack(spacing: Space.m) {
                AvatarStack(bots: members, max: 4, size: .xl)
                Text(chat?.title ?? "").font(.title2.bold()).multilineTextAlignment(.center)
                Text(subtitle)
                    .font(.subheadline).foregroundStyle(.secondary).multilineTextAlignment(.center)
                if let goal = chat?.goal, !goal.isEmpty {
                    Pill(goal, icon: "target", tone: .ember)
                }
                VStack(spacing: Space.s) {
                    ForEach(starters, id: \.self) { s in
                        Button { starterTaps += 1; send(s) } label: {
                            Label(s, systemImage: "text.bubble")
                                .font(.subheadline)
                                .multilineTextAlignment(.leading)
                                .frame(maxWidth: .infinity, minHeight: 32, alignment: .leading)
                        }
                        .buttonStyle(.bordered)
                        .buttonBorderShape(.roundedRectangle(radius: 14))
                        .tint(Color.emberText)
                    }
                }
                .padding(.top, Space.s)
                .sensoryFeedback(.selection, trigger: starterTaps)
            }
            .frame(maxWidth: .infinity)
            .padding(.top, Space.xxxl)
            .transition(.opacity)
        }
    }

    private var subtitle: String {
        if team {
            return "\(lead?.name ?? "The Lead") leads and answers first. Mention @Name to ask someone directly, or @everyone."
        }
        let role = members.first?.role ?? ""
        return role.isEmpty ? "Ask \(members.first?.name ?? "the bot") anything." : role
    }

    private var starters: [String] {
        team
            ? ["What's the plan? Break it into steps and assign them.", "Introduce yourselves and tell me what you need from me.", "What should we do first today?"]
            : ["What can you help me with?", "Here's what I'm working on:", "Ask me three questions to get started."]
    }

    // MARK: header and menu

    @ToolbarContentBuilder private var toolbar: some ToolbarContent {
        ToolbarItem(placement: .principal) { header }
        if chat?.yoloOn == true {
            ToolbarItem(placement: .topBarTrailing) { yoloBadge }
        }
        if #available(iOS 26, *) {
            ToolbarSpacer(.fixed, placement: .topBarTrailing)
        }
        ToolbarItem(placement: .topBarTrailing) { menu }
    }

    /// Who's here; tap for the team's settings (the Messages contact-header idiom).
    private var header: some View {
        let names = team ? members.map(\.name).joined(separator: ", ") : (members.first?.role ?? "")
        return Button { app.go(.teamSettings(chatId)) } label: {
            HStack(spacing: Space.s) {
                if team { AvatarStack(bots: members, max: 3, size: .sm) } else if let b = members.first { Avatar(bot: b, size: .sm) }
                VStack(alignment: .leading, spacing: 0) {
                    Text(chat?.title ?? "Chat").font(.headline).lineLimit(1)
                    if !typeSize.isAccessibilitySize && !names.isEmpty {
                        Text(names).font(.caption2).foregroundStyle(.secondary).lineLimit(1)
                    }
                }
            }
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityLabel("\(chat?.title ?? "Chat"), \(team ? members.map(\.name).joined(separator: ", ") : members.first?.name ?? ""). Team settings")
    }

    @ViewBuilder private var yoloBadge: some View {
        let label = Button { app.go(.teamSettings(chatId)) } label: {
            Label("YOLO", systemImage: "flame.fill")
                .labelStyle(.titleAndIcon)
                .font(.caption.weight(.bold))
                .foregroundStyle(Color.emberText)
        }
        .accessibilityLabel("YOLO mode on")
        .accessibilityHint("The bots here act without asking you first. Opens team settings to change it.")
        if #available(iOS 26, *) {
            label
        } else {
            label
                .padding(.horizontal, Space.s).padding(.vertical, 4)
                .background(Color.emberSoft, in: Capsule())
        }
    }

    private static var menuGlyph: String {
        if #available(iOS 26, *) { "ellipsis" } else { "ellipsis.circle" }
    }

    private var menu: some View {
        Menu {
            Button { app.go(Route.teamSettings(chatId)) } label: { Label("Team settings", systemImage: "gearshape") }
            Button { openWork = true } label: { Label("What's open", systemImage: "checklist") }
            if team {
                if chat?.yoloOn == true {
                    Button { Task { await app.perform { try await setYolo(false) } } } label: {
                        Label("Turn YOLO mode off", systemImage: "hand.raised")
                    }
                } else {
                    Button { askingYolo = true } label: { Label("Turn YOLO mode on", systemImage: "flame") }
                }
            }
            Menu {
                Button { app.go(Route.chatRuns(chatId)) } label: { Label("Background work", systemImage: "cloud") }
                Button { app.go(Route.goals(chatId)) } label: { Label("Goals", systemImage: "target") }
                Button { app.go(Route.automations(chatId)) } label: { Label("Automations", systemImage: "clock.arrow.circlepath") }
                Button { app.go(Route.memory(chatId)) } label: { Label("Memory", systemImage: "brain") }
                Button { app.go(Route.library(chatId)) } label: { Label("Library", systemImage: "books.vertical") }
                Button { app.go(Route.machine(chatId)) } label: { Label("Machine", systemImage: "terminal") }
            } label: {
                Label("Workspace", systemImage: "square.stack")
            }
            Section {
                Button { askingClear = true } label: { Label("Clear conversation", systemImage: "eraser") }
                Button(role: .destructive) { askingDelete = true } label: { Label("Delete chat", systemImage: "trash") }
            }
        } label: {
            Image(systemName: Self.menuGlyph)
        }
        .accessibilityLabel("Chat menu")
    }

    private func setYolo(_ on: Bool) async throws {
        try await app.api.setYolo(chatId: chatId, on: on)
        app.touch(.chats)
    }

    private func delete() {
        Task {
            let ok = await app.perform { try await app.api.deleteChat(id: chatId) }
            guard ok else { return }
            deleted += 1
            app.show("Chat deleted")
            app.touch(.chats)
            try? await Task.sleep(for: .milliseconds(120))
            app.chatsPath = []
        }
    }
}

/// Where the thread's scroll view stands, for pinning and loading older messages.
private struct ThreadEdges: Equatable {
    var nearBottom: Bool
    var nearTop: Bool
}

extension ScrollGeometry {
    /// How far the end of the content is below the last line you can read (0 at the bottom). `visibleRect` is the
    /// whole scroll view, bars included, and the content ends `contentInsets.bottom` above its bottom edge.
    /// (`containerSize` already leaves the insets out, so adding them to it counted the bars twice: 302 pt on an
    /// iPhone, and the thread never knew it was at the bottom.)
    var distanceFromBottom: CGFloat { contentSize.height - (visibleRect.maxY - contentInsets.bottom) }
}

/// The distance from the bottom, written every frame. Not observed, so scrolling never re-renders the thread.
private final class ScrollGeometryBox {
    var distance: CGFloat = 0
}

/// iOS 26: the soft scroll-edge effect under the bars. iOS 18: nothing.
private struct SoftScrollEdges: ViewModifier {
    func body(content: Content) -> some View {
        if #available(iOS 26, *) {
            content.scrollEdgeEffectStyle(.soft, for: .all)
        } else {
            content
        }
    }
}

/// The first load: a bot reply, your message and a bot reply, redacted and shimmering.
private struct ThreadSkeleton: View {
    var body: some View {
        VStack(alignment: .leading, spacing: Space.l) {
            reply(lines: "Here is what I found so far, and what I would do next with it.")
            HStack {
                Spacer(minLength: 60)
                Text("Can you look into this for me today?")
                    .padding(.horizontal, 14).padding(.vertical, 10)
                    .background(Color.surface, in: .forge(Radius.bubble))
            }
            reply(lines: "Sure. I will start with the files you shared and report back with a short plan and the open questions.")
        }
        .skeleton()
    }

    private func reply(lines: String) -> some View {
        HStack(alignment: .top, spacing: 10) {
            RoundedRectangle.forge(10).fill(Color.surface).frame(width: 34, height: 34)
            VStack(alignment: .leading, spacing: 8) {
                Text("Bot name").font(.subheadline.weight(.semibold))
                Text(lines)
            }
        }
    }
}
