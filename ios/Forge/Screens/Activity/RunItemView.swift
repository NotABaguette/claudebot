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
            Image(systemName: "cloud.fill")
                .symbolRenderingMode(.hierarchical)
                .font(.body.weight(.medium))
                .foregroundStyle(.secondary)
                .frame(width: Avatar.Size.md.side, height: Avatar.Size.md.side)
                .background(Color(.tertiarySystemFill), in: .forge(Avatar.Size.md.side * 0.3))
                .accessibilityHidden(true)
        }
    }

    private var handoff: some View {
        RunHandoffDivider(from: name(item.bot), fromBot: bot(item.bot), to: name(item.to), toBot: bot(item.to),
                          note: item.text)
    }
}

/// A handoff between bots, as in the chat thread: hairlines either side of "Lead → Coder", with the note under it.
/// The hairlines grow in from the centre (not under Reduce Motion).
struct RunHandoffDivider: View {
    let from: String
    let fromBot: Bot?
    let to: String
    let toBot: Bot?
    var note: String?
    @Environment(\.accessibilityReduceMotion) private var reduce
    @State private var appeared = false

    var body: some View {
        VStack(spacing: Space.xs) {
            HStack(spacing: 10) {
                hairline
                HStack(spacing: 6) {
                    if let fromBot { Avatar(bot: fromBot, size: .xs) }
                    Text(from)
                    Image(systemName: "arrow.right").imageScale(.small)
                    if let toBot { Avatar(bot: toBot, size: .xs) }
                    Text(to)
                }
                .font(.footnote.weight(.medium))
                .foregroundStyle(.secondary)
                .lineLimit(1)
                .layoutPriority(1)
                hairline
            }
            if let note, !note.isEmpty {
                Text(note.prefix(160))
                    .font(.footnote)
                    .foregroundStyle(.secondary)
                    .multilineTextAlignment(.center)
                    .lineLimit(3)
            }
        }
        .frame(maxWidth: .infinity)
        .padding(.vertical, Space.xs)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("\(from) handed over to \(to)" + ((note ?? "").isEmpty ? "" : ": \(note ?? "")"))
        .onAppear { withMotion(Motion.smooth) { appeared = true } }
    }

    private var hairline: some View {
        Rectangle()
            .fill(Color(.separator))
            .frame(height: 0.5)
            .scaleEffect(x: appeared || reduce ? 1 : 0, anchor: .center)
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
        if let toolUseId = item.toolUseId {
            ApprovalCard(title: item.text ?? "Allow this?", decision: answer.map { $0 ? .allowed : .denied } ?? .pending) { allow in
                try await decide(toolUseId, allow: allow)
            }
        } else {
            // Can't be answered here: only what it asked.
            Label {
                Text(item.text ?? "").font(.subheadline).textSelection(.enabled)
            } icon: {
                Image(systemName: "checkmark.shield.fill").foregroundStyle(Color.emberText)
            }
            .card(tone: .ember, bordered: true)
        }
    }

    private func decide(_ toolUseId: String, allow: Bool) async throws {
        try await app.api.confirm(runId: runId, toolUseId: toolUseId, allow: allow)
        answer = allow
        app.touch(.approvals)
    }
}
