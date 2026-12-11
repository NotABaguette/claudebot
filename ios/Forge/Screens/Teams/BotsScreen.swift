import SwiftUI
import AVFoundation
import ForgeCore

/// Every bot (/bots): the web app's BotList.
struct BotsScreen: View {
    @Environment(AppModel.self) private var app
    @State private var loaded = false
    @State private var query = ""
    @State private var deleting: Bot?
    @State private var deleted = 0

    /// Search shows up once there are enough bots to need it.
    private var searchable: Bool { app.bots.count > 8 }

    private var shown: [Bot] {
        let q = query.trimmed.lowercased()
        guard !q.isEmpty else { return app.bots }
        return app.bots.filter { $0.name.lowercased().contains(q) || $0.role.lowercased().contains(q) }
    }

    var body: some View {
        list
            .navigationTitle("Bots")
            .toolbar {
                ToolbarItem(placement: .primaryAction) {
                    NavigationLink(value: Route.bot(nil)) {
                        Label("New bot", systemImage: "plus")
                    }
                }
            }
            .task {
                await app.refreshBots()
                withMotion(Motion.fade) { loaded = true }
            }
            .refreshable { await app.refreshBots() }
            .confirmDestructive(item: $deleting, title: { BotForm.deleteQuestion($0.name) }, actionLabel: "Delete bot") { b in
                delete(b)
            }
            .sensoryFeedback(.destructive, trigger: deleted)
    }

    @ViewBuilder private var list: some View {
        let l = List {
            if !app.bots.isEmpty {
                Section {
                    ForEach(shown) { b in
                        row(b)
                    }
                } footer: {
                    Text("Each bot keeps its own memory and skills, and can be on any number of teams.")
                }
            } else if loaded {
                EmptyState(icon: "person.2", title: "No bots yet", text: "Create one by hand, or describe the work and let Forge draft the team.") {
                    Button {
                        app.go(.build(team: nil))
                    } label: {
                        Label("Build a team", systemImage: "hammer")
                    }
                    .emberProminent()
                }
                .listRowBackground(Color.clear)
            } else {
                Section {
                    ForEach(0..<4, id: \.self) { _ in BotsSkeletonCard() }
                }
                .skeleton()
            }
        }
        .motion(Motion.smooth, value: shown.map(\.id))
        .overlay {
            if searchable && !query.trimmed.isEmpty && shown.isEmpty {
                ContentUnavailableView.search(text: query)
            }
        }
        if searchable {
            l.searchable(text: $query, prompt: "Find a bot")
        } else {
            l
        }
    }

    private func row(_ b: Bot) -> some View {
        NavigationLink(value: Route.bot(b.id)) {
            BotsListCard(bot: b)
        }
        .swipeActions(edge: .trailing) {
            Button(role: .destructive) { deleting = b } label: { Label("Delete", systemImage: "trash") }
        }
        .contextMenu {
            Button { app.go(.bot(b.id)) } label: { Label("Edit", systemImage: "pencil") }
            Button(role: .destructive) { deleting = b } label: { Label("Delete", systemImage: "trash") }
        }
    }

    private func delete(_ b: Bot) {
        Task {
            let ok = await app.perform {
                try await app.api.deleteBot(id: b.id)
                withMotion(Motion.smooth) { app.bots.removeAll { $0.id == b.id } }
                app.touch(.bots)
            }
            if ok {
                deleted += 1
                app.show("Deleted \(b.name)", kind: .success)
            }
        }
    }
}

/// A bot's card: its avatar, name and role, and how it thinks, searches and uses the machine.
private struct BotsListCard: View {
    let bot: Bot

    var body: some View {
        HStack(alignment: .top, spacing: Space.m) {
            Avatar(bot: bot, size: .lg)
                .zoomSource(id: BotZoom.id(bot.id))
            VStack(alignment: .leading, spacing: Space.xs) {
                Text(bot.name).font(.headline).foregroundStyle(.primary)
                if !bot.role.isEmpty {
                    Text(bot.role).font(.subheadline).foregroundStyle(.secondary).lineLimit(2)
                }
                FlowLayout(spacing: 6) {
                    Pill(bot.mode.label)
                    if bot.webSearch {
                        Pill("Web", icon: "globe")
                    }
                    if let machine = BotForm.machinePill(bot.machine) {
                        Pill(machine, icon: "terminal")
                    }
                }
            }
        }
        .padding(.vertical, Space.xs)
        .accessibilityElement(children: .combine)
    }
}

/// A bot's card while the list first loads (redacted by `.skeleton()`).
private struct BotsSkeletonCard: View {
    var body: some View {
        HStack(alignment: .top, spacing: Space.m) {
            RoundedRectangle.forge(14).frame(width: 46, height: 46)
            VStack(alignment: .leading, spacing: Space.xs) {
                Text("Researcher").font(.headline)
                Text("Finds and checks facts with sources").font(.subheadline)
                HStack(spacing: 6) { Pill("Build"); Pill("Web", icon: "globe") }
            }
        }
        .padding(.vertical, Space.xs)
    }
}

/// The bot editor zooms out of the avatar in the Bots list, and only when it was opened from there (from anywhere
/// else there is no avatar to grow out of, so it pushes as usual).
private enum BotZoom {
    static func id(_ botId: String) -> String { "bot-\(botId)" }
}

// MARK: - The bot editor

/// A new bot (/bots/new, `botId` nil) or one of yours (/bots/:id): the web app's BotEditor.
struct BotEditorScreen: View {
    @Environment(AppModel.self) private var app
    let botId: String?

    /// Every bot as the server keeps it, so fields this app doesn't know are saved back untouched.
    @State private var forms = Remote<[BotForm]>()

    var body: some View {
        zoomed
            .task(id: app.stamp(.bots)) {
                guard botId != nil else { return }
                await forms.load(app) { try await app.api.botForms() }
            }
    }

    /// Opened from the Bots list (the screen just below is the list): zoom out of its avatar.
    @ViewBuilder private var zoomed: some View {
        if let botId, openedFromList(botId) {
            content.zoomIn(id: BotZoom.id(botId))
        } else {
            content
        }
    }

    private func openedFromList(_ id: String) -> Bool {
        let path: [Route]
        switch app.tab {
        case .chats: path = app.chatsPath
        case .build: path = app.buildPath
        case .activity: path = app.activityPath
        case .more: path = app.morePath
        }
        guard let i = path.lastIndex(of: .bot(id)), i > 0 else { return false }
        return path[i - 1] == .bots
    }

    @ViewBuilder private var content: some View {
        if let botId {
            RemoteContent(forms, placeholder: { BotEditorSkeleton() }) { all in
                if let form = all.first(where: { $0.id == botId }) {
                    BotEditorForm(original: form, isNew: false).id(botId)
                } else {
                    gone
                }
            }
            .navigationTitle(app.bots.first { $0.id == botId }?.name ?? "Bot")
            .navigationBarTitleDisplayMode(.inline)
        } else {
            BotEditorForm(original: BotForm.blank(), isNew: true)
        }
    }

    private var gone: some View {
        EmptyState(icon: "person.crop.circle.badge.xmark", title: "This bot is gone", text: "It may have been deleted on another device.") {
            Button("All bots") { app.teamsShow(.bots) }
                .buttonStyle(.bordered)
        }
    }
}

/// The editor's shape while the bot loads.
private struct BotEditorSkeleton: View {
    var body: some View {
        Form {
            Section {
                HStack(spacing: 14) {
                    RoundedRectangle.forge(18).frame(width: 62, height: 62)
                    VStack(alignment: .leading, spacing: Space.xs) {
                        Text("Researcher").font(.title2.bold())
                        Text("Finds and checks facts with sources")
                    }
                }
                .padding(.vertical, Space.xs)
            }
            Section {
                Text("Name")
                Text("One line: what this bot does")
            }
            Section("How it works") {
                Text("Thinking")
                Text("Team machine")
                Text("Search the web")
            }
        }
    }
}

/// The editor: what you change is kept here until you save it.
private struct BotEditorForm: View {
    @Environment(AppModel.self) private var app
    /// The bot as it was loaded (a blank one for a new bot).
    let original: BotForm
    let isNew: Bool

    @State private var form: BotForm
    /// What the server has now: the loaded bot, then each successful save. Save is enabled only when you differ.
    @State private var saved: BotForm
    @State private var saving = false
    @State private var deleting = false
    @State private var deleted = 0
    @State private var presetPicked = 0
    @State private var voices: [AVSpeechSynthesisVoice] = []
    @FocusState private var focus: Field?

    private enum Field: Hashable { case emoji, name, role, instructions }

    init(original: BotForm, isNew: Bool) {
        self.original = original
        self.isNew = isNew
        _form = State(initialValue: original)
        _saved = State(initialValue: original)
    }

    private var dirty: Bool { form != saved }
    private var canSave: Bool { !saving && (isNew ? !form.name.trimmed.isEmpty : dirty) }

    var body: some View {
        let editor = Form {
            heroSection
            if isNew {
                presetsSection
            }
            identitySection
            instructionsSection
            howSection
            learningSection
            voiceSection
            if !isNew {
                deleteSection
            }
        }
        .scrollDismissesKeyboard(.interactively)
        .navigationTitle(isNew ? "New bot" : original.name)
        .navigationBarTitleDisplayMode(.inline)
        .onChange(of: form.emoji) { _, value in
            let clipped = BotForm.clip(value, BotForm.emojiLimit)
            if clipped != value { form.emoji = clipped }
        }
        .onChange(of: form.name) { _, value in
            let clipped = BotForm.clip(value, BotForm.nameLimit)
            if clipped != value { form.name = clipped }
        }
        .task { voices = SpeechOutput.availableVoices() }
        .sensoryFeedback(.selection, trigger: presetPicked)
        .sensoryFeedback(.destructive, trigger: deleted)
        .confirmDestructive(BotForm.deleteQuestion(original.name), isPresented: $deleting, actionLabel: "Delete bot") {
            delete()
        }

        // The saving rule: a new bot is created from one full-width button at the bottom; an existing one saves
        // from the toolbar, once something changed.
        if isNew {
            editor.forgeBar(.bottom) { createBar }
        } else {
            editor.toolbar {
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

    private var createBar: some View {
        Button {
            save()
        } label: {
            Text(form.name.trimmed.isEmpty ? "Give it a name" : "Create bot")
                .opacity(saving ? 0 : 1)
                .overlay { if saving { ProgressView().tint(Color.onEmber) } }
                .contentTransition(.opacity)
        }
        .buttonStyle(.forge(.primary, fullWidth: true))
        .disabled(!canSave)
        .motion(Motion.snappy, value: form.name.trimmed.isEmpty)
        .barPadding()
    }

    // MARK: sections

    private var heroSection: some View {
        Section {
            HStack(spacing: 14) {
                Avatar(id: form.id, emoji: form.emoji, size: .xl)
                    .contentTransition(.opacity)
                    .motion(Motion.lively, value: form.emoji)
                VStack(alignment: .leading, spacing: Space.xs) {
                    Text(form.name.isEmpty ? "New bot" : form.name)
                        .font(.title2.bold())
                        .foregroundStyle(.primary)
                    Text(form.role.isEmpty ? "Give it a role below." : form.role)
                        .foregroundStyle(.secondary)
                }
            }
            .padding(.vertical, Space.xs)
            .accessibilityElement(children: .combine)
        }
    }

    private var presetsSection: some View {
        Section {
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: Space.s) {
                    ForEach(BotFormPreset.all) { preset in
                        Button {
                            withMotion(Motion.snappy) { form.apply(preset) }
                            presetPicked += 1
                        } label: {
                            Text(verbatim: "\(preset.emoji) \(preset.name)")
                        }
                        .chipButton()
                    }
                }
                .padding(.vertical, Space.xxs)
            }
        } footer: {
            Text("Start from one of these, then make it yours.")
        }
    }

    private var identitySection: some View {
        Section {
            HStack(alignment: .bottom, spacing: Space.m) {
                TeamField("Emoji") {
                    TextField("🤖", text: $form.emoji)
                        .font(.title2)
                        .multilineTextAlignment(.center)
                        .frame(minWidth: 64)
                        .focused($focus, equals: .emoji)
                        .submitLabel(.next)
                        .onSubmit { focus = .name }
                        .accessibilityLabel("Emoji")
                }
                .fixedSize(horizontal: true, vertical: false)
                TeamField("Name") {
                    TextField("Name", text: $form.name)
                        .textInputAutocapitalization(.words)
                        .focused($focus, equals: .name)
                        .submitLabel(.next)
                        .onSubmit { focus = .role }
                }
            }
            TeamField("Role") {
                TextField("One line: what this bot does", text: $form.role)
                    .focused($focus, equals: .role)
                    .submitLabel(.next)
                    .onSubmit { focus = .instructions }
                    .accessibilityLabel("Role")
            }
        }
    }

    private var instructionsSection: some View {
        Section {
            TextField("Personality and instructions", text: $form.instructions, axis: .vertical)
                .lineLimit(6...20)
                .focused($focus, equals: .instructions)
        } header: {
            Text("Personality and instructions")
        } footer: {
            Text("How it works, what it owns, and when it should ask you.")
        }
    }

    private var howSection: some View {
        Section {
            Picker("Thinking", selection: $form.mode) {
                ForEach(Mode.allCases) { m in
                    Text(m.label).tag(m)
                }
            }
            .pickerStyle(.segmented)
            .accessibilityLabel("Thinking")
            Picker("Team machine", selection: $form.machine) {
                ForEach(BotForm.machineChoices) { p in
                    Text(BotForm.label(p)).tag(p)
                }
            }
            Toggle("Search the web", isOn: $form.webSearch)
                .tint(Color.ember)
        } header: {
            Text("How it works")
        } footer: {
            Text("Thinking: Fast for quick answers, Build for most work, Deep for hard problems.")
        }
    }

    private var learningSection: some View {
        Section("Learning") {
            Picker("New memories", selection: $form.memory) {
                learningOptions
            }
            Picker("New skills", selection: $form.skills) {
                learningOptions
            }
        }
    }

    private var learningOptions: some View {
        ForEach(BotForm.learningChoices, id: \.self) { l in
            Text(BotForm.label(l)).tag(l)
        }
    }

    /// This iPhone only: the voice it reads the bot's replies in.
    private var voiceSection: some View {
        Section {
            Picker("Voice", selection: voice) {
                Text("Automatic").tag("")
                if let saved = form.voice, !voices.contains(where: { $0.identifier == saved }) {
                    Text(saved).tag(saved)
                }
                ForEach(voices, id: \.identifier) { v in
                    Text(v.name).tag(v.identifier)
                }
            }
        } header: {
            Text("Voice")
        } footer: {
            Text("How this iPhone reads its replies aloud.")
        }
    }

    private var voice: Binding<String> {
        Binding(get: { form.voice ?? "" }, set: { form.voice = $0 })
    }

    private var deleteSection: some View {
        Section {
            Button(role: .destructive) {
                deleting = true
            } label: {
                Text("Delete bot").frame(maxWidth: .infinity)
            }
        }
    }

    // MARK: saving

    /// PUT /bots/:id with the whole record; a new bot then shows the list.
    private func save() {
        guard canSave else { return }
        focus = nil
        saving = true
        Task {
            let sent = form
            let ok = await app.perform {
                try await app.api.saveBotForm(sent)
                app.touch(.bots)
                app.show(isNew ? "Created \(form.name.trimmed)" : "Saved", kind: .success)
                if isNew { app.teamsShow(.bots) }
            }
            if ok { saved = sent }
            saving = false
        }
    }

    private func delete() {
        Task {
            let ok = await app.perform {
                try await app.api.deleteBot(id: original.id)
                app.touch(.bots)
            }
            if ok {
                deleted += 1
                app.show("Deleted \(original.name)", kind: .success)
                app.teamsShow(.bots)
            }
        }
    }
}
