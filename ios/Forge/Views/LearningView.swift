import SwiftUI
import UIKit
import ForgeCore

/// Everything the team learned: approve, undo or forget each memory and skill change.
struct LearningView: View {
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    @State private var rows: [LearningRow] = []
    @State private var loading = true
    @State private var filter = "all"

    var body: some View {
        let shown = rows.filter { filter == "all" || $0.status == filter }
        List {
            Picker("Show", selection: $filter) {
                Text("All").tag("all")
                Text("Waiting").tag("pending")
                Text("Applied").tag("applied")
            }
            .pickerStyle(.segmented)
            .listRowSeparator(.hidden)

            ForEach(shown) { row in
                LearningRowView(row: row, botName: model.bot(row.botId).map { "\($0.emoji) \($0.name)" }) { action in
                    await act(action, on: row)
                }
            }
        }
        .listStyle(.plain)
        .overlay {
            if loading && rows.isEmpty { ProgressView() }
            else if shown.isEmpty {
                ContentUnavailableView("Nothing here yet", systemImage: "brain", description: Text("When bots learn a preference, a lesson or a reusable skill, it shows up here."))
            }
        }
        .navigationTitle("Learning")
        .toolbar { ToolbarItem(placement: .confirmationAction) { Button("Done") { dismiss() } } }
        .task { await load() }
        .refreshable { await load() }
    }

    private func load() async {
        guard let client = model.client else { return }
        do {
            rows = try await client.learning()
            model.pendingLearning = rows.filter { $0.status == "pending" }.count
        } catch { model.show(error) }
        loading = false
    }

    private func act(_ action: String, on row: LearningRow) async {
        guard let client = model.client else { return }
        do {
            try await client.learningAction(id: row.id, action: action)
            Haptics.success()
            await load()
        } catch { model.show(error) }
    }
}

struct LearningRowView: View {
    let row: LearningRow
    let botName: String?
    let act: (String) async -> Void
    @State private var expanded = false
    @State private var confirmForget = false

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Image(systemName: row.kind == "skill" ? "hammer" : "brain")
                Text(title).font(.subheadline.bold())
                Spacer()
                StatusBadge(status: row.status)
            }
            if let reason = row.reason, !reason.isEmpty {
                Text(reason).font(.caption).foregroundStyle(.secondary)
            }
            if let content = row.content {
                Text(content)
                    .font(.caption.monospaced())
                    .lineLimit(expanded ? nil : 4)
                    .padding(8)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .background(Color(.secondarySystemBackground), in: RoundedRectangle(cornerRadius: 8))
                    .onTapGesture { withAnimation { expanded.toggle() } }
            }
            HStack {
                switch row.status {
                case "pending":
                    Button("Approve") { Task { await act("approve") } }.buttonStyle(.borderedProminent)
                    Button("Reject") { Task { await act("reject") } }.buttonStyle(.bordered)
                case "applied":
                    Button("Undo") { Task { await act("undo") } }.buttonStyle(.bordered)
                    Button("Forget", role: .destructive) { confirmForget = true }.buttonStyle(.bordered)
                default:
                    EmptyView()
                }
                Spacer()
                Text(source).font(.caption2).foregroundStyle(.tertiary)
            }
            .controlSize(.small)
        }
        .padding(.vertical, 6)
        .confirmationDialog("Forget this for good?", isPresented: $confirmForget, titleVisibility: .visible) {
            Button("Forget", role: .destructive) { Task { await act("forget") } }
        } message: {
            Text("Deletes it and erases every earlier version.")
        }
    }

    private var title: String {
        let who = botName ?? (["coach", "edit", "outcome", "dream"].contains(row.source) ? "🧑‍🏫 Coach" : "Team")
        let what = row.kind == "skill" ? "skill \(row.path.replacingOccurrences(of: "/", with: "").replacingOccurrences(of: ".md", with: ""))" : "\(row.store)\(row.path)"
        return row.action == "delete" ? "\(who) removed \(what)" : "\(who) learned \(what)"
    }

    private var source: String {
        switch row.source {
        case "coach": return "from a retro"
        case "cloud": return "from a cloud run"
        case "consolidate": return "nightly cleanup"
        case "rollback": return "auto-rollback"
        case "edit": return "from your edit"
        case "outcome": return "from a run's outcome"
        case "dream": return "overnight review"
        default: return "during chat"
        }
    }
}

struct StatusBadge: View {
    let status: String
    var body: some View {
        Text(label)
            .font(.caption2.bold())
            .padding(.horizontal, 6).padding(.vertical, 2)
            .background(color.opacity(0.15), in: Capsule())
            .foregroundStyle(color)
    }
    private var label: String {
        switch status {
        case "pending": return "Waiting"
        case "applied": return "Applied"
        case "undone": return "Undone"
        case "rejected": return "Rejected"
        case "forgotten": return "Forgotten"
        default: return status
        }
    }
    private var color: Color {
        switch status {
        case "pending": return .orange
        case "applied": return .green
        default: return .secondary
        }
    }
}
