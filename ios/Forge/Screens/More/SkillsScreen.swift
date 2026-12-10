import SwiftUI
import ForgeCore

/// Skills (the web app's /skills): how the teams get better (practice sessions, the nightly review), problems the
/// bots ran into, the library of skills, and the repositories some of them were installed from.
struct SkillsScreen: View {
    @Environment(AppModel.self) private var app
    @State private var skills = Remote<[SkillSummary]>()
    @State private var packs = Remote<[SkillPack]>()
    @State private var problems = Remote<[SkillProblem]>()
    @State private var improve = Remote<SkillImproveSettings>()
    @State private var installing = false

    var body: some View {
        List {
            if improve.value != nil {
                SkillPracticeSection(improve: improve)
            }
            if let open = problems.value, !open.isEmpty {
                problemsSection(open)
            }
            librarySection
            if let installed = packs.value, !installed.isEmpty {
                packsSection(installed)
            }
        }
        .navigationTitle("Skills")
        .scrollDismissesKeyboard(.interactively)
        .toolbar {
            ToolbarItem(placement: .primaryAction) {
                Button {
                    installing = true
                } label: {
                    Label("Install", systemImage: "arrow.down.circle").labelStyle(.titleAndIcon)
                }
            }
        }
        .sheet(isPresented: $installing) {
            SkillInstallSheet().environment(app)
        }
        .task(id: app.stamp(.skills)) { await loadImprove() }
        .task(id: app.stamp(.skills)) { await loadProblems() }
        .task(id: app.stamp(.skills)) { await loadSkills() }
        .task(id: app.stamp(.skills)) { await loadPacks() }
        .refreshable { await loadAll() }
    }

    // MARK: sections

    private func problemsSection(_ list: [SkillProblem]) -> some View {
        Section {
            ForEach(list) { (p: SkillProblem) in
                SkillProblemRow(problem: p) { await loadProblems() }
            }
        } header: {
            Label("Problems bots ran into", systemImage: "exclamationmark.triangle")
        }
    }

    private var librarySection: some View {
        Section {
            libraryRows
        } header: {
            Label("Library", systemImage: "sparkles")
        }
    }

    @ViewBuilder private var libraryRows: some View {
        if let list = skills.value {
            if list.isEmpty {
                EmptyState(icon: "sparkles", title: "No skills yet",
                           text: "Bots write skills as they work, and you can install ready-made ones from a GitHub repository.")
            } else {
                ForEach(list) { (s: SkillSummary) in
                    SkillRow(skill: s, packName: packName(s.packId))
                }
            }
        } else if let error = skills.error {
            Text(error).font(.footnote).foregroundStyle(Color.bad)
        } else {
            ProgressView().frame(maxWidth: .infinity, minHeight: 80)
        }
    }

    private func packsSection(_ list: [SkillPack]) -> some View {
        Section {
            ForEach(list) { (p: SkillPack) in
                SkillPackRow(pack: p)
            }
        } header: {
            Label("Installed from", systemImage: "shippingbox")
        }
    }

    private func packName(_ id: String?) -> String? {
        guard let id else { return nil }
        return packs.value?.first(where: { $0.id == id })?.name
    }

    // MARK: loading

    private func loadImprove() async { await improve.load(app) { try await app.api.skillImprove() } }
    private func loadProblems() async { await problems.load(app) { try await app.api.skillProblems(status: "open") } }
    private func loadSkills() async { await skills.load(app) { try await app.api.skillLibrary() } }
    private func loadPacks() async { await packs.load(app) { try await app.api.skillPacks() } }

    private func loadAll() async {
        await loadImprove()
        await loadProblems()
        await loadSkills()
        await loadPacks()
    }
}

// MARK: - A skill

/// One skill: its name, where it came from, what it does and how it did; open it to read its files.
private struct SkillRow: View {
    @Environment(AppModel.self) private var app
    let skill: SkillSummary
    let packName: String?
    @State private var open = false
    @State private var file = "SKILL.md"
    @State private var doc = Remote<SkillDocument>()

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Button {
                withAnimation(.snappy) { open.toggle() }
            } label: {
                summary
            }
            .buttonStyle(.plain)
            .accessibilityHint(Text(open ? "Hide" : "Show"))
            if open {
                details
            }
        }
        .padding(.vertical, 2)
    }

    private var summary: some View {
        HStack(alignment: .top, spacing: 8) {
            Image(systemName: open ? "chevron.down" : "chevron.right")
                .font(.footnote.weight(.semibold))
                .foregroundStyle(.secondary)
                .frame(width: 16)
                .padding(.top, 2)
            VStack(alignment: .leading, spacing: 4) {
                Text(verbatim: skill.name)
                    .font(.subheadline.monospaced().bold())
                    .lineLimit(2)
                pills
                if !skill.description.isEmpty {
                    Text(skill.description).font(.subheadline)
                }
                Text(skill.statsLine(packName: packName))
                    .font(.footnote)
                    .foregroundStyle(.secondary)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .contentShape(Rectangle())
    }

    private var pills: some View {
        HStack(spacing: 6) {
            Pill(skill.originLabel)
            if skill.hasScripts { Pill("Scripts") }
            if skill.hasServer { Pill("Tools", tint: .ok) }
        }
    }

    @ViewBuilder private var details: some View {
        if !skill.files.isEmpty {
            Picker("File", selection: $file) {
                ForEach(skill.fileTabs, id: \.self) { (f: String) in
                    Text(verbatim: f).tag(f)
                }
            }
            .pickerStyle(.menu)
        }
        fileBody
            .task(id: file) { await loadFile() }
        if skill.isLearned {
            HStack {
                Spacer(minLength: 0)
                ActButton("Remove", role: .destructive, confirm: skill.removeQuestion, confirmLabel: "Remove") {
                    try await app.api.removeSkill(name: skill.name)
                    app.touch(.skills)
                }
                .buttonStyle(.bordered)
                .controlSize(.small)
            }
        }
    }

    @ViewBuilder private var fileBody: some View {
        if let d = doc.value {
            SkillCodeBlock(text: d.content)
        } else if let error = doc.error {
            Text(error).font(.footnote).foregroundStyle(Color.bad)
        } else {
            ProgressView().frame(maxWidth: .infinity)
        }
    }

    private func loadFile() async {
        let name = skill.name
        let f = file
        // another file: a spinner, not the last file's text, until it's here
        doc.value = nil
        doc.error = nil
        await doc.load(app) { try await app.api.skillDocument(name: name, file: f) }
    }
}

// MARK: - A pack

/// A repository skills were installed from: which ones, when, the tool servers it mentions; update or remove it.
private struct SkillPackRow: View {
    @Environment(AppModel.self) private var app
    let pack: SkillPack

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            VStack(alignment: .leading, spacing: 3) {
                Text(pack.name).font(.body.bold())
                Text(pack.summary())
                    .font(.footnote)
                    .foregroundStyle(.secondary)
                if let note = pack.replacedNote {
                    Text(note).font(.footnote).foregroundStyle(.secondary)
                }
            }
            if !pack.servers.isEmpty {
                SkillServersBlock(servers: pack.servers)
            }
            buttons
        }
        .padding(.vertical, 4)
    }

    private var buttons: some View {
        HStack(spacing: 8) {
            ActButton {
                try await app.api.updateSkillPack(id: pack.id)
                app.touch(.skills)
                app.show("Up to date")
            } label: {
                Label("Update", systemImage: "arrow.clockwise")
            }
            .buttonStyle(.bordered)
            ActButton("Remove", role: .destructive, confirm: pack.removeQuestion, confirmLabel: "Remove") {
                try await app.api.removeSkillPack(id: pack.id)
                app.touch(.skills)
            }
            .buttonStyle(.bordered)
            Spacer(minLength: 0)
        }
        .controlSize(.small)
    }
}

// MARK: - A problem

/// Something a bot couldn't get past while it worked. "Done" puts it away.
private struct SkillProblemRow: View {
    @Environment(AppModel.self) private var app
    let problem: SkillProblem
    let reload: () async -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            VStack(alignment: .leading, spacing: 3) {
                Text(problem.what).font(.subheadline.bold())
                Text(problem.byline(chatTitle: app.chat(problem.chatId)?.title))
                    .font(.footnote)
                    .foregroundStyle(.secondary)
            }
            if let details = problem.details, !details.isEmpty {
                SkillCodeBlock(text: details)
            }
            HStack {
                Spacer(minLength: 0)
                ActButton("Done") {
                    try await app.api.setSkillProblem(id: problem.id, status: "dismissed")
                    await reload()
                }
                .buttonStyle(.bordered)
                .controlSize(.small)
            }
        }
        .padding(.vertical, 4)
    }
}
