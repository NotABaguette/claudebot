import SwiftUI
import ForgeCore

struct SettingsView: View {
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    @State private var health: Health?
    @State private var checking = false
    @State private var confirmUnpair = false

    var body: some View {
        Form {
            Section("Your server") {
                LabeledContent("Address", value: model.config?.baseURL.host ?? "Not connected")
                if let health {
                    LabeledContent("Model API key", value: health.apiKey ? "✅" : "❌ missing")
                    if let p = health.provider {
                        LabeledContent("Models") { Text(p.summary).multilineTextAlignment(.trailing) }
                    }
                    if health.halted == true {
                        LabeledContent("Background work", value: "⛔️ stopped")
                    }
                    LabeledContent("Push notifications", value: health.push ? "✅" : "⚠️ not set")
                    LabeledContent("Team machines") {
                        Text(health.machineSummary).multilineTextAlignment(.trailing)
                    }
                }
                Button {
                    Task { await check() }
                } label: {
                    HStack { Text("Check connection"); Spacer(); if checking { ProgressView() } }
                }
                Button("Re-sync bots and chats") { Task { await model.syncAll(); model.banner = "Synced." } }
            }
            Section {
                NavigationLink {
                    ProviderSettingsView()
                } label: {
                    LabeledContent("Model provider", value: health?.provider.map { $0.kind == .anthropic && $0.host == "api.anthropic.com" ? "Claude" : $0.host } ?? "Claude")
                }
            } footer: {
                Text(health?.apiKey == false
                     ? "Add an API key so your bots can answer: Anthropic's, or any OpenAI-compatible provider's."
                     : "Claude by default, or any Anthropic- or OpenAI-compatible endpoint.")
            }
            SubscriptionSection(isSet: health?.subscription == true) { await check() }
            SafetySection(halted: health?.halted == true) { await check() }
            Section {
                Button("Enable notifications") { PushRegistration.request() }
            } footer: {
                Text("Get a push when a background run finishes or a bot needs your approval.")
            }
            Section("How billing works") {
                Text("Everything runs on your server: chats, memory, skills, routines and the team machines. The only thing that leaves it is the call to the model provider, made with your API key and billed per token (Fast is cheapest, Deep costs the most). Background runs stop at their budget. With a Claude subscription set, Claude Code on the team machines uses your plan's limits instead; the chat still uses the API key.")
                    .font(.callout).foregroundStyle(.secondary)
            }
            Section {
                Button("Unpair this phone", role: .destructive) { confirmUnpair = true }
            }
        }
        .navigationTitle("Settings")
        .toolbar { ToolbarItem(placement: .confirmationAction) { Button("Done") { dismiss() } } }
        .onAppear { Task { await check() } } // also refreshes after the provider screen
        .confirmationDialog("Unpair?", isPresented: $confirmUnpair) {
            Button("Unpair", role: .destructive) { model.unpair(); dismiss() }
        } message: {
            Text("Your chats stay on this phone. You'll need the pairing link to reconnect.")
        }
    }

    private func check() async {
        guard let client = model.client else { return }
        checking = true
        defer { checking = false }
        do { health = try await client.health() } catch { model.show(error) }
    }
}
