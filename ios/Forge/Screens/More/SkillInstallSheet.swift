import SwiftUI
import ForgeCore

/// Install skills from a GitHub repository: look inside first, then pick what to install (the web app's Install
/// dialog on the Skills screen).
struct SkillInstallSheet: View {
    @Environment(AppModel.self) private var app
    @Environment(\.dismiss) private var dismiss
    @State private var url = ""
    @State private var found: SkillPackPreview?
    @State private var picked: Set<String> = []

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    TextField(text: $url, prompt: Text(verbatim: "https://github.com/anthropics/skills")) {
                        Text("GitHub repository")
                    }
                    .font(.body.monospaced())
                    .keyboardType(.URL)
                    .textContentType(.URL)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                } header: {
                    Text("GitHub repository")
                } footer: {
                    Text(verbatim: "Any repository with skill folders (a folder with a SKILL.md). A link to one folder installs just that one.")
                }
                if let found {
                    foundSections(found)
                }
            }
            .navigationTitle("Install skills")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { toolbar }
            // a different address: look inside again
            .onChange(of: url) { found = nil }
        }
    }

    @ToolbarContentBuilder private var toolbar: some ToolbarContent {
        ToolbarItem(placement: .cancellationAction) {
            Button("Cancel") { dismiss() }
        }
        ToolbarItem(placement: .confirmationAction) {
            if let found {
                ActButton(picked.isEmpty ? "Install" : "Install \(picked.count)") { try await install(found) }
                    .disabled(picked.isEmpty)
            } else {
                ActButton("Look inside") { try await look() }
                    .disabled(url.trimmed.isEmpty)
            }
        }
    }

    // MARK: step 2: pick

    @ViewBuilder private func foundSections(_ preview: SkillPackPreview) -> some View {
        Section {
            ForEach(preview.skills) { (s: SkillPackSkill) in
                Button {
                    toggle(s.name)
                } label: {
                    pickRow(s)
                }
                .buttonStyle(.plain)
                .accessibilityAddTraits(picked.contains(s.name) ? .isSelected : [])
            }
        } header: {
            Text(preview.summary).textCase(nil)
        }
        if !preview.servers.isEmpty {
            Section {
                SkillServersBlock(servers: preview.servers)
            }
        }
    }

    private func pickRow(_ s: SkillPackSkill) -> some View {
        let on = picked.contains(s.name)
        return HStack(alignment: .top, spacing: 10) {
            Image(systemName: on ? "checkmark.circle.fill" : "circle")
                .imageScale(.large)
                .foregroundStyle(on ? Color.ember : Color.secondary)
            VStack(alignment: .leading, spacing: 2) {
                Text(verbatim: s.name).font(.subheadline.monospaced().bold())
                if !s.description.isEmpty {
                    Text(s.description).font(.footnote).foregroundStyle(.secondary)
                }
            }
            Spacer(minLength: 0)
        }
        .contentShape(Rectangle())
    }

    private func toggle(_ name: String) {
        if picked.contains(name) { picked.remove(name) } else { picked.insert(name) }
    }

    // MARK: requests

    /// Step 1: what is in the repository. Everything is ticked when there are 12 skills or fewer.
    private func look() async throws {
        let preview = try await app.api.previewSkillPack(url: url.trimmed)
        found = preview
        picked = preview.initiallyPicked
    }

    private func install(_ preview: SkillPackPreview) async throws {
        let names = preview.skills.map(\.name).filter { picked.contains($0) }
        let result = try await app.api.installSkillPack(url: preview.url, skills: names)
        app.show(result.toast)
        app.touch(.skills)
        dismiss()
    }
}
