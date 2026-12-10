import SwiftUI
import AVFoundation
import ForgeCore

/// Every bot (/bots): the web app's BotList.
struct BotsScreen: View {
    @Environment(AppModel.self) private var app
    @State private var loaded = false

    var body: some View {
        List {
            Section {
                if app.bots.isEmpty {
                    emptyOrLoading
                } else {
                    ForEach(app.bots) { b in
                        NavigationLink(value: Route.bot(b.id)) {
                            BotsListCard(bot: b)
                        }
                    }
                }
            } header: {
                Text("Each bot keeps its own memory and skills, and can be on any number of teams.")
                    .font(.subheadline)
                    .textCase(nil)
            }
        }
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
            loaded = true
        }
        .refreshable { await app.refreshBots() }
    }

    @ViewBuilder private var emptyOrLoading: some View {
        if loaded {
            EmptyState(icon: "person.2", title: "No bots yet", text: "Create one by hand, or describe the work and let Forge draft the team.") {
                Button {
                    app.go(.build(team: nil))
                } label: {
                    Label("Build a team", systemImage: "hammer")
                }
                .buttonStyle(.borderedProminent)
            }
        } else {
            ProgressView().frame(maxWidth: .infinity, minHeight: 120)
        }
    }
}

/// A bot's card: its avatar, name and role, and how it thinks, searches and uses the machine.
private struct BotsListCard: View {
    let bot: Bot

    var body: some View {
        HStack(alignment: .top, spacing: 12) {
            Avatar(bot: bot, size: .lg)
            VStack(alignment: .leading, spacing: 4) {
                Text(bot.name).font(.headline).foregroundStyle(Color.hue(bot.id))
                if !bot.role.isEmpty {
                    Text(bot.role).font(.subheadline).foregroundStyle(.secondary).lineLimit(2)
                }
                pills
            }
        }
        .padding(.vertical, 4)
    }

    private var pills: some View {
        HStack(spacing: 6) {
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

// MARK: - The bot editor

/// A new bot (/bots/new, `botId` nil) or one of yours (/bots/:id): the web app's BotEditor.
struct BotEditorScreen: View {
    @Environment(AppModel.self) private var app
    let botId: String?

    /// Every bot as the server keeps it, so fields this app doesn't know are saved back untouched.
    @State private var forms = Remote<[BotForm]>()

    var body: some View {
        content
            .task(id: app.stamp(.bots)) {
                guard botId != nil else { return }
                await forms.load(app) { try await app.api.botForms() }
            }
    }

    @ViewBuilder private var content: some View {
        if let botId {
            RemoteContent(forms) { all in
                if let form = all.first(where: { $0.id == botId }) {
                    BotEditorForm(original: form, isNew: false).id(botId)
                } else {
                    gone
                }
            }
        } else {
            BotEditorForm(original: BotForm.blank(), isNew: true)
        }
    }

    private var gone: some View {
        EmptyState(icon: "person.crop.circle.badge.xmark", title: "This bot is gone", text: "It may have been deleted on another device.") {
            Button("All bots") { app.teamsShow(.bots) }
                .buttonStyle(.bordered)
        }
        .navigationTitle("Bot")
        .navigationBarTitleDisplayMode(.inline)
    }
}

/// The editor: what you change is kept here until you save it.
private struct BotEditorForm: View {
    @Environment(AppModel.self) private var app
    /// The bot as it was loaded (a blank one for a new bot).
    let original: BotForm
    let isNew: Bool

    @State private var form: BotForm
    @State private var saving = false
    @State private var voices: [AVSpeechSynthesisVoice] = []

    init(original: BotForm, isNew: Bool) {
        self.original = original
        self.isNew = isNew
        _form = State(initialValue: original)
    }

    var body: some View {
        Form {
            heroSection
            if isNew {
                presetsSection
            }
            identitySection
            instructionsSection
            howSection
            learningSection
            voiceSection
            saveSection
            if !isNew {
                deleteSection
            }
        }
        .scrollDismissesKeyboard(.interactively)
        .navigationTitle(isNew ? "New bot" : original.name)
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .confirmationAction) {
                Button(saveTitle) { save() }
                    .disabled(saving)
            }
        }
        .onChange(of: form.emoji) { _, value in
            let clipped = BotForm.clip(value, BotForm.emojiLimit)
            if clipped != value { form.emoji = clipped }
        }
        .onChange(of: form.name) { _, value in
            let clipped = BotForm.clip(value, BotForm.nameLimit)
            if clipped != value { form.name = clipped }
        }
        .task { voices = SpeechOutput.availableVoices() }
    }

    private var saveTitle: String { isNew ? "Create bot" : "Save changes" }

    // MARK: sections

    private var heroSection: some View {
        Section {
            HStack(spacing: 14) {
                Avatar(id: form.id, emoji: form.emoji, size: .xl)
                VStack(alignment: .leading, spacing: 4) {
                    Text(form.name.isEmpty ? "New bot" : form.name)
                        .font(.title2.bold())
                        .foregroundStyle(Color.hue(form.id))
                    Text(form.role.isEmpty ? "Give it a role below." : form.role)
                        .foregroundStyle(.secondary)
                }
            }
            .padding(.vertical, 4)
        }
    }

    private var presetsSection: some View {
        Section {
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 8) {
                    ForEach(BotFormPreset.all) { preset in
                        Button("\(preset.emoji) \(preset.name)") { form.apply(preset) }
                            .buttonStyle(.bordered)
                    }
                }
                .padding(.vertical, 2)
            }
        }
    }

    private var identitySection: some View {
        Section {
            HStack(alignment: .bottom, spacing: 12) {
                TeamField("Emoji") {
                    TextField("🤖", text: $form.emoji)
                        .font(.title2)
                        .multilineTextAlignment(.center)
                        .frame(width: 64)
                }
                .fixedSize(horizontal: true, vertical: false)
                TeamField("Name") {
                    TextField("Name", text: $form.name)
                        .textInputAutocapitalization(.words)
                }
            }
            TeamField("Role") {
                TextField("One line: what this bot does", text: $form.role)
            }
        }
    }

    private var instructionsSection: some View {
        Section {
            TextField("Personality and instructions", text: $form.instructions, axis: .vertical)
                .lineLimit(6...20)
        } header: {
            Text("Personality and instructions")
        } footer: {
            Text("How it works, what it owns, and when it should ask you.")
        }
    }

    private var howSection: some View {
        Section("How it works") {
            TeamField("Thinking", hint: "Fast for quick answers, Build for most work, Deep for hard problems.") {
                Picker("Thinking", selection: $form.mode) {
                    ForEach(Mode.allCases) { m in
                        Text(m.label).tag(m)
                    }
                }
                .pickerStyle(.segmented)
                .labelsHidden()
            }
            Picker("Team machine", selection: $form.machine) {
                ForEach(BotForm.machineChoices) { p in
                    Text(BotForm.label(p)).tag(p)
                }
            }
            Toggle("Search the web", isOn: $form.webSearch)
                .tint(Color.ember)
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
        Section("Voice") {
            Picker("Voice", selection: voice) {
                Text("Automatic").tag("")
                if let saved = form.voice, !voices.contains(where: { $0.identifier == saved }) {
                    Text(saved).tag(saved)
                }
                ForEach(voices, id: \.identifier) { v in
                    Text(v.name).tag(v.identifier)
                }
            }
        }
    }

    private var voice: Binding<String> {
        Binding(get: { form.voice ?? "" }, set: { form.voice = $0 })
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
            .disabled(saving)
        }
    }

    private var deleteSection: some View {
        Section {
            ActButton(role: .destructive, confirm: BotForm.deleteQuestion(original.name), confirmLabel: "Delete") {
                try await app.api.deleteBot(id: original.id)
                app.touch(.bots)
                app.teamsShow(.bots)
            } label: {
                Label("Delete", systemImage: "trash")
            }
        }
    }

    // MARK: saving

    /// PUT /bots/:id with the whole record; a new bot then shows the list.
    private func save() {
        saving = true
        Task {
            await app.perform {
                try await app.api.saveBotForm(form)
                app.touch(.bots)
                app.show("Saved")
                if isNew { app.teamsShow(.bots) }
            }
            saving = false
        }
    }
}
