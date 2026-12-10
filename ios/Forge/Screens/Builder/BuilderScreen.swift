import SwiftUI
import ForgeCore

/// The team architect (the web app's /build, and /build?team=<id> to redesign a team). You say what you need; it
/// designs the team layout first (how the work is split, where it is checked, what gets written down, what runs
/// without you) and the bots follow from that. It asks only what would change the design, and you can ask for
/// changes in your own words until it fits. `teamId` nil designs a new team; a chat id redesigns that team.
struct BuilderScreen: View {
    let teamId: String?

    @Environment(AppModel.self) private var app
    @Environment(\.accessibilityReduceMotion) private var reduce
    @State private var team = Remote<Chat>()
    @State private var creating = false
    @State private var createError = ""
    @State private var created = 0
    @State private var askingStartOver = false

    private var store: ArchitectStore { ArchitectStore.shared }
    private var key: String { teamId ?? "new" }
    private var redesign: Bool { teamId != nil }

    var body: some View {
        stage
            .navigationTitle(title)
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { toolbar }
            .task(id: teamId) {
                guard let teamId else { return }
                await team.load(app) { try await app.api.chat(id: teamId) }
            }
            .onAppear { store.watch(key) }
            .onDisappear { store.unwatch(key) }
            .confirmDestructive("Start over?", isPresented: $askingStartOver, actionLabel: "Start over",
                                message: startOverMessage) {
                withMotion(Motion.smooth) { store.reset(key, keepBrief: true) }
            }
            .sensoryFeedback(.success, trigger: created)
    }

    // MARK: which step shows

    /// The step on screen; a change of step cross-fades and rises into place.
    private enum Step: Hashable { case loading, brief, questions, design }

    private var step: Step {
        let s = store.session(key)
        if redesign && team.value == nil { return .loading }
        if s.stage == .brief || (s.thinking && s.design == nil) { return .brief }
        if s.stage == .questions && s.step != nil { return .questions }
        if s.design != nil { return .design }
        return .brief
    }

    private var stage: some View {
        let s = store.session(key)
        let current = step
        return ZStack {
            Group {
                switch current {
                case .loading:
                    RemoteContent(team, placeholder: { BuilderBriefSkeleton() }) { _ in EmptyView() }
                case .brief:
                    BuilderBrief(key: key, chatId: teamId, onStart: start)
                case .questions:
                    BuilderQuestions(key: key, chatId: teamId)
                case .design:
                    if let d = s.design {
                        BuilderDesignForm(key: key, chatId: teamId, design: d)
                            .forgeBar(.bottom) { buildBar(d, s) }
                    }
                }
            }
            .id(current)
            .transition(reduce ? .opacity : .asymmetric(
                insertion: .opacity.combined(with: .offset(y: 12)),
                removal: .opacity))
        }
        .motion(Motion.smooth, value: current)
    }

    // MARK: the bar

    private var title: String {
        guard redesign else { return "Build a team" }
        return "Redesign \(team.value?.title ?? "team")"
    }

    private var subtitle: String? {
        let s = store.session(key)
        guard s.stage == .design, let d = s.design else { return nil }
        return d.subtitle
    }

    private var canStartOver: Bool {
        let s = store.session(key)
        return s.stage != .brief && !s.thinking
    }

    private var startOverMessage: String {
        store.session(key).stage == .design
            ? "Your edits to this design are lost. What you described is kept."
            : "Your answers are lost. What you described is kept."
    }

    @ToolbarContentBuilder private var toolbar: some ToolbarContent {
        ToolbarItem(placement: .principal) {
            BuilderTitle(title: title, subtitle: subtitle)
        }
        ToolbarItem(placement: .topBarTrailing) {
            if canStartOver {
                Button("Start over") { askingStartOver = true }
            }
        }
    }

    // MARK: starting

    private func start() {
        let s = store.session(key)
        if !redesign && s.need.trimmed.utf16.count < 8 { return }
        if redesign && s.need.trimmed.isEmpty { store.patch(key) { $0.need = BuilderCopy.redesignDefault } }
        withMotion(Motion.smooth) { store.ask(key, app: app, chatId: teamId) }
    }

    // MARK: creating the team

    /// The explanation above one full-width primary button, so the button never wraps beside it at large sizes.
    private func buildBar(_ d: ArchitectDesign, _ s: ArchitectSession) -> some View {
        let error = createError.isEmpty ? s.error : createError
        return VStack(alignment: .leading, spacing: Space.s) {
            if !error.isEmpty {
                Label(error, systemImage: "exclamationmark.triangle.fill")
                    .font(.footnote)
                    .foregroundStyle(Color.bad)
                    .fixedSize(horizontal: false, vertical: true)
                    .transition(.opacity)
            }
            Text(redesign ? "The team keeps its chat, its history and what it has written down." : "Nothing is created until you say so.")
                .font(.footnote)
                .foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)
            Button {
                Task { await create() }
            } label: {
                Label(redesign ? "Apply the redesign" : "Create team", systemImage: "arrow.right")
                    .labelStyle(TrailingIconLabelStyle())
                    .opacity(creating ? 0 : 1)
                    .overlay { if creating { ProgressView().tint(Color.onEmber) } }
            }
            .buttonStyle(.forge(.primary, fullWidth: true))
            .disabled(d.members.isEmpty || creating || s.thinking)
        }
        .motion(Motion.smooth, value: error)
        .barPadding()
    }

    private func create() async {
        let s = store.session(key)
        guard let d = s.design else { return }
        createError = ""
        if d.newMemberIncomplete {
            createError = "Every new bot needs a name and a role."
            return
        }
        creating = true
        do {
            let r = try await app.api.applyArchitect(chatId: teamId, design: d, enable: s.enable, timezone: currentTimeZone())
            app.touch(.chats)
            app.touch(.bots)
            app.touch(.memory)
            let first = d.kickoff.trimmed
            if s.kickoff && !first.isEmpty {
                let clientId = Format.clientId()
                await app.perform {
                    try await app.api.sendMessage(chatId: r.chatId, clientId: clientId, text: first, attachments: [])
                }
            }
            created += 1
            store.reset(key)
            creating = false
            app.openChat(r.chatId)
        } catch {
            createError = app.message(error)
            creating = false
            app.fail(error, quiet: true)
        }
    }
}

/// A label with its icon after the title ("Create team →").
struct TrailingIconLabelStyle: LabelStyle {
    func makeBody(configuration: Configuration) -> some View {
        HStack(spacing: Space.xs) {
            configuration.title
            configuration.icon
        }
    }
}

/// The bar's title, with the design's shape and lineup under it.
private struct BuilderTitle: View {
    let title: String
    let subtitle: String?
    @Environment(\.dynamicTypeSize) private var type

    var body: some View {
        VStack(spacing: 1) {
            Text(title).font(.headline).lineLimit(1)
            if let subtitle, !type.isAccessibilitySize {
                Text(subtitle).font(.caption).foregroundStyle(.secondary).lineLimit(1)
                    .transition(.opacity)
            }
        }
        .motion(Motion.fade, value: subtitle)
        .accessibilityElement(children: .combine)
        .accessibilityAddTraits(.isHeader)
    }
}
