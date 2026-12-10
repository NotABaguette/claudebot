import SwiftUI
import ForgeCore

// Settings → Model: the provider the server's model calls go to, its key, the Claude plan for background work,
// and the server's own web search.

struct SettingsModelSection: View {
    let data: SettingsData

    var body: some View {
        Section {
            if let p = data.provider.value {
                SettingsProviderRows(provider: p, data: data)
            } else {
                SettingsLoadingRow(error: data.provider.error)
            }
        } header: {
            Label("Model", systemImage: "cpu")
        }
    }
}

struct SettingsProviderRows: View {
    @Environment(AppModel.self) private var app
    let provider: ProviderSettings
    let data: SettingsData

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack(spacing: 6) {
                Text(verbatim: provider.kind.label)
                Spacer(minLength: 8)
                Pill(provider.hasKey ? "Key saved" : "No key", tint: provider.hasKey ? Color.ok : Color.bad)
            }
            Text(verbatim: provider.baseUrl)
                .font(.footnote.monospaced())
                .foregroundStyle(.secondary)
                .textSelection(.enabled)
            Text(verbatim: provider.models.line)
                .font(.footnote)
                .foregroundStyle(.secondary)
        }
        SettingsPlanRows(provider: provider, data: data)
        SettingsWebSearchRow(status: data.webSearch.value)
        Button("Change provider or key") { data.sheet = .provider(provider) }
        subscriptionRow
    }

    private var subscriptionTitle: String {
        provider.subscription ? "Replace subscription token" : "Add subscription token"
    }

    private var subscriptionRow: some View {
        HStack {
            Button(subscriptionTitle) {
                data.sheet = .subscription
            }
            if provider.subscription {
                Spacer()
                ActButton("Remove", role: .destructive, confirm: "Remove the subscription token?", confirmLabel: "Remove") {
                    data.provider.value = try await app.api.removeSubscription()
                    await data.loadPlan(app)
                }
            }
        }
        .buttonStyle(.borderless)
    }
}

/// "Claude plan: Connected": what background runs use, and whether the plan is out of usage for now.
struct SettingsPlanRows: View {
    @Environment(AppModel.self) private var app
    let provider: ProviderSettings
    let data: SettingsData

    private var plan: ProviderPlanStatus? { data.plan.value }

    var body: some View {
        if !provider.subscription {
            VStack(alignment: .leading, spacing: 2) {
                Text("Claude plan: not connected.")
                let note = ProviderPlanStatus.notConnectedNote(hasKey: provider.hasKey)
                if !note.isEmpty {
                    Text(verbatim: note).font(.footnote).foregroundStyle(.secondary)
                }
            }
        } else {
            VStack(alignment: .leading, spacing: 6) {
                HStack(spacing: 6) {
                    Text("Claude plan:")
                    Pill("Connected", tint: Color.ok)
                }
                if let until = plan?.limitedUntil {
                    Pill("Out of usage until " + Self.when(until), tint: Color.warn)
                }
                Text(verbatim: ProviderPlanStatus.explanation(hasKey: provider.hasKey, limited: plan?.isLimited == true))
                    .font(.footnote)
                    .foregroundStyle(.secondary)
            }
            if plan?.isLimited == true {
                ActButton("Try the plan again") {
                    data.plan.value = try await app.api.retryProviderPlan()
                }
            }
        }
    }

    /// "Fri 3:00 PM"
    static func when(_ iso: String) -> String {
        guard let d = Format.date(iso) else { return iso }
        return d.formatted(.dateTime.weekday(.abbreviated).hour().minute())
    }
}

/// "Web search: Search up · Page reader up", from the server's own SearXNG and Crawl4AI.
struct SettingsWebSearchRow: View {
    let status: SettingsWebSearchStatus?

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 6) {
                Text("Web search:")
                pill(status?.search, on: "Search up", off: "Search down")
                pill(status?.reader, on: "Page reader up", off: "Page reader down")
            }
            if status?.firewall == false {
                Pill("Crawler firewall missing", tint: Color.warn)
            }
            Text(verbatim: SettingsWebSearchStatus.note(status))
                .font(.footnote)
                .foregroundStyle(.secondary)
        }
    }

    private func pill(_ ok: Bool?, on: String, off: String) -> Pill {
        guard let ok else { return Pill("Checking") }
        return Pill(ok ? on : off, tint: ok ? Color.ok : Color.bad)
    }
}

// MARK: - Sheets

/// "Model provider": Anthropic or any OpenAI-compatible endpoint. The server tests it before saving.
struct SettingsProviderForm: View {
    @Environment(AppModel.self) private var app
    @Environment(\.dismiss) private var dismiss
    let data: SettingsData
    @State private var kind: ProviderKind
    @State private var baseUrl: String
    @State private var apiKey = ""
    @State private var fast: String
    @State private var build: String
    @State private var deep: String

    init(data: SettingsData, current p: ProviderSettings) {
        self.data = data
        _kind = State(initialValue: p.kind)
        _baseUrl = State(initialValue: p.baseUrl)
        _fast = State(initialValue: p.models.fast)
        _build = State(initialValue: p.models.build)
        _deep = State(initialValue: p.models.deep)
    }

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    Picker("Provider", selection: $kind) {
                        ForEach(ProviderKind.allCases) { k in
                            Text(k.label).tag(k)
                        }
                    }
                    .pickerStyle(.segmented)
                    .labelsHidden()
                    .onChange(of: kind) { _, k in baseUrl = k.defaultBaseUrl }
                }
                Section("Endpoint") {
                    TextField("https://api.openai.com/v1", text: $baseUrl)
                        .font(.body.monospaced())
                        .keyboardType(.URL)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                }
                Section {
                    SecureField("API key", text: $apiKey)
                        .font(.body.monospaced())
                } header: {
                    Text("API key")
                } footer: {
                    Text(verbatim: "Sent once to your server, checked with a tiny test call, then kept only there. Leave empty to keep the saved key.")
                }
                Section("Models") {
                    modelField("Fast model", $fast)
                    modelField("Build model", $build)
                    modelField("Deep model", $deep)
                }
            }
            .navigationTitle("Model provider")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Cancel") { dismiss() }
                }
                ToolbarItem(placement: .confirmationAction) {
                    ActButton("Test & save") { try await save() }
                }
            }
        }
    }

    private func modelField(_ label: String, _ value: Binding<String>) -> some View {
        LabeledContent(label) {
            TextField(kind.modelPlaceholder, text: value)
                .font(.body.monospaced())
                .multilineTextAlignment(.trailing)
                .textInputAutocapitalization(.never)
                .autocorrectionDisabled()
        }
    }

    private func save() async throws {
        let saved = try await app.api.setProvider(kind: kind, baseUrl: baseUrl, apiKey: apiKey,
                                                  models: TierModels(fast: fast, build: build, deep: deep))
        data.provider.value = saved
        app.show("Saved and tested")
        dismiss()
        await data.loadPlan(app)
        await data.loadHealth(app)
    }
}

/// "Claude subscription": a token from `claude setup-token`, for Claude Code on the team machines.
struct SettingsSubscriptionForm: View {
    @Environment(AppModel.self) private var app
    @Environment(\.dismiss) private var dismiss
    let data: SettingsData
    @State private var token = ""

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    Text("On your own computer run `claude setup-token` and paste the token here. Team machines then run Claude Code on your subscription.")
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                    SecureField("sk-ant-oat01-…", text: $token)
                        .font(.body.monospaced())
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                }
            }
            .navigationTitle("Claude subscription")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Cancel") { dismiss() }
                }
                ToolbarItem(placement: .confirmationAction) {
                    ActButton("Save") { try await save() }
                        .disabled(token.trimmed.isEmpty)
                }
            }
        }
    }

    private func save() async throws {
        data.provider.value = try await app.api.setSubscription(token: token)
        dismiss()
        await data.loadPlan(app)
    }
}
