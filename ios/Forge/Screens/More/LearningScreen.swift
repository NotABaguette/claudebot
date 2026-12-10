import SwiftUI
import ForgeCore

/// What the bots learned and what waits for your decision (the web app's /learning): memories and skill changes,
/// where they came from, and Keep it / Reject, Undo / Forget.
struct LearningScreen: View {
    @Environment(AppModel.self) private var app
    @State private var filter: LearningFilter = .pending
    @State private var waiting = Remote<[LearningEntry]>()
    @State private var everything = Remote<[LearningEntry]>()
    /// The entry whose text and files are shown.
    @State private var open: String?

    private var remote: Remote<[LearningEntry]> { filter == .pending ? waiting : everything }

    var body: some View {
        List {
            Section {
                Picker("Show", selection: $filter) {
                    ForEach(LearningFilter.allCases) { (f: LearningFilter) in
                        Text(f.label).tag(f)
                    }
                }
                .pickerStyle(.segmented)
                .labelsHidden()
                .listRowBackground(Color.clear)
                .listRowInsets(EdgeInsets(top: 4, leading: 0, bottom: 4, trailing: 0))
            }
            rows
        }
        .navigationTitle("Learning")
        .task(id: LearningLoadKey(filter: filter, stamp: app.stamp(.learning))) { await load() }
        .refreshable { await load() }
    }

    @ViewBuilder private var rows: some View {
        if let list = remote.value {
            if list.isEmpty {
                emptyState
            } else {
                ForEach(list) { (entry: LearningEntry) in
                    Section {
                        LearningCard(entry: entry, isOpen: open == entry.id) {
                            open = open == entry.id ? nil : entry.id
                        }
                    }
                }
            }
        } else if let error = remote.error {
            ContentUnavailableView("Couldn't load this", systemImage: "exclamationmark.triangle", description: Text(error))
                .listRowBackground(Color.clear)
        } else {
            ProgressView()
                .frame(maxWidth: .infinity, minHeight: 160)
                .listRowBackground(Color.clear)
        }
    }

    private var emptyState: some View {
        Group {
            if filter == .pending {
                EmptyState(icon: "brain", title: "Nothing to review",
                           text: "When a bot wants to keep a memory or a new skill and asks first, it shows up here.")
            } else {
                EmptyState(icon: "brain", title: "Nothing learned yet",
                           text: "Bots learn from conversations, your ratings and edits, and run results.")
            }
        }
        .listRowBackground(Color.clear)
    }

    private func load() async {
        let status = filter.status
        let target = remote
        await target.load(app) { try await app.api.learningEntries(status: status) }
    }
}

/// Waiting for you, or everything.
private enum LearningFilter: String, CaseIterable, Identifiable, Hashable {
    case pending, all
    var id: String { rawValue }
    var label: String { self == .pending ? "Waiting for you" : "Everything" }
    var status: String? { self == .pending ? "pending" : nil }
}

private struct LearningLoadKey: Equatable {
    let filter: LearningFilter
    let stamp: Int
}

/// One entry: who learned what, from where, why, what comes with it, and what you can do about it.
private struct LearningCard: View {
    @Environment(AppModel.self) private var app
    let entry: LearningEntry
    let isOpen: Bool
    let toggle: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            header
            Text(entry.byline(botName: app.bot(entry.botId)?.name))
                .font(.footnote)
                .foregroundStyle(.secondary)
            if let reason = entry.reason, !reason.isEmpty {
                Text(reason).font(.subheadline)
            }
            if !entry.files.isEmpty {
                comesWith
            }
            if isOpen {
                expanded
            }
            if entry.hasContent || entry.isPending || entry.isApplied {
                actions
            }
        }
        .padding(.vertical, 4)
    }

    private var header: some View {
        HStack(spacing: 8) {
            if let bot = app.bot(entry.botId) {
                Avatar(bot: bot, size: .sm)
            } else {
                LearningGlyph(systemName: entry.isSkill ? "sparkles" : "brain")
            }
            Text(verbatim: entry.path)
                .font(.subheadline.monospaced().bold())
                .lineLimit(1)
                .frame(maxWidth: .infinity, alignment: .leading)
            Pill(entry.kindLabel)
            StatusPill(status: entry.status)
        }
    }

    /// "Comes with: scripts/run.sh · adds the tool deploy".
    private var comesWith: some View {
        let files: Text = Text(verbatim: entry.files.joined(separator: ", ")).font(.footnote.monospaced())
        return (Text("Comes with: ") + files + Text(verbatim: entry.toolsNote))
            .font(.footnote)
            .foregroundStyle(.secondary)
    }

    @ViewBuilder private var expanded: some View {
        if let content = entry.content, !content.isEmpty {
            SkillCodeBlock(text: content)
        }
        ForEach(entry.folder) { (file: LearningFile) in
            VStack(alignment: .leading, spacing: 4) {
                Text(verbatim: file.name).font(.caption.monospaced().bold())
                SkillCodeBlock(text: file.text)
            }
        }
    }

    private var actions: some View {
        HStack(spacing: 8) {
            if entry.hasContent {
                Button {
                    toggle()
                } label: {
                    Text(isOpen ? "Hide" : "Show")
                }
                .buttonStyle(.borderless)
            }
            Spacer(minLength: 0)
            if entry.isPending {
                ActButton("Reject") { try await decide(.reject) }
                    .buttonStyle(.bordered)
                ActButton("Keep it") { try await decide(.approve) }
                    .buttonStyle(.borderedProminent)
            } else if entry.isApplied {
                ActButton("Undo") { try await decide(.undo) }
                    .buttonStyle(.bordered)
                ActButton("Forget", role: .destructive, confirm: "Forget this for good?", confirmLabel: "Forget") {
                    try await decide(.forget)
                }
                .buttonStyle(.bordered)
            }
        }
        .controlSize(.small)
    }

    private func decide(_ decision: LearningDecision) async throws {
        try await app.api.decideLearning(id: entry.id, decision)
        // a kept, undone or forgotten skill changes the library too
        app.touch(.learning, .skills)
    }
}
