import SwiftUI
import ForgeCore

struct SettingsView: View {
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    @State private var health: Health?
    @State private var checking = false
    @State private var confirmUnpair = false
    @State private var apiKey = ""
    @State private var savingKey = false

    var body: some View {
        Form {
            Section("Your server") {
                LabeledContent("Address", value: model.config?.baseURL.host ?? "Not connected")
                if let health {
                    LabeledContent("Claude API key", value: health.apiKey ? "✅" : "❌ missing")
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
                SecureField(health?.apiKey == true ? "Replace key (sk-ant-…)" : "sk-ant-…", text: $apiKey)
                    .textInputAutocapitalization(.never).autocorrectionDisabled()
                Button {
                    Task { await saveKey() }
                } label: {
                    HStack { Text("Save key to server"); Spacer(); if savingKey { ProgressView() } }
                }
                .disabled(savingKey || !apiKey.trimmingCharacters(in: .whitespaces).hasPrefix("sk-ant-"))
            } header: {
                Text("Claude API key")
            } footer: {
                Text("Get a key at console.anthropic.com. It's checked with Claude and stored only on your server, never on this phone or in the team machines.")
            }
            Section {
                Button("Enable notifications") { PushRegistration.request() }
            } footer: {
                Text("Get a push when a background run finishes or a bot needs your approval.")
            }
            Section("How billing works") {
                Text("Everything runs on your server: chats, memory, skills, routines and the team machines. The only thing that leaves it is the call to Claude, made with your API key and billed per token by Anthropic (Fast is cheapest, Deep costs the most). Background runs stop at their budget. A Claude Pro/Max subscription doesn't cover API usage.")
                    .font(.callout).foregroundStyle(.secondary)
            }
            Section {
                Button("Unpair this phone", role: .destructive) { confirmUnpair = true }
            }
        }
        .navigationTitle("Settings")
        .toolbar { ToolbarItem(placement: .confirmationAction) { Button("Done") { dismiss() } } }
        .task { await check() }
        .confirmationDialog("Unpair?", isPresented: $confirmUnpair) {
            Button("Unpair", role: .destructive) { model.unpair(); dismiss() }
        } message: {
            Text("Your chats stay on this phone. You'll need the pairing link to reconnect.")
        }
    }

    private func saveKey() async {
        savingKey = true
        defer { savingKey = false }
        do {
            try await model.setApiKey(apiKey)
            apiKey = ""
            model.banner = "Key saved. Your bots are ready."
            await check()
        } catch { model.show(error) }
    }

    private func check() async {
        guard let client = model.client else { return }
        checking = true
        defer { checking = false }
        do { health = try await client.health() } catch { model.show(error) }
    }
}
