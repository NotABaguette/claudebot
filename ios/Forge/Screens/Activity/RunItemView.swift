import SwiftUI
import UIKit
import ForgeCore

/// One item of a run (the web app's RunItemView): a message, a handoff, a step, an approval, a status or a loop
/// update. Items of a kind this app doesn't know show nothing.
struct RunItemView: View {
    @Environment(AppModel.self) private var app
    let item: RunItem
    let runId: String

    var body: some View {
        switch item.kind {
        case "message":
            message
        case "handoff":
            handoff
        case "activity":
            Notice(icon: item.status == "error" ? "xmark.circle" : "hammer", text: item.text ?? "",
                   tint: item.status == "error" ? Color.bad : Color.secondary)
        case "approval":
            RunApprovalItem(item: item, runId: runId)
        case "status":
            Notice(icon: "info.circle", text: RunFormat.status(item))
        case "loop":
            Notice(icon: "repeat", text: RunFormat.loopLine(item), tint: Color.ember)
        default:
            EmptyView()
        }
    }

    // MARK: who

    /// Run items name a bot by its name ("Lead"); an id is looked up too.
    private func bot(_ who: String?) -> Bot? {
        guard let who, !who.isEmpty else { return nil }
        return app.bot(who) ?? app.bot(named: who)
    }

    private func name(_ who: String?) -> String {
        guard let who, !who.isEmpty else { return "" }
        return bot(who)?.name ?? who
    }

    private var hasBot: Bool { !(item.bot ?? "").isEmpty }
    private var speaker: String { hasBot ? name(item.bot) : "Team" }
    private var hueId: String { bot(item.bot)?.id ?? item.bot ?? "" }

    // MARK: kinds

    private var message: some View {
        HStack(alignment: .top, spacing: 10) {
            avatar
            VStack(alignment: .leading, spacing: 4) {
                BotName(id: hueId, name: speaker)
                MarkdownText(text: item.text ?? "")
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        }
    }

    @ViewBuilder
    private var avatar: some View {
        if hasBot {
            Avatar(id: hueId, emoji: bot(item.bot)?.emoji ?? "")
        } else {
            Image(systemName: "cloud")
                .font(.system(size: 16, weight: .medium))
                .foregroundStyle(.secondary)
                .frame(width: Avatar.Size.md.side, height: Avatar.Size.md.side)
                .background(Color(.tertiarySystemFill), in: RoundedRectangle(cornerRadius: 10, style: .continuous))
        }
    }

    private var handoff: some View {
        Text(RunFormat.handoff(from: name(item.bot), to: name(item.to), text: item.text))
            .font(.footnote)
            .foregroundStyle(.secondary)
            .multilineTextAlignment(.center)
            .frame(maxWidth: .infinity)
            .padding(.vertical, 2)
    }
}

/// A step of the run waiting for your OK, with Allow / Deny when it can still be answered here.
struct RunApprovalItem: View {
    @Environment(AppModel.self) private var app
    let item: RunItem
    let runId: String
    /// What you answered on this screen.
    @State private var answer: Bool?

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                Image(systemName: "exclamationmark.shield.fill")
                    .foregroundStyle(Color.warn)
                Text(item.text ?? "")
                    .font(.subheadline)
                    .textSelection(.enabled)
            }
            if let toolUseId = item.toolUseId {
                if let answer {
                    StatusPill(status: answer ? "allowed" : "denied")
                } else {
                    buttons(toolUseId)
                }
            }
        }
        .padding(12)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color.warn.opacity(0.1), in: RoundedRectangle(cornerRadius: 12, style: .continuous))
    }

    private func buttons(_ toolUseId: String) -> some View {
        HStack(spacing: 10) {
            ActButton("Allow") { try await decide(toolUseId, allow: true) }
                .buttonStyle(.borderedProminent)
            ActButton("Deny") { try await decide(toolUseId, allow: false) }
                .buttonStyle(.bordered)
        }
        .controlSize(.small)
    }

    private func decide(_ toolUseId: String, allow: Bool) async throws {
        try await app.api.confirm(runId: runId, toolUseId: toolUseId, allow: allow)
        answer = allow
        app.touch(.approvals)
    }
}
