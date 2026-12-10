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
            ProgressView().frame(maxWidth: .infinity, maxHeight: .infinity)
        } else if let chatId {
            RemoteContent(chat) { c in
                TeamEditorForm(chat: c, draft: TeamDraft(chat: c)).id(chatId)
            }
        } else {
            TeamEditorForm(chat: nil, draft: TeamDraft())
        }
    }
}

/// The form itself: what you pick is kept while the chat reloads underneath (its layout card follows the server).
private struct TeamEditorForm: View {
    @Environment(AppModel.self) private var app
    let chat: Chat?
    @State private var draft: TeamDraft
    @State private var saving = false

    init(chat: Chat?, draft: TeamDraft) {
        self.chat = chat
        _draft = State(initialValue: draft)
    }

    var body: some View {
        Form {
            if let chat {
                layoutSection(chat)
            } else {
                pickHeading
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
            saveSection
        }
        .scrollDismissesKeyboard(.interactively)
        .toolbar {
            ToolbarItem(placement: .confirmationAction) {
                Button(saveTitle) { save() }
                    .disabled(saving || draft.botIds.isEmpty)
            }
        }
    }

    private var saveTitle: String { draft.isNew ? "Start chat" : "Save" }

    // MARK: sections

    private var pickHeading: some View {
        Section {
            NavigationLink(value: Route.build(team: nil)) {
                Label("Let Forge pick", systemImage: "hammer")
            }
        } header: {
            Text("Pick the bots")
                .font(.title2.bold())
                .foregroundStyle(.primary)
                .textCase(nil)
        }
    }

    private func layoutSection(_ chat: Chat) -> some View {
        Section {
            HStack(alignment: .top, spacing: 12) {
                Image(systemName: "square.grid.2x2")
                    .font(.title3)
                    .foregroundStyle(Color.ember)
                VStack(alignment: .leading, spacing: 4) {
                    Text(chat.layout?.shapeName ?? "This team has no designed layout yet").bold()
                    Text(chat.layout?.why ?? "The architect can design one from how the team has actually been working: how work is split, where it is checked and what gets written down.")
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
            .padding(.vertical, 2)
            NavigationLink(value: Route.memory(chat.id)) {
                Label("Working agreement and memory", systemImage: "book.closed")
            }
            NavigationLink(value: Route.build(team: chat.id)) {
                Label(chat.layout == nil ? "Design its layout" : "Redesign this team", systemImage: "wand.and.stars")
                    .foregroundStyle(Color.ember)
            }
        }
    }

    private var nameSection: some View {
        Section("Name") {
            TextField(draft.titlePlaceholder, text: $draft.title)
                .textInputAutocapitalization(.words)
        }
    }

    private var botsSection: some View {
        Section {
            if app.bots.isEmpty {
                EmptyState(icon: "person.2", title: "No bots yet", text: "A chat needs at least one bot. Or let the builder design a team for you.") {
                    Button("Create a bot") { app.go(.bot(nil)) }
                        .buttonStyle(.borderedProminent)
                }
            } else {
                ForEach(app.bots) { b in
                    TeamEditorBotRow(bot: b, draft: $draft)
                }
                NavigationLink(value: Route.bot(nil)) {
                    Label("New bot", systemImage: "plus")
                }
            }
        } header: {
            HStack {
                Label("Bots", systemImage: "person.2")
                Spacer()
                Text(draft.pickedText).textCase(nil)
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
            .pickerStyle(.segmented)
            .labelsHidden()
        } header: {
            Text("Who answers when you write to the team")
        } footer: {
            Text(draft.talk.hint)
        }
    }

    private var goalSection: some View {
        Section {
            TextField("Team goal", text: $draft.goal, axis: .vertical)
                .lineLimit(3...10)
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
            if !draft.repo.isEmpty {
                TeamField("Branch") {
                    TextField("main", text: $draft.branch)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                }
            }
        } header: {
            Text("Repository (optional)")
        } footer: {
            Text("Cloned into the team machine's /workspace.")
        }
    }

    private var yoloSection: some View {
        Section {
            Toggle(isOn: $draft.yolo) {
                Label {
                    VStack(alignment: .leading, spacing: 6) {
                        Text("YOLO mode").bold()
                        Text("The bots here act without asking you first: they run commands, change files and use connected services with no approval step, and they don't stop to ask you questions. Use it when you'd rather look at the result than answer prompts.")
                            .font(.footnote)
                            .foregroundStyle(.secondary)
                        Text("Still in force: your block and ask-first rules, tools you turned off, bots with no machine access, the spend caps and Stop everything. You can turn it off at any moment, and it stops applying at the bots' very next step.")
                            .font(.footnote)
                            .foregroundStyle(.secondary)
                    }
                    .fixedSize(horizontal: false, vertical: true)
                } icon: {
                    Image(systemName: "flame")
                        .foregroundStyle(Color.ember)
                }
            }
            .tint(Color.ember)
            .listRowBackground(draft.yolo ? Color.ember.opacity(0.12) : nil)
        }
    }

    private var wakeSection: some View {
        Section {
            Toggle(isOn: $draft.wake) {
                Label {
                    VStack(alignment: .leading, spacing: 6) {
                        Text("Wake the bot when its background work ends").bold()
                        Text("The bot that started a background task gets a turn when it finishes, to tell you the result and carry on. Each wake is one more reply from that bot. With this off, the result still lands in the chat and the bot sees it the next time you write.")
                            .font(.footnote)
                            .foregroundStyle(.secondary)
                    }
                    .fixedSize(horizontal: false, vertical: true)
                } icon: {
                    Image(systemName: "bell.badge")
                }
            }
        }
    }

    private var saveSection: some View {
        Section {
            Button {
                save()
            } label: {
                HStack {
                    Spacer()
                    if saving {
                        ProgressView()
                    } else {
                        Text(saveTitle).bold()
                    }
                    Spacer()
                }
            }
            .disabled(saving || draft.botIds.isEmpty)
        }
    }

    // MARK: saving

    /// PUT /chats/:id, then the chat: a new one opens, settings go back to it.
    private func save() {
        saving = true
        Task {
            await app.perform {
                let id = try await app.api.saveTeam(draft, bots: app.bots)
                app.touch(.chats)
                if draft.isNew {
                    app.openChat(id)
                } else {
                    app.teamsShow(.chat(id))
                }
            }
            saving = false
        }
    }
}

/// One bot you can put on the team: a switch, its avatar, name and role, the Lead pill and a way to edit it.
private struct TeamEditorBotRow: View {
    @Environment(AppModel.self) private var app
    let bot: Bot
    @Binding var draft: TeamDraft

    var body: some View {
        HStack(spacing: 10) {
            Avatar(bot: bot, size: .sm)
            VStack(alignment: .leading, spacing: 2) {
                Text(bot.name).font(.body.weight(.medium))
                if !bot.role.isEmpty {
                    Text(bot.role).font(.caption).foregroundStyle(.secondary).lineLimit(2)
                }
            }
            Spacer(minLength: 6)
            if draft.isTeam && draft.includes(bot.id) {
                leadButton
            }
            Button {
                app.go(.bot(bot.id))
            } label: {
                Image(systemName: "pencil")
            }
            .buttonStyle(.borderless)
            .accessibilityLabel("Edit \(bot.name)")
            Toggle("Include \(bot.name)", isOn: included)
                .labelsHidden()
                .tint(Color.ember)
        }
    }

    private var included: Binding<Bool> {
        Binding(get: { draft.includes(bot.id) }, set: { draft.set(bot.id, included: $0) })
    }

    private var isLead: Bool { draft.lead == bot.id }

    private var leadButton: some View {
        Button {
            draft.leadId = bot.id
        } label: {
            Pill(isLead ? "Lead" : "Make lead", icon: "crown", tint: isLead ? Color.ember : Color.secondary)
        }
        .buttonStyle(.borderless)
        .accessibilityAddTraits(isLead ? .isSelected : [])
    }
}
