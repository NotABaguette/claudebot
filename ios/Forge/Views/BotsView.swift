import SwiftUI
import AVFoundation
import ForgeCore

struct BotsView: View {
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    @State private var editing: Bot?

    var body: some View {
        List {
            ForEach(model.bots) { b in
                Button { editing = b } label: {
                    HStack(spacing: 12) {
                        Text(b.emoji).font(.title2)
                        VStack(alignment: .leading) {
                            Text(b.name).font(.headline)
                            Text(b.role).font(.caption).foregroundStyle(.secondary).lineLimit(2)
                        }
                        Spacer()
                        Text(b.mode.label).font(.caption).foregroundStyle(.secondary)
                    }
                }
                .tint(.primary)
            }
            .onDelete { idx in idx.map { model.bots[$0].id }.forEach(model.deleteBot) }
        }
        .overlay {
            if model.bots.isEmpty { ContentUnavailableView("No bots yet", systemImage: "person.2", description: Text("Start a team or create a bot.")) }
        }
        .navigationTitle("Bots")
        .toolbar {
            ToolbarItem(placement: .confirmationAction) { Button("Done") { dismiss() } }
            ToolbarItem(placement: .topBarLeading) { Button { editing = Bot(name: "", role: "") } label: { Image(systemName: "plus") } }
        }
        .sheet(item: $editing) { b in NavigationStack { BotEditor(bot: b) } }
    }
}

struct BotEditor: View {
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    @State var bot: Bot
    var onSave: (Bot) -> Void = { _ in }

    var body: some View {
        Form {
            Section {
                HStack {
                    TextField("🤖", text: $bot.emoji)
                        .font(.largeTitle).frame(width: 56).multilineTextAlignment(.center)
                        .onChange(of: bot.emoji) { _, v in if v.count > 1 { bot.emoji = String(v.suffix(1)) } }
                    TextField("Name (one word, used for @mentions)", text: $bot.name)
                        .font(.title3).textInputAutocapitalization(.words).autocorrectionDisabled()
                }
                TextField("Role: what this bot is responsible for", text: $bot.role, axis: .vertical).lineLimit(2...4)
            }
            Section {
                TextEditor(text: $bot.instructions).frame(minHeight: 140)
            } header: {
                Text("Instructions")
            } footer: {
                Text("How this bot works: standards, tools, style. Every bot already follows the builder rules: one goal, shortest path, no filler.")
            }
            Section {
                Picker("Mode", selection: $bot.mode) {
                    ForEach(Mode.allCases) { m in Text(m.label).tag(m) }
                }
                .pickerStyle(.segmented)
                Toggle("Web search", isOn: $bot.webSearch)
            } header: {
                Text("Brain")
            } footer: {
                Text(modeHelp)
            }
            Section {
                Picker("Memories", selection: $bot.learning.memory) { policyOptions }
                Picker("Skills", selection: $bot.learning.skills) { policyOptions }
            } header: {
                Text("Learning")
            } footer: {
                Text("Auto saves right away (you can undo it in Learning). Ask first waits for your approval. Off never saves.")
            }
            Section {
                Picker("Machine", selection: Binding(get: { bot.machinePolicy }, set: { bot.machine = $0 })) {
                    ForEach(CommandPolicy.allCases) { p in Text(p.label).tag(p) }
                }
            } header: {
                Text("Team machine")
            } footer: {
                Text(machineHelp)
            }
            Section("Voice") {
                Picker("Voice", selection: Binding(get: { bot.voice ?? "" }, set: { bot.voice = $0.isEmpty ? nil : $0 })) {
                    Text("Automatic").tag("")
                    ForEach(SpeechOutput.availableVoices(), id: \.identifier) { v in Text(v.name).tag(v.identifier) }
                }
            }
        }
        .navigationTitle(bot.name.isEmpty ? "New bot" : bot.name)
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
            ToolbarItem(placement: .confirmationAction) {
                Button("Save") {
                    if bot.emoji.isEmpty { bot.emoji = "🤖" }
                    model.saveBot(bot)
                    onSave(bot)
                    dismiss()
                }
                .disabled(bot.name.trimmingCharacters(in: .whitespaces).isEmpty || bot.role.trimmingCharacters(in: .whitespaces).isEmpty)
            }
        }
    }

    @ViewBuilder private var policyOptions: some View {
        Text("Auto").tag(LearningPolicy.auto)
        Text("Ask first").tag(LearningPolicy.ask)
        Text("Off").tag(LearningPolicy.off)
    }

    private var machineHelp: String {
        switch bot.machinePolicy {
        case .askRisky: return "Runs commands and edits files on the team's Linux machine. Risky steps (sudo, installs, git push, deleting folders, anything outside /workspace) wait for your Allow."
        case .free: return "Runs everything without asking. The container is still the boundary: no access to your server, keys or other teams."
        case .askAlways: return "Every command and file change waits for your Allow."
        case .off: return "This bot can't use the machine. It only talks."
        }
    }

    private var modeHelp: String {
        switch bot.mode {
        case .fast: return "Fast: Haiku, quickest replies. Good for lookups and short tasks."
        case .build: return "Build: Sonnet, the default for real work."
        case .deep: return "Deep: Opus with visible reasoning, for hard problems. Slower and costs more."
        }
    }
}
