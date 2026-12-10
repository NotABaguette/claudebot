import SwiftUI
import ForgeCore

// Settings → Model: the provider the server's model calls go to, its key, the Claude plan for background work,
// and the server's own web search.

struct SettingsModelPage: View {
    @Environment(AppModel.self) private var app
    let data: SettingsData

    var body: some View {
        Form {
            if let p = data.provider.value {
                SettingsProviderSection(provider: p, data: data)
                SettingsPlanSection(provider: p, data: data)
            } else {
                Section("Provider") {
                    LabeledContent("Provider", value: "Anthropic").skeleton()
                    SettingsPending(remote: data.provider, sample: "https://api.anthropic.com")
                }
            }
            SettingsWebSearchSection(status: data.webSearch.value)
        }
        .navigationTitle("Model")
        .navigationBarTitleDisplayMode(.inline)
        .refreshable {
            async let a: Void = data.loadProvider(app)
            async let b: Void = data.loadWebSearch(app)
            _ = await (a, b)
        }
        .settingsSheets(data)
    }
}

/// "Provider  Anthropic ›" (opens the provider sheet), the key and the endpoint; the three models in the footer.
struct SettingsProviderSection: View {
    let provider: ProviderSettings
    let data: SettingsData

    var body: some View {
        Section {
            Button {
                data.sheet = .provider(provider)
            } label: {
                LabeledContent {
                    HStack(spacing: Space.xs) {
                        Text(verbatim: provider.kind.label)
                        Image(systemName: "chevron.right")
                            .font(.footnote.weight(.semibold))
                            .foregroundStyle(.tertiary)
                            .accessibilityHidden(true)
                    }
                } label: {
                    Text("Provider").foregroundStyle(Color.primary)
                }
            }
            .accessibilityHint("Change the provider or its key")
            LabeledContent("API key") {
                Pill(provider.hasKey ? "Saved" : "None", tone: provider.hasKey ? .ok : .bad)
            }
            LabeledContent("Endpoint") {
                Text(verbatim: provider.baseUrl.isEmpty ? "Not set" : provider.baseUrl)
                    .font(.footnote.monospaced())
                    .lineLimit(2)
                    .truncationMode(.middle)
                    .textSelection(.enabled)
            }
        } header: {
            Text("Provider")
        } footer: {
            Text(verbatim: provider.models.line)
        }
    }
}

/// "Claude plan": whether background work runs on your subscription, whether it's out of usage, and the token.
struct SettingsPlanSection: View {
    @Environment(AppModel.self) private var app
    let provider: ProviderSettings
    let data: SettingsData
    @State private var removing = false

    private var plan: ProviderPlanStatus? { data.plan.value }
    private var limited: Bool { plan?.isLimited == true }

    var body: some View {
        Section {
            LabeledContent("Status") {
                if provider.subscription {
                    Pill(limited ? "Out of usage" : "Connected", tone: limited ? .warn : .ok)
                        .contentTransition(.opacity)
                } else {
                    Text("Not connected")
                }
            }
            if let until = plan?.limitedUntil {
                LabeledContent("Back") {
                    Text(verbatim: Self.when(until)).monospacedDigit()
                }
                ActButton("Try the plan again") {
                    data.plan.value = try await app.api.retryProviderPlan()
                }
                .tint(Color.emberText)
            }
            Button(provider.subscription ? "Replace subscription token" : "Add subscription token") {
                data.sheet = .subscription
            }
            .tint(Color.emberText)
            if provider.subscription {
                Button("Remove subscription token", role: .destructive) { removing = true }
            }
        } header: {
            Text("Claude plan")
        } footer: {
            Text(verbatim: footer)
        }
        .confirmDestructive("Remove the subscription token?", isPresented: $removing, actionLabel: "Remove token",
                            message: "Team machines go back to the API key.") {
            Task {
                _ = await app.perform {
                    let p = try await app.api.removeSubscription()
                    withMotion(Motion.smooth) { data.provider.value = p }
                    app.show("Removed", kind: .success)
                }
                await data.loadPlan(app)
            }
        }
    }

    private var footer: String {
        if !provider.subscription {
            let note = ProviderPlanStatus.notConnectedNote(hasKey: provider.hasKey)
            return (note.isEmpty ? "" : note + " ") + "Add a token from claude setup-token to run team machines on your Claude subscription."
        }
        return ProviderPlanStatus.explanation(hasKey: provider.hasKey, limited: limited)
    }

    /// "Fri 3:00 PM"
    static func when(_ iso: String) -> String {
        guard let d = Format.date(iso) else { return iso }
        return d.formatted(.dateTime.weekday(.abbreviated).hour().minute())
    }
}

/// "Web search": the server's own SearXNG and Crawl4AI, up or down.
struct SettingsWebSearchSection: View {
    let status: SettingsWebSearchStatus?

    var body: some View {
        Section {
            LabeledContent("Search") { pill(status?.search) }
            LabeledContent("Page reader") { pill(status?.reader) }
            if status?.firewall == false {
                Label("The crawler's firewall rule is missing.", systemImage: "exclamationmark.triangle.fill")
                    .font(.subheadline)
                    .foregroundStyle(Color.warn)
            }
        } header: {
            Text("Web search")
        } footer: {
            Text(verbatim: SettingsWebSearchStatus.note(status))
        }
    }

    private func pill(_ ok: Bool?) -> some View {
        Group {
            if let ok {
                Pill(ok ? "Up" : "Down", icon: ok ? "checkmark" : "xmark", tone: ok ? .ok : .bad)
            } else {
                Pill("Checking")
            }
        }
        .contentTransition(.opacity)
        .motion(Motion.fade, value: ok)
    }
}

// MARK: - Sheets

extension View {
    /// The provider, subscription and add-connection sheets, on the page that opens them.
    func settingsSheets(_ data: SettingsData) -> some View {
        modifier(SettingsSheets(data: data))
    }
}

private struct SettingsSheets: ViewModifier {
    @Environment(AppModel.self) private var app
    @Bindable var data: SettingsData

    func body(content: Content) -> some View {
        content.sheet(item: $data.sheet) { sheet in
            Group {
                switch sheet {
                case .provider(let p):
                    SettingsProviderForm(data: data, current: p)
                        .presentationDetents([.large])
                case .subscription:
                    SettingsSubscriptionForm(data: data)
                        .presentationDetents([.medium, .large])
                case .addConnection:
                    AddConnectionForm(data: data)
                        .presentationDetents([.large])
                }
            }
            .presentationDragIndicator(.visible)
            .environment(app)
        }
    }
}

/// "Model provider": Anthropic or any OpenAI-compatible endpoint. The server tests it before saving.
struct SettingsProviderForm: View {
    @Environment(AppModel.self) private var app
    @Environment(\.dismiss) private var dismiss
    let data: SettingsData
    private let current: ProviderSettings
    @State private var kind: ProviderKind
    @State private var baseUrl: String
    @State private var apiKey = ""
    @State private var fast: String
    @State private var build: String
    @State private var deep: String
    @State private var discarding = false
    @FocusState private var focus: Field?

    private enum Field: Hashable { case url, key, fast, build, deep }

    init(data: SettingsData, current p: ProviderSettings) {
        self.data = data
        self.current = p
        _kind = State(initialValue: p.kind)
        _baseUrl = State(initialValue: p.baseUrl)
        _fast = State(initialValue: p.models.fast)
        _build = State(initialValue: p.models.build)
        _deep = State(initialValue: p.models.deep)
    }

    private var dirty: Bool {
        kind != current.kind || baseUrl != current.baseUrl || !apiKey.isEmpty
            || TierModels(fast: fast, build: build, deep: deep) != current.models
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
                    .listRowBackground(Color.clear)
                    .listRowInsets(EdgeInsets())
                    .onChange(of: kind) { _, k in baseUrl = k.defaultBaseUrl }
                }
                Section("Endpoint") {
                    TextField("https://api.openai.com/v1", text: $baseUrl)
                        .font(.body.monospaced())
                        .keyboardType(.URL)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .focused($focus, equals: .url)
                        .submitLabel(.next)
                        .onSubmit { focus = .key }
                }
                Section {
                    SecureField("API key", text: $apiKey)
                        .font(.body.monospaced())
                        .focused($focus, equals: .key)
                        .submitLabel(.next)
                        .onSubmit { focus = .fast }
                } header: {
                    Text("API key")
                } footer: {
                    Text(verbatim: "Sent once to your server, checked with a tiny test call, then kept only there. Leave empty to keep the saved key.")
                }
                Section("Models") {
                    modelField("Fast model", $fast, .fast, next: .build)
                    modelField("Build model", $build, .build, next: .deep)
                    modelField("Deep model", $deep, .deep, next: nil)
                }
            }
            .navigationTitle("Model provider")
            .navigationBarTitleDisplayMode(.inline)
            .scrollDismissesKeyboard(.interactively)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Cancel") { if dirty { discarding = true } else { dismiss() } }
                }
                ToolbarItem(placement: .confirmationAction) {
                    ActButton { try await save() } label: { Text("Test & save").bold() }
                        .disabled(!dirty)
                }
            }
            .confirmDestructive("Discard your changes?", isPresented: $discarding, actionLabel: "Discard changes") { dismiss() }
        }
        .interactiveDismissDisabled(dirty)
    }

    private func modelField(_ label: String, _ value: Binding<String>, _ field: Field, next: Field?) -> some View {
        LabeledContent(label) {
            TextField(kind.modelPlaceholder, text: value)
                .font(.body.monospaced())
                .multilineTextAlignment(.trailing)
                .textInputAutocapitalization(.never)
                .autocorrectionDisabled()
                .focused($focus, equals: field)
                .submitLabel(next == nil ? .done : .next)
                .onSubmit { focus = next }
        }
    }

    private func save() async throws {
        focus = nil
        let saved = try await app.api.setProvider(kind: kind, baseUrl: baseUrl, apiKey: apiKey,
                                                  models: TierModels(fast: fast, build: build, deep: deep))
        withMotion(Motion.smooth) { data.provider.value = saved }
        app.show("Saved and tested", kind: .success)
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
    @FocusState private var focused: Bool

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    SecureField("sk-ant-oat01-…", text: $token)
                        .font(.body.monospaced())
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .focused($focused)
                        .submitLabel(.done)
                        .onSubmit { if !token.trimmed.isEmpty { Task { _ = await app.perform { try await save() } } } }
                } header: {
                    Text("Token")
                } footer: {
                    Text("On your own computer run `claude setup-token` and paste the token here. Team machines then run Claude Code on your subscription.")
                }
            }
            .navigationTitle("Claude subscription")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Cancel") { dismiss() }
                }
                ToolbarItem(placement: .confirmationAction) {
                    ActButton { try await save() } label: { Text("Save").bold() }
                        .disabled(token.trimmed.isEmpty)
                }
            }
        }
        .interactiveDismissDisabled(!token.isEmpty)
        .onAppear { focused = true }
    }

    private func save() async throws {
        let p = try await app.api.setSubscription(token: token)
        withMotion(Motion.smooth) { data.provider.value = p }
        app.show("Saved", kind: .success)
        dismiss()
        await data.loadPlan(app)
    }
}
