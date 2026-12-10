import SwiftUI
import ForgeCore

/// What the bots learned and what waits for your decision (the web app's /learning): memories and skill changes,
/// where they came from, and Reject / Keep it, Undo / Forget. Entries swipe (Keep from the leading edge, Reject from
/// the trailing) and long-press; a decided entry leaves "Waiting for you" with a slide.
struct LearningScreen: View {
    @Environment(AppModel.self) private var app
    @Environment(\.dynamicTypeSize) private var typeSize
    @State private var filter: LearningFilter = .pending
    @State private var waiting = Remote<[LearningEntry]>()
    @State private var everything = Remote<[LearningEntry]>()
    /// The entry whose text and files are shown.
    @State private var open: String?
    @State private var forgetting: LearningEntry?

    private var remote: Remote<[LearningEntry]> { filter == .pending ? waiting : everything }

    var body: some View {
        List {
            rows
        }
        .navigationTitle("Learning")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .principal) { filterPicker }
        }
        .motion(Motion.smooth, value: remote.value?.map(\.id))
        .task(id: LearningLoadKey(filter: filter, stamp: app.stamp(.learning))) { await load() }
        .refreshable { await load() }
        .confirmDestructive(item: $forgetting, title: { _ in "Forget this for good?" }, actionLabel: "Forget",
                            message: { $0.path }) { entry in
            Task { await app.perform { try await decide(entry, .forget) } }
        }
    }

    @ViewBuilder private var filterPicker: some View {
        let picker = Picker("Show", selection: $filter) {
            ForEach(LearningFilter.allCases) { (f: LearningFilter) in
                Text(f.label).tag(f)
            }
        }
        if typeSize.isAccessibilitySize {
            picker.pickerStyle(.menu).tint(Color.emberText)
        } else {
            picker.pickerStyle(.segmented).fixedSize()
        }
    }

    @ViewBuilder private var rows: some View {
        if let list = remote.value {
            if list.isEmpty {
                emptyState
            } else {
                ForEach(list) { (entry: LearningEntry) in
                    Section {
                        card(entry)
                    }
                }
            }
        } else if let error = remote.error {
            LoadErrorView(message: error, retrying: remote.loading) { await load() }
                .listRowBackground(Color.clear)
        } else {
            ForEach(0..<3, id: \.self) { i in
                Section {
                    LearningCard(entry: LearningEntry(id: "p\(i)", path: "memory/notes-about-the-work.md",
                                                     reason: "Why the bot wants to keep this, in a line or two."),
                                 isOpen: false, toggle: {}, decide: { _ in })
                        .skeleton()
                }
            }
        }
    }

    private func card(_ entry: LearningEntry) -> some View {
        LearningCard(entry: entry, isOpen: open == entry.id) {
            withMotion(Motion.snappy) { open = open == entry.id ? nil : entry.id }
        } decide: { decision in
            if decision == .forget {
                forgetting = entry
            } else {
                try await decide(entry, decision)
            }
        }
        .swipeActions(edge: .leading, allowsFullSwipe: true) {
            if entry.isPending {
                Button { act(entry, .approve) } label: { Label("Keep it", systemImage: "checkmark") }
                    .tint(Color.ok)
            } else if entry.isApplied {
                Button { act(entry, .undo) } label: { Label("Undo", systemImage: "arrow.uturn.backward") }
                    .tint(.gray)
            }
        }
        .swipeActions(edge: .trailing, allowsFullSwipe: entry.isPending) {
            if entry.isPending {
                Button { act(entry, .reject) } label: { Label("Reject", systemImage: "xmark") }
                    .tint(Color.bad)
            } else if entry.isApplied {
                Button { forgetting = entry } label: { Label("Forget", systemImage: "trash") }
                    .tint(.red)
            }
        }
        .contextMenu {
            if entry.hasContent {
                Button {
                    withMotion(Motion.snappy) { open = open == entry.id ? nil : entry.id }
                } label: {
                    Label(open == entry.id ? "Hide what it says" : "Show what it says", systemImage: "doc.text")
                }
            }
            if entry.isPending {
                Button { act(entry, .approve) } label: { Label("Keep it", systemImage: "checkmark") }
                Button { act(entry, .reject) } label: { Label("Reject", systemImage: "xmark") }
            } else if entry.isApplied {
                Button { act(entry, .undo) } label: { Label("Undo", systemImage: "arrow.uturn.backward") }
                Button(role: .destructive) { forgetting = entry } label: { Label("Forget", systemImage: "trash") }
            }
        }
    }

    private var emptyState: some View {
        Group {
            if filter == .pending {
                EmptyState(icon: "checkmark.circle", title: "Nothing to review",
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

    private func act(_ entry: LearningEntry, _ decision: LearningDecision) {
        Task { await app.perform { try await decide(entry, decision) } }
    }

    /// Decides on the server. In "Waiting for you" the entry leaves at once; everywhere the lists reload.
    private func decide(_ entry: LearningEntry, _ decision: LearningDecision) async throws {
        try await app.api.decideLearning(id: entry.id, decision)
        withMotion(Motion.smooth) {
            waiting.value?.removeAll { $0.id == entry.id }
            if decision == .forget { everything.value?.removeAll { $0.id == entry.id } }
        }
        app.show(decision.done, kind: .success)
        // a kept, undone or forgotten skill changes the library too
        app.touch(.learning, .skills)
    }
}

private extension LearningDecision {
    /// The toast after deciding.
    var done: String {
        switch self {
        case .approve: "Kept"
        case .reject: "Rejected"
        case .undo: "Undone"
        case .forget: "Forgotten"
        }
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
    @Environment(\.dynamicTypeSize) private var typeSize
    let entry: LearningEntry
    let isOpen: Bool
    let toggle: () -> Void
    let decide: (LearningDecision) async throws -> Void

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
                    .transition(.opacity.combined(with: .scale(scale: 0.98, anchor: .top)))
            }
            if entry.hasContent || entry.isPending || entry.isApplied {
                actions
            }
        }
        .padding(.vertical, Space.xs)
    }

    private var header: some View {
        let ax = typeSize.isAccessibilitySize
        let layout = ax ? AnyLayout(VStackLayout(alignment: .leading, spacing: Space.xs)) : AnyLayout(HStackLayout(spacing: Space.s))
        return layout {
            HStack(spacing: Space.s) {
                if let bot = app.bot(entry.botId) {
                    Avatar(bot: bot, size: .sm)
                } else {
                    LearningGlyph(systemName: entry.isSkill ? "sparkles" : "brain")
                }
                Text(verbatim: entry.path)
                    .font(.subheadline.monospaced().bold())
                    .lineLimit(ax ? 3 : 1)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .accessibilityAddTraits(.isHeader)
            }
            HStack(spacing: Space.xs) {
                Pill(entry.kindLabel)
                StatusPill(status: entry.status)
            }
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
        VStack(alignment: .leading, spacing: Space.s) {
            if let content = entry.content, !content.isEmpty {
                SkillCodeBlock(text: content)
            }
            ForEach(entry.folder) { (file: LearningFile) in
                VStack(alignment: .leading, spacing: Space.xs) {
                    Text(verbatim: file.name).font(.caption.monospaced().bold())
                    SkillCodeBlock(text: file.text)
                }
            }
        }
    }

    /// Show on the left; the decision on the right with the primary last (Reject, Keep it).
    private var actions: some View {
        HStack(spacing: Space.s) {
            if entry.hasContent {
                Button(action: toggle) {
                    Label(isOpen ? "Hide" : "Show", systemImage: "chevron.down")
                        .labelStyle(TrailingIconLabel(rotated: isOpen))
                        .hitTarget()
                }
                .buttonStyle(.borderless)
                .tint(Color.emberText)
                .accessibilityLabel(isOpen ? "Hide what it says" : "Show what it says")
            }
            Spacer(minLength: 0)
            if entry.isPending {
                ActButton("Reject") { try await decide(.reject) }
                    .buttonStyle(.bordered)
                ActButton("Keep it") { try await decide(.approve) }
                    .emberProminent()
            } else if entry.isApplied {
                ActButton("Undo") { try await decide(.undo) }
                    .buttonStyle(.bordered)
                Button(role: .destructive) {
                    Task { try? await decide(.forget) }
                } label: {
                    Text("Forget")
                }
                .buttonStyle(.bordered)
            }
        }
        .controlSize(.regular)
    }
}

/// "Show ⌄": the chevron after the text, turning when open.
private struct TrailingIconLabel: LabelStyle {
    let rotated: Bool

    func makeBody(configuration: Configuration) -> some View {
        HStack(spacing: Space.xs) {
            configuration.title
            configuration.icon
                .imageScale(.small)
                .rotationEffect(.degrees(rotated ? 180 : 0))
        }
    }
}
