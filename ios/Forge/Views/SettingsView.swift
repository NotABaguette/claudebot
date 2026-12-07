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
            Section("Backend") {
                LabeledContent("URL", value: model.config?.baseURL.host ?? "Not paired")
                if let health {
                    LabeledContent("Claude API key", value: health.apiKey ? "✅" : "❌ missing")
                    LabeledContent("Cloud webhooks", value: health.webhooks ? "✅" : "⚠️ not set")
                    LabeledContent("Push notifications", value: health.push ? "✅" : "⚠️ not set")
                }
                Button {
                    Task { await check() }
                } label: {
                    HStack { Text("Check connection"); Spacer(); if checking { ProgressView() } }
                }
                Button("Re-sync bots and chats") { Task { await model.syncAll(); model.banner = "Synced." } }
            }
            Section {
                Button("Enable notifications") { PushRegistration.request() }
            } footer: {
                Text("Get a push when a cloud run finishes or needs your approval.")
            }
            Section("How billing works") {
                Text("Forge uses your Anthropic API key on your own backend; usage is billed per token by Anthropic (Fast is cheapest, Deep costs the most). Cloud runs also bill runtime and stop at their budget. A Claude Pro/Max subscription doesn't cover API usage.")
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

    private func check() async {
        guard let client = model.client else { return }
        checking = true
        defer { checking = false }
        do { health = try await client.health() } catch { model.show(error) }
    }
}
