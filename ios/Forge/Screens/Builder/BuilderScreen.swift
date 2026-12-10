import SwiftUI
import ForgeCore

/// The team architect (the web app's /build, and /build?team=<id> to redesign a team). You say what you need; it
/// designs the team layout first (how the work is split, where it is checked, what gets written down, what runs
/// without you) and the bots follow from that. It asks only what would change the design, and you can ask for
/// changes in your own words until it fits. `teamId` nil designs a new team; a chat id redesigns that team.
struct BuilderScreen: View {
    let teamId: String?

    @Environment(AppModel.self) private var app
    @State private var team = Remote<Chat>()
    @State private var creating = false
    @State private var createError = ""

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
    }

    // MARK: which step shows

    @ViewBuilder private var stage: some View {
        let s = store.session(key)
        if redesign && team.value == nil {
            RemoteContent(team) { _ in EmptyView() }
        } else if s.stage == .brief || (s.thinking && s.design == nil) {
            brief
        } else if s.stage == .questions && s.step != nil {
            BuilderQuestions(key: key, chatId: teamId)
        } else if let d = s.design {
            BuilderDesignForm(key: key, chatId: teamId, design: d)
                .safeAreaInset(edge: .bottom) { buildBar(d, s) }
        } else {
            brief
        }
    }

    private var brief: some View {
        BuilderBrief(key: key, chatId: teamId, onStart: start)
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

    @ToolbarContentBuilder private var toolbar: some ToolbarContent {
        ToolbarItem(placement: .principal) {
            BuilderTitle(title: title, subtitle: subtitle)
        }
        ToolbarItem(placement: .topBarTrailing) {
            if canStartOver {
                Button("Start over") { store.reset(key, keepBrief: true) }
            }
        }
    }

    // MARK: starting

    private func start() {
        let s = store.session(key)
        if !redesign && s.need.trimmed.utf16.count < 8 { return }
        if redesign && s.need.trimmed.isEmpty { store.patch(key) { $0.need = BuilderCopy.redesignDefault } }
        store.ask(key, app: app, chatId: teamId)
    }

    // MARK: creating the team

    private func buildBar(_ d: ArchitectDesign, _ s: ArchitectSession) -> some View {
        let error = createError.isEmpty ? s.error : createError
        return VStack(alignment: .leading, spacing: 8) {
            if !error.isEmpty {
                Text(error).font(.footnote).foregroundStyle(Color.bad).fixedSize(horizontal: false, vertical: true)
            }
            HStack(spacing: 12) {
                Text(redesign ? "The team keeps its chat, its history and what it has written down." : "Nothing is created until you say so.")
                    .font(.footnote)
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
                Spacer(minLength: 0)
                Button {
                    Task { await create() }
                } label: {
                    if creating {
                        ProgressView()
                    } else {
                        HStack(spacing: 4) {
                            Text(redesign ? "Apply the redesign" : "Create team")
                            Image(systemName: "arrow.right")
                        }
                        .fontWeight(.semibold)
                    }
                }
                .buttonStyle(.borderedProminent)
                .tint(Color.ember)
                .disabled(d.members.isEmpty || creating || s.thinking)
            }
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 10)
        .background(.bar)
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

/// The bar's title, with the design's shape and lineup under it.
private struct BuilderTitle: View {
    let title: String
    let subtitle: String?

    var body: some View {
        VStack(spacing: 1) {
            Text(title).font(.headline).lineLimit(1)
            if let subtitle {
                Text(subtitle).font(.caption).foregroundStyle(.secondary).lineLimit(1)
            }
        }
    }
}
