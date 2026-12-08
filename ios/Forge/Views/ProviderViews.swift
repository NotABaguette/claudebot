import SwiftUI
import ForgeCore

/// Point the server at any Anthropic- or OpenAI-compatible endpoint. The key goes to your server once; the
/// server makes one tiny test call before saving and never sends the key back.
struct ProviderSettingsView: View {
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    @State private var loaded: ProviderSettings?
    @State private var kind: ProviderKind = .anthropic
    @State private var baseUrl = ""
    @State private var apiKey = ""
    @State private var models = TierModels()
    @State private var saving = false

    private var hostChanged: Bool {
        guard let loaded else { return true }
        return URL(string: baseUrl.trimmingCharacters(in: .whitespaces))?.host != URL(string: loaded.baseUrl)?.host
    }
    private var needsKey: Bool { loaded?.hasKey != true || hostChanged }
    private var canSave: Bool {
        !saving && !baseUrl.trimmingCharacters(in: .whitespaces).isEmpty
            && (!needsKey || !apiKey.trimmingCharacters(in: .whitespaces).isEmpty)
            && (kind == .anthropic || models.isComplete)
    }

    var body: some View {
        Form {
            Section {
                Picker("API", selection: $kind) {
                    ForEach(ProviderKind.allCases) { Text($0.label).tag($0) }
                }
                .pickerStyle(.segmented)
                TextField(kind == .anthropic ? "https://api.anthropic.com" : "https://api.openai.com/v1", text: $baseUrl)
                    .textInputAutocapitalization(.never).autocorrectionDisabled().keyboardType(.URL)
                Menu("Start from a preset") {
                    ForEach(ProviderSettings.presets) { p in
                        Button(p.name) { kind = p.kind; baseUrl = p.baseUrl; models = TierModels() }
                    }
                }
            } header: {
                Text("Endpoint")
            } footer: {
                Text(kind == .anthropic
                     ? "Anthropic itself, or any gateway that speaks Claude's Messages API."
                     : "Anything that speaks OpenAI's Chat Completions: OpenAI, OpenRouter, Groq, Together, DeepSeek, Mistral, vLLM, Ollama, LM Studio…"
                     + (loaded?.allowPrivate == true ? "" : " Addresses on your own network need FORGE_ALLOW_PRIVATE_PROVIDER=1 in the server config."))
            }

            Section {
                SecureField(needsKey ? "API key" : "Saved on your server (leave empty to keep)", text: $apiKey)
                    .textInputAutocapitalization(.never).autocorrectionDisabled()
            } header: {
                Text("API key")
            } footer: {
                Text("Stored only on your server, never on this phone or in the team machines. A new address always needs its own key.")
            }

            Section {
                LabeledContent("Fast") {
                    TextField(kind == .anthropic ? "Claude's Fast model" : "e.g. gpt-5-mini", text: $models.fast)
                        .multilineTextAlignment(.trailing).textInputAutocapitalization(.never).autocorrectionDisabled()
                }
                LabeledContent("Build") {
                    TextField(kind == .anthropic ? "Claude's Build model" : "e.g. gpt-5", text: $models.build)
                        .multilineTextAlignment(.trailing).textInputAutocapitalization(.never).autocorrectionDisabled()
                }
                LabeledContent("Deep") {
                    TextField(kind == .anthropic ? "Claude's Deep model" : "e.g. o3", text: $models.deep)
                        .multilineTextAlignment(.trailing).textInputAutocapitalization(.never).autocorrectionDisabled()
                }
            } header: {
                Text("Models")
            } footer: {
                Text(kind == .anthropic
                     ? "Leave empty to use Claude's own model for each tier. A gateway may name them differently."
                     : "The provider's model name for each tier. Bots in Fast mode use the first, and so on. The Loop Master and Coach use Deep.")
            }

            if kind == .openai {
                Section("Good to know") {
                    Text("Forge translates Claude's API for this provider. Text, images, tools and streaming work. Web search, reading PDFs, extended thinking and prompt caching don't, and Claude Code on the team machines works best with strong tool-calling models. Budgets are estimated at Claude's prices.")
                        .font(.callout).foregroundStyle(.secondary)
                }
            }

            Section {
                Button {
                    Task { await save() }
                } label: {
                    HStack { Text("Test and save"); Spacer(); if saving { ProgressView() } }
                }
                .disabled(!canSave)
            } footer: {
                Text("The server sends one tiny message with the Fast model first and only saves if it works.")
            }
        }
        .navigationTitle("Model provider")
        .task { await load() }
    }

    private func load() async {
        guard let client = model.client else { return }
        do {
            let s = try await client.providerSettings()
            loaded = s
            kind = s.kind
            baseUrl = s.baseUrl
            // for Anthropic the server fills empty tiers with Claude's ids; show them empty so they stay automatic
            models = s.kind == .anthropic && s.baseUrl == "https://api.anthropic.com" ? TierModels() : s.models
        } catch { model.show(error) }
    }

    private func save() async {
        guard let client = model.client else { return }
        saving = true
        defer { saving = false }
        do {
            loaded = try await client.setProvider(kind: kind, baseUrl: baseUrl, apiKey: apiKey, models: models)
            apiKey = ""
            model.banner = "Provider saved. Your bots are ready."
            dismiss()
        } catch { model.show(error) }
    }
}

/// Your Claude subscription for Claude Code on the team machines.
struct SubscriptionSection: View {
    @Environment(AppModel.self) private var model
    let isSet: Bool
    var changed: () async -> Void
    @State private var token = ""
    @State private var saving = false

    var body: some View {
        Section {
            SecureField(isSet ? "Replace token (sk-ant-oat01-…)" : "sk-ant-oat01-…", text: $token)
                .textInputAutocapitalization(.never).autocorrectionDisabled()
            Button {
                Task { await save() }
            } label: {
                HStack { Text("Save token to server"); Spacer(); if saving { ProgressView() } }
            }
            .disabled(saving || !token.trimmingCharacters(in: .whitespaces).hasPrefix("sk-ant-oat"))
            if isSet {
                Button("Stop using my subscription", role: .destructive) { Task { await remove() } }
            }
        } header: {
            Text("Claude subscription (team machines)")
        } footer: {
            Text("On your own computer run `claude setup-token`, sign in with your Pro or Max plan and paste the token here. Background runs, loop workers and routines then run Claude Code on your subscription instead of the API key. The app's chat, the Loop Master and the Coach still use the model provider: Anthropic only allows subscription use through Claude Code itself. This is for your own use: don't share this server with others while it's set. The token is visible to code running inside your team machines.")
        }
    }

    private func save() async {
        guard let client = model.client else { return }
        saving = true
        defer { saving = false }
        do {
            try await client.setSubscription(token: token)
            token = ""
            model.banner = "Subscription saved. Team machines will use it from the next run."
            await changed()
        } catch { model.show(error) }
    }

    private func remove() async {
        guard let client = model.client else { return }
        do {
            try await client.removeSubscription()
            await changed()
        } catch { model.show(error) }
    }
}
