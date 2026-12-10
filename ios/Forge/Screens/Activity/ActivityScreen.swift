import SwiftUI
import UIKit
import ForgeCore

/// What the Activity tab shows.
enum ActivitySection: Hashable {
    case approvals, runs
}

/// The Activity tab (the web app's /activity): what waits for your OK, and every chat's background work. The switch
/// between them sits in the navigation bar, as the Phone app's Recents does.
struct ActivityScreen: View {
    @Environment(AppModel.self) private var app
    @Environment(\.dynamicTypeSize) private var typeSize
    @State private var section: ActivitySection = .approvals

    var body: some View {
        content
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .navigationTitle("Activity")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .principal) { sectionPicker }
            }
    }

    @ViewBuilder private var sectionPicker: some View {
        let picker = Picker("Show", selection: $section) {
            Text(RunFormat.waitingLabel(app.approvals.count)).tag(ActivitySection.approvals)
            Text("Background work").tag(ActivitySection.runs)
        }
        // long labels at accessibility sizes: a menu instead of two cramped segments
        if typeSize.isAccessibilitySize {
            picker.pickerStyle(.menu).tint(Color.emberText)
        } else {
            picker.pickerStyle(.segmented).fixedSize()
        }
    }

    @ViewBuilder
    private var content: some View {
        switch section {
        case .approvals: ActivityApprovalsList()
        case .runs: RunList(chatId: nil)
        }
    }
}

/// Approvals waiting for you, newest first (the web app's "Waiting for you"). The list is the app's shared one, the
/// same that counts on the tab's badge; it reloads when an approval is asked for or decided anywhere. Each card
/// swipes: Allow from the leading edge, Deny from the trailing. A decided card shows its outcome, then slides away.
struct ActivityApprovalsList: View {
    @Environment(AppModel.self) private var app
    @State private var loaded = false
    @State private var loading = false
    @State private var error: String?

    var body: some View {
        Group {
            if !app.approvals.isEmpty {
                list
            } else if let error {
                LoadErrorView(message: error, retrying: loading) { await load() }
            } else if loaded {
                EmptyState(icon: "checkmark.shield", title: "All clear",
                           text: "When a bot needs your OK to run something, it shows up here.")
                    .transition(.opacity)
            } else {
                skeleton
            }
        }
        .motion(Motion.smooth, value: app.approvals.map(\.id))
        .task { await load() }
    }

    private var list: some View {
        List {
            ForEach(app.approvals) { approval in
                Section {
                    ActivityApprovalCard(approval: approval) { allow in
                        try await decide(approval, allow: allow)
                    }
                    .swipeActions(edge: .leading, allowsFullSwipe: true) {
                        if approval.isPending {
                            Button { swipe(approval, allow: true) } label: {
                                Label("Allow", systemImage: "checkmark")
                            }
                            .tint(Color.ok)
                        }
                    }
                    .swipeActions(edge: .trailing, allowsFullSwipe: true) {
                        if approval.isPending {
                            Button { swipe(approval, allow: false) } label: {
                                Label("Deny", systemImage: "xmark")
                            }
                            .tint(Color.bad)
                        }
                    }
                }
            }
        }
        .listStyle(.insetGrouped)
        .listSectionSpacing(Space.l)
        .refreshable { await load() }
        .accessibilityRotor("Approvals") {
            ForEach(app.approvals) { a in
                AccessibilityRotorEntry(a.command.isEmpty ? a.tool : a.command, id: a.id)
            }
        }
    }

    /// The first load: two approval cards, redacted.
    private var skeleton: some View {
        List {
            ForEach(0..<2, id: \.self) { _ in
                Section {
                    ApprovalCard(title: "Run this command?", detail: "A bot explains why it needs this here.",
                                 context: "A chat · 2m", command: "npm run build && npm test",
                                 decision: .pending, framed: false) { _ in }
                        .listRowBackground(Color.emberSoft)
                }
            }
        }
        .listStyle(.insetGrouped)
        .listSectionSpacing(Space.l)
        .skeleton()
        .scrollDisabled(true)
    }

    private func load() async {
        loading = true
        defer { loading = false }
        do {
            let list = try await app.api.approvals(status: "pending")
            if loaded { withMotion(Motion.smooth) { app.approvals = list } } else { app.approvals = list }
            error = nil
        } catch {
            if error is CancellationError || (error as? URLError)?.code == .cancelled { return }
            self.error = app.message(error)
            app.fail(error, quiet: true)
        }
        loaded = true
    }

    private func swipe(_ approval: ApprovalRow, allow: Bool) {
        Task {
            do { try await decide(approval, allow: allow) } catch { app.fail(error) }
        }
    }

    /// Decides on the server, shows the outcome on the card (with its haptic), then removes the card.
    private func decide(_ approval: ApprovalRow, allow: Bool) async throws {
        try await app.api.approve(id: approval.id, allow: allow)
        if let i = app.approvals.firstIndex(where: { $0.id == approval.id }) {
            withMotion(Motion.lively) { app.approvals[i].status = allow ? "allowed" : "denied" }
        }
        try? await Task.sleep(for: .milliseconds(900))
        withMotion(Motion.smooth) { app.approvals.removeAll { $0.id == approval.id } }
        app.touch(.approvals)
    }
}

/// One approval: which chat, what the bot wants to run and why, Deny / Allow, and its run.
struct ActivityApprovalCard: View {
    @Environment(AppModel.self) private var app
    let approval: ApprovalRow
    let decide: (Bool) async throws -> Void

    var body: some View {
        ApprovalCard(title: approval.tool == "bash" ? "Run this command?" : "Allow \(approval.tool)?",
                     detail: approval.reason,
                     context: "\(chatTitle) · \(Format.ago(approval.createdAt))",
                     command: approval.command,
                     decision: decision,
                     framed: false) { allow in
            try await decide(allow)
        } footer: {
            if let runId = approval.runId, !decision.isDecided {
                Divider()
                Button { app.go(.run(runId)) } label: {
                    HStack {
                        Text("Open run")
                        Spacer()
                        Image(systemName: "chevron.right").font(.footnote.weight(.semibold)).foregroundStyle(.tertiary)
                    }
                    .hitTarget()
                }
                .buttonStyle(.borderless)
                .tint(Color.emberText)
            }
        }
        .listRowBackground(decision.isDecided ? Color(.secondarySystemGroupedBackground) : Color.emberSoft)
    }

    private var chatTitle: String { app.chat(approval.chatId)?.title ?? approval.chatId }

    private var decision: ApprovalDecision {
        switch approval.status {
        case "allowed": .allowed
        case "denied": .denied
        default: .pending
        }
    }
}
