import SwiftUI
import UIKit
import ForgeCore

/// A new chat (/new: pick its bots) or a chat's team settings (/chats/:id/settings): the web app's TeamEditor.
struct TeamEditorScreen: View {
    @Environment(AppModel.self) private var app
    /// nil: a new chat.
    let chatId: String?

    @State private var chat = Remote<Chat>()
    @State private var botsReady = false

    var body: some View {
        content
            .navigationTitle(chatId == nil ? "New chat" : "Team settings")
            .navigationBarTitleDisplayMode(.inline)
            .task {
                await app.refreshBots()
                botsReady = true
            }
            .task(id: app.stamp(.chats)) {
                guard let chatId else { return }
                await chat.load(app) { try await app.api.chat(id: chatId) }
            }
    }

    @ViewBuilder private var content: some View {
        if !botsReady && app.bots.isEmpty {
            TeamEditorSkeleton().skeleton()
        } else if let chatId {
            RemoteContent(chat, placeholder: { TeamEditorSkeleton() }) { c in
                TeamEditorForm(chat: c, draft: TeamDraft(chat: c)).id(chatId)
            }
        } else {
            TeamEditorForm(chat: nil, draft: TeamDraft())
        }
    }
}

/// The form's shape while the bots and the chat load: a name and a few bot rows, redacted.
private struct TeamEditorSkeleton: View {
    var body: some View {
        Form {
            Section("Name") { Text("Launch team") }
            Section("Bots") {
                ForEach(0..<3, id: \.self) { i in
                    HStack(spacing: Space.m) {
                        Image(systemName: "circle").font(.title2)
                        RoundedRectangle.forge(8).frame(width: 26, height: 26)
                        VStack(alignment: .leading, spacing: 2) {
                            Text(["Researcher", "Writer", "Engineer"][i]).font(.body.weight(.medium))
                            Text("Finds and checks facts with sources").font(.footnote)
                        }
                    }
                    .padding(.vertical, Space.xxs)
                }
            }
            Section { Text("Wake the bot when its background work ends") }
        }
    }
}

/// The form itself: what you pick is kept while the chat reloads underneath (its layout card follows the server).
private struct TeamEditorForm: View {
    @Environment(AppModel.self) private var app
    let chat: Chat?
    /// What the form started from, so Save stays off until something changed.
    private let initial: TeamDraft
    @State private var draft: TeamDraft
    @State private var saving = false
    @State private var askingYolo = false
    @FocusState private var focus: Field?

    private enum Field: Hashable { case name, goal, repo, branch }

    init(chat: Chat?, draft: TeamDraft) {
        self.chat = chat
        self.initial = draft
        _draft = State(initialValue: draft)
    }

    private var dirty: Bool { draft != initial }
    private var canSave: Bool { !saving && !draft.botIds.isEmpty && (draft.isNew || dirty) }

    var body: some View {
        let form = Form {
            if let chat {
                layoutSection(chat)
            } else {
                pickSection
            }
            nameSection
            botsSection
            if draft.isTeam {
                talkSection
                goalSection
            }
            repoSection
            if draft.isTeam {
                yoloSection
            }
            wakeSection
        }
        .scrollDismissesKeyboard(.interactively)
        .motion(Motion.smooth, value: draft.repo.isEmpty)
        .alert("Turn on YOLO mode for this chat?", isPresented: $askingYolo) {
            Button("Turn on", role: .destructive) { withMotion(Motion.snappy) { draft.yolo = true } }
            Button("Cancel", role: .cancel) {}
        } message: {
            Text("The bots will run commands, change files and use connected services without asking you first, and won't stop to ask questions. Your rules, tools you turned off, the spend caps and Stop everything still apply.")
        }

        // The saving rule: a new chat starts from one full-width button at the bottom; settings save from the
        // toolbar, and only once something changed.
        if draft.isNew {
            form.forgeBar(.bottom) { startBar }
        } else {
            form.toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    if saving {
                        ProgressView()
                    } else {
                        Button("Save") { save() }
                            .disabled(!canSave)
                    }
                }
            }
        }
    }

    private var startBar: some View {
        Button {
            save()
        } label: {
            Text(draft.botIds.isEmpty ? "Pick at least one bot" : "Start chat")
                .opacity(saving ? 0 : 1)
                .overlay { if saving { ProgressView().tint(Color.onEmber) } }
                .contentTransition(.opacity)
        }
        .buttonStyle(.forge(.primary, fullWidth: true))
        .disabled(!canSave)
        .motion(Motion.snappy, value: draft.botIds.isEmpty)
        .barPadding()
    }

    // MARK: sections

    private var pickSection: some View {
        Section {
            NavigationLink(value: Route.build(team: nil)) {
                HStack(spacing: Space.m) {
                    Image(systemName: "wand.and.stars")
                        .font(.title3)
                        .foregroundStyle(Color.ember)
                        .frame(width: 40, height: 40)
                        .background(Color.emberSoft, in: .forge(12))
                        .accessibilityHidden(true)
                    VStack(alignment: .leading, spacing: Space.xxs) {
                        Text("Let Forge pick the bots").font(.headline)
                        Text("Describe the work; Forge designs the team.")
                            .font(.subheadline)
                            .foregroundStyle(.secondary)
                    }
                }
                .padding(.vertical, Space.xxs)
            }
        }
    }

    private func layoutSection(_ chat: Chat) -> some View {
        Section {
            HStack(alignment: .top, spacing: Space.m) {
                Image(systemName: "square.grid.2x2")
                    .font(.title3)
                    .foregroundStyle(Color.ember)
                    .accessibilityHidden(true)
                VStack(alignment: .leading, spacing: Space.xs) {
                    Text(chat.layout?.shapeName ?? "This team has no designed layout yet").bold()
                    Text(chat.layout?.why ?? "The architect can design one from how the team has actually been working: how work is split, where it is checked and what gets written down.")
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
            .padding(.vertical, Space.xxs)
            .accessibilityElement(children: .combine)
            NavigationLink(value: Route.memory(chat.id)) {
                Label("Working agreement and memory", systemImage: "book.closed")
            }
            NavigationLink(value: Route.build(team: chat.id)) {
                Label(chat.layout == nil ? "Design its layout" : "Redesign this team", systemImage: "wand.and.stars")
                    .foregroundStyle(Color.emberText)
            }
        }
    }

    private var nameSection: some View {
        Section("Name") {
            TextField(draft.titlePlaceholder, text: $draft.title)
                .textInputAutocapitalization(.words)
                .focused($focus, equals: .name)
                .submitLabel(.done)
        }
    }

    private var botsSection: some View {
        Section {
            if app.bots.isEmpty {
                EmptyState(icon: "person.2", title: "No bots yet", text: "A chat needs at least one bot. Or let the builder design a team for you.") {
                    Button("Create a bot") { app.go(.bot(nil)) }
                        .emberProminent()
                }
            } else {
                ForEach(app.bots) { b in
                    TeamEditorBotRow(bot: b, draft: $draft, onEdit: { app.go(.bot(b.id)) })
                }
                NavigationLink(value: Route.bot(nil)) {
                    Label("New bot", systemImage: "plus")
                }
            }
        } header: {
            HStack {
                Text("Bots")
                Spacer()
                Text(draft.pickedText)
                    .textCase(nil)
                    .monospacedDigit()
                    .contentTransition(.numericText(value: Double(draft.botIds.count)))
                    .motion(Motion.snappy, value: draft.botIds.count)
            }
        } footer: {
            if draft.isTeam {
                Text("Swipe or touch and hold a bot to make it the Lead.")
            }
        }
    }

    private var talkSection: some View {
        Section {
            Picker("Who answers when you write to the team", selection: $draft.talk) {
                ForEach(TeamTalk.allCases) { t in
                    Text(t.label).tag(t)
                }
            }
            .pickerStyle(.inline)
            .labelsHidden()
        } header: {
            Text("Who answers when you write to the team")
        } footer: {
            Text(draft.talk.hint)
                .contentTransition(.opacity)
                .motion(Motion.fade, value: draft.talk)
        }
    }

    private var goalSection: some View {
        Section {
            TextField("Team goal", text: $draft.goal, axis: .vertical)
                .lineLimit(3...10)
                .focused($focus, equals: .goal)
        } header: {
            Text("Team goal")
        } footer: {
            Text("Every bot in this chat sees it.")
        }
    }

    private var repoSection: some View {
        Section {
            TextField("https://github.com/you/project", text: $draft.repo)
                .keyboardType(.URL)
                .textContentType(.URL)
                .textInputAutocapitalization(.never)
                .autocorrectionDisabled()
                .focused($focus, equals: .repo)
                .submitLabel(draft.repo.isEmpty ? .done : .next)
                .onSubmit { if !draft.repo.isEmpty { focus = .branch } }
                .accessibilityLabel("Repository URL")
            if !draft.repo.isEmpty {
                TeamField("Branch") {
                    TextField("main", text: $draft.branch)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .focused($focus, equals: .branch)
                        .submitLabel(.done)
                }
            }
        } header: {
            Text("Repository (optional)")
        } footer: {
            Text("Cloned into the team machine's /workspace.")
        }
    }

    /// Turning YOLO on asks first, as the chat menu does; turning it off doesn't.
    private var yolo: Binding<Bool> {
        Binding(get: { draft.yolo }, set: { on in
            if on { askingYolo = true } else { withMotion(Motion.snappy) { draft.yolo = false } }
        })
    }

    private var yoloSection: some View {
        Section {
            Toggle(isOn: yolo) {
                Label {
                    VStack(alignment: .leading, spacing: Space.xxs) {
                        Text("YOLO mode").bold()
                        Text("Bots act without asking you first.")
                            .font(.footnote)
                            .foregroundStyle(.secondary)
                    }
                } icon: {
                    Image(systemName: draft.yolo ? "flame.fill" : "flame")
                        .foregroundStyle(Color.ember)
                        .contentTransition(.symbolEffect(.replace))
                }
            }
            .tint(Color.ember)
            .listRowBackground(draft.yolo ? Color.emberSoft : nil)
        } footer: {
            Text("They run commands, change files and use connected services with no approval step. Still in force: your block and ask-first rules, tools you turned off, the spend caps and Stop everything.")
        }
    }

    private var wakeSection: some View {
        Section {
            Toggle(isOn: $draft.wake) {
                Label("Wake the bot when its background work ends", systemImage: "bell.badge")
            }
            .tint(Color.ember)
        } footer: {
            Text("It gets a turn to tell you the result and carry on; each wake is one more reply. Off, the result still lands in the chat.")
        }
    }

    // MARK: saving

    /// PUT /chats/:id, then the chat: a new one opens, settings go back to it.
    private func save() {
        guard canSave else { return }
        focus = nil
        saving = true
        Task {
            await app.perform {
                let id = try await app.api.saveTeam(draft, bots: app.bots)
                app.touch(.chats)
                if draft.isNew {
                    app.openChat(id)
                } else {
                    app.show("Saved", kind: .success)
                    app.teamsShow(.chat(id))
                }
            }
            saving = false
        }
    }
}

/// One bot you can put on the team: the whole row picks it (or leaves it out). The Lead shows a pill; making a
/// bot the Lead and editing it are in the swipe actions and the context menu.
private struct TeamEditorBotRow: View {
    @Environment(\.accessibilityReduceMotion) private var reduce
    let bot: Bot
    @Binding var draft: TeamDraft
    let onEdit: () -> Void

    private var included: Bool { draft.includes(bot.id) }
    private var isLead: Bool { draft.isTeam && draft.lead == bot.id }
    private var canLead: Bool { draft.isTeam && included && !isLead }

    var body: some View {
        Button {
            withMotion(Motion.smooth) { draft.toggle(bot.id) }
        } label: {
            HStack(spacing: Space.m) {
                Image(systemName: included ? "checkmark.circle.fill" : "circle")
                    .font(.title2)
                    .foregroundStyle(included ? Color.emberFill : Color(.tertiaryLabel))
                    .contentTransition(.symbolEffect(.replace))
                    .accessibilityHidden(true)
                Avatar(bot: bot, size: .sm)
                VStack(alignment: .leading, spacing: Space.xxs) {
                    Text(bot.name).font(.body.weight(.medium)).foregroundStyle(.primary)
                    if !bot.role.isEmpty {
                        Text(bot.role).font(.footnote).foregroundStyle(.secondary).lineLimit(2)
                    }
                }
                Spacer(minLength: Space.s)
                if isLead {
                    Pill("Lead", icon: "crown.fill", tone: .ember)
                        .transition(.pop(reduce: reduce))
                }
            }
            .padding(.vertical, Space.xxs)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .sensoryFeedback(.selection, trigger: included)
        .sensoryFeedback(.selection, trigger: isLead) { _, now in now }
        .accessibilityElement(children: .combine)
        .accessibilityLabel(isLead ? "\(bot.name), Lead" : bot.name)
        .accessibilityValue(included ? "On the team" : "Not on the team")
        .accessibilityAddTraits(included ? .isSelected : [])
        .accessibilityHint(included ? "Leaves it out" : "Puts it on the team")
        .swipeActions(edge: .leading, allowsFullSwipe: true) {
            if canLead {
                Button { makeLead() } label: { Label("Make lead", systemImage: "crown.fill") }
                    .tint(Color.emberFill)
            }
        }
        .swipeActions(edge: .trailing) {
            Button(action: onEdit) { Label("Edit", systemImage: "pencil") }
        }
        .contextMenu {
            if canLead {
                Button { makeLead() } label: { Label("Make lead", systemImage: "crown") }
            }
            Button(action: onEdit) { Label("Edit bot", systemImage: "pencil") }
        }
        .accessibilityActions {
            if canLead { Button("Make lead") { makeLead() } }
            Button("Edit bot", action: onEdit)
        }
    }

    private func makeLead() {
        withMotion(Motion.snappy) { draft.leadId = bot.id }
    }
}
