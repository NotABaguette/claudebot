import SwiftUI
import ForgeCore

/// Skills (the web app's /skills): how the teams get better (practice settings, one row away), problems the bots ran
/// into, the library of skills (searchable; each opens its own page), and the repositories some were installed from.
/// Rows swipe and long-press for their actions.
struct SkillsScreen: View {
    @Environment(AppModel.self) private var app
    @State private var skills = Remote<[SkillSummary]>()
    @State private var packs = Remote<[SkillPack]>()
    @State private var problems = Remote<[SkillProblem]>()
    @State private var improve = Remote<SkillImproveSettings>()
    @State private var installing = false
    @State private var query = ""
    @State private var removingPack: SkillPack?
    @State private var removingSkill: SkillSummary?
    @State private var removed = 0

    private var library: [SkillSummary]? {
        guard let list = skills.value else { return nil }
        let q = query.trimmed.lowercased()
        guard !q.isEmpty else { return list }
        return list.filter { $0.name.lowercased().contains(q) || $0.description.lowercased().contains(q) }
    }

    private var searching: Bool { !query.trimmed.isEmpty }

    var body: some View {
        List {
            if !searching {
                Section {
                    NavigationLink {
                        SkillPracticeScreen(improve: improve)
                    } label: {
                        LabeledContent("Practice settings") {
                            if let mode = improve.value?.mode {
                                Text(mode.label).contentTransition(.opacity)
                            }
                        }
                    }
                } footer: {
                    Text("What happens overnight, what a session may spend, and what bots may change without asking.")
                }
                if let open = problems.value, !open.isEmpty {
                    problemsSection(open)
                }
            }
            librarySection
            if !searching, let installed = packs.value, !installed.isEmpty {
                packsSection(installed)
            }
        }
        .navigationTitle("Skills")
        .searchable(text: $query, prompt: "Find a skill")
        .scrollDismissesKeyboard(.interactively)
        .motion(Motion.smooth, value: library?.map(\.id))
        .motion(Motion.smooth, value: problems.value?.map(\.id))
        .motion(Motion.smooth, value: packs.value?.map(\.id))
        .toolbar {
            ToolbarItem(placement: .primaryAction) {
                Button {
                    installing = true
                } label: {
                    Image(systemName: "plus")
                }
                .accessibilityLabel("Install skills")
            }
        }
        .sheet(isPresented: $installing) {
            SkillInstallSheet().environment(app)
        }
        .confirmDestructive(item: $removingPack, title: { $0.removeQuestion }, actionLabel: "Remove") { pack in
            Task {
                if await app.perform({ try await app.api.removeSkillPack(id: pack.id) }) { removed += 1 }
                app.touch(.skills)
            }
        }
        .confirmDestructive(item: $removingSkill, title: { $0.removeQuestion }, actionLabel: "Remove") { skill in
            Task {
                if await app.perform({ try await app.api.removeSkill(name: skill.name) }) { removed += 1 }
                app.touch(.skills)
            }
        }
        .sensoryFeedback(.destructive, trigger: removed)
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
                SkillProblemRow(problem: p)
                    .swipeActions(edge: .leading, allowsFullSwipe: true) {
                        Button { dismiss(p) } label: { Label("Done", systemImage: "checkmark") }
                            .tint(Color.ok)
                    }
                    .contextMenu {
                        Button { dismiss(p) } label: { Label("Done", systemImage: "checkmark") }
                        if let details = p.details, !details.isEmpty {
                            Button { Clipboard.copy(details, app) } label: { Label("Copy details", systemImage: "doc.on.doc") }
                        }
                    }
            }
        } header: {
            Text("Problems bots ran into")
        } footer: {
            Text("Swipe one away once it's handled.")
        }
    }

    private var librarySection: some View {
        Section("Library") {
            libraryRows
        }
    }

    @ViewBuilder private var libraryRows: some View {
        if let list = library {
            if list.isEmpty {
                if searching {
                    ContentUnavailableView.search(text: query)
                } else {
                    EmptyState(icon: "sparkles", title: "No skills yet",
                               text: "Bots write skills as they work, and you can install ready-made ones from a GitHub repository.") {
                        Button("Install skills") { installing = true }.buttonStyle(.forgePrimary)
                    }
                }
            } else {
                ForEach(list) { (s: SkillSummary) in
                    NavigationLink {
                        SkillDetailScreen(skill: s, packName: packName(s.packId))
                    } label: {
                        SkillRow(skill: s, packName: packName(s.packId))
                    }
                    .swipeActions(edge: .trailing) {
                        if s.isLearned {
                            Button { removingSkill = s } label: { Label("Remove", systemImage: "trash") }
                                .tint(.red)
                        }
                    }
                    .contextMenu {
                        Button { Clipboard.copy(s.name, app) } label: { Label("Copy name", systemImage: "doc.on.doc") }
                        if s.isLearned {
                            Button(role: .destructive) { removingSkill = s } label: { Label("Remove", systemImage: "trash") }
                        }
                    }
                }
            }
        } else if let error = skills.error {
            InlineErrorRow(message: error) { await loadSkills() }
        } else {
            ForEach(0..<4, id: \.self) { i in
                SkillRow(skill: SkillSummary(name: "skill-name-\(i)", description: "What this skill does, in a sentence or so."),
                         packName: nil)
                    .skeleton()
            }
        }
    }

    private func packsSection(_ list: [SkillPack]) -> some View {
        Section {
            ForEach(list) { (p: SkillPack) in
                SkillPackRow(pack: p)
                    .swipeActions(edge: .leading, allowsFullSwipe: true) {
                        Button { update(p) } label: { Label("Update", systemImage: "arrow.clockwise") }
                            .tint(.blue)
                    }
                    .swipeActions(edge: .trailing) {
                        Button { removingPack = p } label: { Label("Remove", systemImage: "trash") }
                            .tint(.red)
                    }
                    .contextMenu {
                        Button { update(p) } label: { Label("Update", systemImage: "arrow.clockwise") }
                        Button(role: .destructive) { removingPack = p } label: { Label("Remove", systemImage: "trash") }
                    }
            }
        } header: {
            Text("Installed from")
        } footer: {
            Text("Swipe right to update a repository's skills, left to remove them.")
        }
    }

    private func packName(_ id: String?) -> String? {
        guard let id else { return nil }
        return packs.value?.first(where: { $0.id == id })?.name
    }

    // MARK: actions

    private func dismiss(_ p: SkillProblem) {
        Task {
            let ok = await app.perform { try await app.api.setSkillProblem(id: p.id, status: "dismissed") }
            if ok { withMotion(Motion.smooth) { problems.value?.removeAll { $0.id == p.id } } }
        }
    }

    private func update(_ p: SkillPack) {
        Task {
            let ok = await app.perform { try await app.api.updateSkillPack(id: p.id) }
            if ok {
                app.touch(.skills)
                app.show("\(p.name) is up to date", kind: .success)
            }
        }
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

// MARK: - Practice settings

/// The practice settings on their own page.
private struct SkillPracticeScreen: View {
    let improve: Remote<SkillImproveSettings>

    var body: some View {
        RemoteContent(improve, placeholder: { Form { Section { Text("Overnight"); Text("Most a session may spend") } } }) { _ in
            Form {
                SkillPracticeSection(improve: improve)
            }
            .scrollDismissesKeyboard(.interactively)
        }
        .navigationTitle("Practice settings")
        .navigationBarTitleDisplayMode(.inline)
    }
}

// MARK: - A skill

/// One skill in the library: its name, where it came from, what it does and how it did.
private struct SkillRow: View {
    let skill: SkillSummary
    let packName: String?

    var body: some View {
        VStack(alignment: .leading, spacing: Space.xs) {
            Text(verbatim: skill.name)
                .font(.subheadline.monospaced().bold())
                .lineLimit(2)
            SkillPills(skill: skill)
            if !skill.description.isEmpty {
                Text(skill.description).font(.subheadline).lineLimit(3)
            }
            Text(skill.statsLine(packName: packName))
                .font(.footnote)
                .monospacedDigit()
                .foregroundStyle(.secondary)
        }
        .padding(.vertical, Space.xxs)
        .accessibilityElement(children: .combine)
    }
}

/// Where a skill came from, and whether it has scripts or tools.
private struct SkillPills: View {
    let skill: SkillSummary

    var body: some View {
        FlowLayout(spacing: 6, lineSpacing: 6) {
            Pill(skill.originLabel)
            if skill.hasScripts { Pill("Scripts") }
            if skill.hasServer { Pill("Tools", tone: .ok) }
        }
    }
}

/// A skill's page: what it is, then its files one at a time (a menu picks the file) as they are.
private struct SkillDetailScreen: View {
    @Environment(AppModel.self) private var app
    @Environment(\.dismiss) private var dismiss
    let skill: SkillSummary
    let packName: String?
    @State private var file = "SKILL.md"
    @State private var doc = Remote<SkillDocument>()
    @State private var removing = false
    @State private var removed = 0

    var body: some View {
        List {
            Section {
                VStack(alignment: .leading, spacing: Space.s) {
                    SkillPills(skill: skill)
                    if !skill.description.isEmpty {
                        Text(skill.description).font(.body)
                    }
                    Text(skill.statsLine(packName: packName))
                        .font(.footnote)
                        .monospacedDigit()
                        .foregroundStyle(.secondary)
                }
                .padding(.vertical, Space.xs)
            }
            Section {
                fileBody
                    .listRowInsets(EdgeInsets(top: Space.s, leading: Space.s, bottom: Space.s, trailing: Space.s))
            } header: {
                Text(verbatim: file).textCase(nil).font(.footnote.monospaced())
            }
        }
        .navigationTitle(skill.name)
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            if skill.fileTabs.count > 1 {
                ToolbarItem(placement: .primaryAction) {
                    Menu {
                        Picker("File", selection: $file) {
                            ForEach(skill.fileTabs, id: \.self) { (f: String) in
                                Text(verbatim: f).tag(f)
                            }
                        }
                    } label: {
                        Label("Files", systemImage: "doc.on.doc")
                    }
                    .accessibilityLabel("Show another file")
                }
            }
            if skill.isLearned {
                ToolbarItem(placement: .bottomBar) {
                    Button("Remove skill", role: .destructive) { removing = true }
                        .tint(Color.bad)
                }
            }
        }
        .confirmDestructive(skill.removeQuestion, isPresented: $removing, actionLabel: "Remove") { remove() }
        .sensoryFeedback(.destructive, trigger: removed)
        .task(id: file) { await loadFile() }
    }

    @ViewBuilder private var fileBody: some View {
        if let d = doc.value {
            SkillCodeBlock(text: d.content)
                .transition(.opacity)
        } else if let error = doc.error {
            InlineErrorRow(message: error) { await loadFile() }
        } else {
            SkillCodeBlock(text: String(repeating: "A line of the file as it is written\n", count: 8))
                .skeleton()
        }
    }

    private func loadFile() async {
        let name = skill.name
        let f = file
        // another file: a skeleton, not the last file's text, until it's here
        doc.value = nil
        doc.error = nil
        await doc.load(app) { try await app.api.skillDocument(name: name, file: f) }
    }

    private func remove() {
        Task {
            let ok = await app.perform { try await app.api.removeSkill(name: skill.name) }
            if ok {
                removed += 1
                app.touch(.skills)
                dismiss()
            }
        }
    }
}

// MARK: - A pack

/// A repository skills were installed from: which ones, when, the tool servers it mentions. Update and Remove are
/// on swipe and long-press.
private struct SkillPackRow: View {
    let pack: SkillPack

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            VStack(alignment: .leading, spacing: 3) {
                Text(pack.name).font(.body.weight(.semibold))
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
        }
        .padding(.vertical, Space.xs)
    }
}

// MARK: - A problem

/// Something a bot couldn't get past while it worked. Swiping "Done" puts it away.
private struct SkillProblemRow: View {
    @Environment(AppModel.self) private var app
    let problem: SkillProblem

    var body: some View {
        VStack(alignment: .leading, spacing: Space.s) {
            VStack(alignment: .leading, spacing: 3) {
                Text(problem.what).font(.subheadline.bold())
                Text(problem.byline(chatTitle: app.chat(problem.chatId)?.title))
                    .font(.footnote)
                    .foregroundStyle(.secondary)
            }
            if let details = problem.details, !details.isEmpty {
                SkillCodeBlock(text: details)
            }
        }
        .padding(.vertical, Space.xs)
    }
}
