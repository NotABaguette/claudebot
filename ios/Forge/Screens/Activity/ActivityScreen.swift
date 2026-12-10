import SwiftUI
import UIKit
import ForgeCore

/// What the Activity tab shows.
enum ActivitySection: Hashable {
    case approvals, runs
}

/// The Activity tab (the web app's /activity): what waits for your OK, and every chat's background runs.
struct ActivityScreen: View {
    @Environment(AppModel.self) private var app
    @State private var section: ActivitySection = .approvals

    var body: some View {
        content
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .safeAreaInset(edge: .top, spacing: 0) { sectionPicker }
            .navigationTitle("Activity")
    }

    private var sectionPicker: some View {
        Picker("Show", selection: $section) {
            Text(RunFormat.waitingLabel(app.approvals.count)).tag(ActivitySection.approvals)
            Text("Background runs").tag(ActivitySection.runs)
        }
        .pickerStyle(.segmented)
        .padding(.horizontal)
        .padding(.vertical, 8)
        .background(.bar)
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
/// same that counts on the tab's badge; it reloads when an approval is asked for or decided anywhere.
struct ActivityApprovalsList: View {
    @Environment(AppModel.self) private var app
    @State private var loaded = false
    @State private var error: String?

    var body: some View {
        Group {
            if !app.approvals.isEmpty {
                list
            } else if let error {
                ContentUnavailableView("Couldn't load this", systemImage: "exclamationmark.triangle", description: Text(error))
            } else if loaded {
                EmptyState(icon: "tray", title: "All clear", text: "When a bot needs your OK to run something, it shows up here.")
            } else {
                ProgressView().frame(maxWidth: .infinity, maxHeight: .infinity)
            }
        }
        .task { await load() }
    }

    private var list: some View {
        List {
            ForEach(app.approvals) { approval in
                Section {
                    ActivityApprovalCard(approval: approval)
                }
            }
        }
        .listStyle(.insetGrouped)
        .refreshable { await load() }
    }

    private func load() async {
        do {
            app.approvals = try await app.api.approvals(status: "pending")
            error = nil
        } catch {
            if error is CancellationError || (error as? URLError)?.code == .cancelled { return }
            self.error = app.message(error)
            app.fail(error, quiet: true)
        }
        loaded = true
    }
}

/// One approval: which chat, what the bot wants to run and why, Allow / Deny, and its run.
struct ActivityApprovalCard: View {
    @Environment(AppModel.self) private var app
    let approval: ApprovalRow

    var body: some View {
        ApprovalCard(title: approval.tool == "bash" ? "Run this command?" : "Allow \(approval.tool)?",
                     detail: approval.reason,
                     context: "\(chatTitle) · \(Format.ago(approval.createdAt))",
                     command: approval.command,
                     decision: decision,
                     framed: false) { allow in
            try await decide(allow)
        } footer: {
            if let runId = approval.runId {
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
        .listRowBackground(Color.emberSoft)
    }

    private var chatTitle: String { app.chat(approval.chatId)?.title ?? approval.chatId }

    private var decision: ApprovalDecision {
        switch approval.status {
        case "allowed": .allowed
        case "denied": .denied
        default: .pending
        }
    }

    private func decide(_ allow: Bool) async throws {
        try await app.api.approve(id: approval.id, allow: allow)
        app.touch(.approvals)
    }
}
