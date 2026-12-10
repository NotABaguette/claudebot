import SwiftUI
import UIKit
import ForgeCore

/// What a row of the thread can ask the screen to do.
struct ItemActions {
    var edit: (LaneItem, Int) -> Void
    var teach: (LaneItem) -> Void
    var openAttachment: (Entry, Int) -> Void
}

/// One row of the thread, as the web app's ItemView draws it: a live message from a background run, a notice, your
/// message, a handoff, a run's report, a note, or a bot's reply with its steps, approvals, questions and actions.
struct ItemView: View {
    let item: LaneItem
    let ctl: LaneState.Control
    let lane: ChatController
    let actions: ItemActions

    var body: some View {
        if let sys = item.system {
            if sys.tone == .cloud {
                CloudMessageView(item: item)
            } else {
                SystemRow(item: item, ctl: ctl, lane: lane)
            }
        } else {
            switch item.entry.kind {
            case "user": UserMessageView(item: item, ctl: ctl, lane: lane, actions: actions)
            case "handoff": HandoffRow(entry: item.entry)
            case "note" where item.entry.runId != nil && item.entry.report != nil: RunEndedView(entry: item.entry)
            case "note", "goal": NoteRow(entry: item.entry)
            default: BotReplyView(item: item, ctl: ctl, lane: lane, actions: actions)
            }
        }
    }
}

// MARK: - A. live message from a background run

private struct CloudMessageView: View {
    @Environment(AppModel.self) private var app
    let item: LaneItem

    var body: some View {
        let bot = app.bot(named: item.bot?.name)
        HStack(alignment: .top, spacing: 10) {
            if let bot {
                Avatar(bot: bot, size: .md)
            } else {
                Image(systemName: "cloud").frame(width: Avatar.Size.md.side, height: Avatar.Size.md.side)
                    .background(Color.secondary.opacity(0.15), in: RoundedRectangle(cornerRadius: 10))
            }
            VStack(alignment: .leading, spacing: 6) {
                HStack(spacing: 6) {
                    Text(item.bot?.name ?? "Background run").font(.subheadline.weight(.semibold))
                        .foregroundStyle(bot.map { Color.hue($0.id) } ?? .primary)
                    Pill("background", icon: "cloud")
                    Text(Format.ago(item.entry.at)).font(.caption).foregroundStyle(.secondary)
                }
                MarkdownText(text: item.entry.text)
                if let runId = item.system?.runId {
                    NavigationLink(value: Route.run(runId)) {
                        Text("See what it did").font(.footnote.weight(.medium))
                    }
                }
            }
        }
    }
}

// MARK: - B. notices (errors, approvals from background work, info)

private struct SystemRow: View {
    let item: LaneItem
    let ctl: LaneState.Control
    let lane: ChatController

    private var icon: String {
        guard let sys = item.system else { return "info.circle" }
        if sys.tone == .error { return "exclamationmark.triangle" }
        if sys.approval != nil { return "checkmark.shield" }
        if sys.runId != nil { return "cloud" }
        return "info.circle"
    }

    var body: some View {
        let sys = item.system
        VStack(alignment: .leading, spacing: 8) {
            HStack(alignment: .firstTextBaseline, spacing: 6) {
                Image(systemName: icon).foregroundStyle(sys?.tone == .error ? Color.bad : Color.secondary)
                Text(item.entry.text).font(.footnote).foregroundStyle(sys?.tone == .error ? Color.bad : Color.secondary)
                    .fixedSize(horizontal: false, vertical: true)
                if let runId = sys?.runId, sys?.approval == nil {
                    NavigationLink(value: Route.run(runId)) { Text("Open").font(.footnote.weight(.medium)) }
                }
            }
            if sys?.tone == .error, item.key.hasPrefix("err-"), let last = ctl.lastUserId, !ctl.busy {
                ActButton {
                    try await lane.redo(last)
                } label: {
                    Label("Retry", systemImage: "arrow.clockwise").font(.footnote.weight(.semibold))
                }
                .buttonStyle(.bordered)
            }
            if let approval = sys?.approval {
                ApprovalCard(approval: approval, lane: lane)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

// MARK: - C. your message

private struct UserMessageView: View {
    @Environment(AppModel.self) private var app
    let item: LaneItem
    let ctl: LaneState.Control
    let lane: ChatController
    let actions: ItemActions

    var body: some View {
        let e = item.entry
        VStack(alignment: .trailing, spacing: 6) {
            VStack(alignment: .leading, spacing: 6) {
                if !e.text.isEmpty {
                    Text(e.text).textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
                }
                ForEach(Array((e.attachments ?? []).enumerated()), id: \.offset) { i, a in
                    if item.pending || item.failed != nil {
                        Label(a.name, systemImage: "paperclip").font(.footnote)
                    } else {
                        Button { actions.openAttachment(e, i) } label: {
                            Label(a.name, systemImage: a.type == "image" ? "photo" : a.type == "pdf" ? "doc.richtext" : "doc.text")
                                .font(.footnote).underline()
                        }
                        .buttonStyle(.plain)
                    }
                }
            }
            .padding(.horizontal, 14).padding(.vertical, 10)
            .foregroundStyle(Color(.systemBackground))
            .background(Color.primary.opacity(0.88), in: RoundedRectangle(cornerRadius: 18, style: .continuous))
            .opacity(item.pending ? 0.55 : 1)
            .frame(maxWidth: 320, alignment: .trailing)

            if let failed = item.failed {
                HStack(spacing: 8) {
                    Text("⚠ Not sent: \(failed)").font(.caption).foregroundStyle(Color.bad)
                    Button("Retry") { lane.retry(item) }.font(.caption.weight(.semibold))
                }
            } else if !item.pending {
                HStack(spacing: 14) {
                    if !e.text.isEmpty {
                        Button { Clipboard.copy(e.text, app) } label: { Image(systemName: "doc.on.doc") }
                            .accessibilityLabel("Copy")
                    }
                    if !ctl.busy {
                        Button { actions.edit(item, ctl.after) } label: { Image(systemName: "pencil") }
                            .accessibilityLabel("Edit and send again")
                    }
                }
                .font(.caption)
                .foregroundStyle(.secondary)
                .buttonStyle(.plain)
                .opacity(0.8)
            }
        }
        .frame(maxWidth: .infinity, alignment: .trailing)
    }
}

// MARK: - D. a handoff

private struct HandoffRow: View {
    @Environment(AppModel.self) private var app
    let entry: Entry

    var body: some View {
        let from = app.bot(entry.botId)
        let to = app.bot(entry.toBotId)
        HStack(spacing: 6) {
            if let from { Avatar(bot: from, size: .xs) }
            Text(from?.name ?? "A bot")
            Image(systemName: "arrow.left.arrow.right")
            Text(to?.name ?? "another bot")
            if let to { Avatar(bot: to, size: .xs) }
        }
        .font(.caption)
        .foregroundStyle(.secondary)
        .frame(maxWidth: .infinity)
        .padding(.vertical, 2)
    }
}

// MARK: - E. a background run's report

private struct RunEndedView: View {
    let entry: Entry
    @State private var whole = false

    var body: some View {
        let report = entry.report ?? ""
        let long = report.count > 900
        VStack(alignment: .leading, spacing: 8) {
            HStack(alignment: .firstTextBaseline, spacing: 6) {
                Image(systemName: "cloud").foregroundStyle(.secondary)
                Text(plain(entry.text)).font(.footnote).foregroundStyle(.secondary)
                if let runId = entry.runId {
                    NavigationLink(value: Route.run(runId)) { Text("Open run").font(.footnote.weight(.medium)) }
                }
            }
            MarkdownText(text: report)
                .frame(maxHeight: long && !whole ? 190 : nil, alignment: .top)
                .clipped()
                .mask {
                    if long && !whole {
                        LinearGradient(colors: [.black, .black, .clear], startPoint: .top, endPoint: .bottom)
                    } else {
                        Rectangle()
                    }
                }
            if long {
                Button(whole ? "Show less" : "Show the whole report") { withAnimation { whole.toggle() } }
                    .font(.footnote.weight(.medium))
            }
        }
        .padding(12)
        .background(Color(.secondarySystemBackground), in: RoundedRectangle(cornerRadius: 14))
    }
}

/// A note's text without its leading "☁️ ".
private func plain(_ s: String) -> String {
    var t = s
    for p in ["☁️ ", "☁ "] where t.hasPrefix(p) { t.removeFirst(p.count) }
    return t
}

// MARK: - F. a note or goal notice

private struct NoteRow: View {
    let entry: Entry

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 6) {
            if entry.kind == "goal" {
                Text("✨")
            } else {
                Image(systemName: entry.runId != nil ? "cloud" : "info.circle").foregroundStyle(.secondary)
            }
            Text(entry.runId != nil ? plain(entry.text) : entry.text)
                .font(.footnote).foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)
            if let runId = entry.runId {
                NavigationLink(value: Route.run(runId)) { Text("Open run").font(.footnote.weight(.medium)) }
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

// MARK: - G. a bot's reply

private struct BotReplyView: View {
    @Environment(AppModel.self) private var app
    let item: LaneItem
    let ctl: LaneState.Control
    let lane: ChatController
    let actions: ItemActions

    var body: some View {
        let e = item.entry
        let bot = app.bot(e.botId)
        let id = bot?.id ?? item.bot?.id ?? e.botId ?? "bot"
        HStack(alignment: .top, spacing: 10) {
            Avatar(id: id, emoji: bot?.emoji ?? item.bot?.emoji ?? "🤖", size: .md)
            VStack(alignment: .leading, spacing: 8) {
                HStack(spacing: 6) {
                    BotName(id: id, name: bot?.name ?? item.bot?.name ?? "Bot")
                    Text(Format.ago(e.at)).font(.caption).foregroundStyle(.secondary)
                    if item.stopped { Pill("stopped") }
                }
                let steps = item.shownSteps
                if !steps.isEmpty {
                    VStack(alignment: .leading, spacing: 4) {
                        ForEach(Array(steps.enumerated()), id: \.offset) { _, s in StepRow(step: s) }
                    }
                }
                ForEach(item.approvals) { a in ApprovalCard(approval: a, lane: lane) }
                if !e.text.isEmpty {
                    MarkdownText(text: e.text, streaming: item.live)
                }
                if !item.live, let ask = e.ask, ctl.answerable, !ctl.busy {
                    AskChips(ask: ask, lane: lane)
                }
                if item.live, let status = item.status {
                    HStack(spacing: 6) {
                        ProgressView().controlSize(.mini)
                        Text(status.capitalizedFirst + "…").font(.footnote).foregroundStyle(.secondary)
                    }
                } else if item.live, item.status == nil, e.text.isEmpty {
                    TypingDots()
                }
                if !item.live {
                    ReplyActions(item: item, ctl: ctl, lane: lane, actions: actions)
                }
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

/// 👍 / 👎, edit to teach, copy and answer again.
private struct ReplyActions: View {
    @Environment(AppModel.self) private var app
    let item: LaneItem
    let ctl: LaneState.Control
    let lane: ChatController
    let actions: ItemActions

    var body: some View {
        let e = item.entry
        let rating = app.ratings[e.id] ?? 0
        HStack(spacing: 16) {
            if e.canRate && !e.text.isEmpty {
                Button { rate(rating == 1 ? 0 : 1) } label: { Image(systemName: rating == 1 ? "hand.thumbsup.fill" : "hand.thumbsup") }
                    .accessibilityLabel("Good reply")
                Button { rate(rating == -1 ? 0 : -1) } label: { Image(systemName: rating == -1 ? "hand.thumbsdown.fill" : "hand.thumbsdown") }
                    .accessibilityLabel("Bad reply")
                Button { actions.teach(item) } label: { Image(systemName: "pencil") }
                    .accessibilityLabel("Edit to teach")
            }
            if !e.text.isEmpty {
                Button { Clipboard.copy(e.text, app) } label: { Image(systemName: "doc.on.doc") }
                    .accessibilityLabel("Copy")
            }
            if ctl.latest && !ctl.busy {
                ActButton {
                    try await lane.redo(e.id)
                } label: {
                    Image(systemName: "arrow.clockwise")
                }
                .accessibilityLabel("Answer again")
            }
        }
        .font(.caption)
        .foregroundStyle(.secondary)
        .buttonStyle(.plain)
        .opacity(0.8)
    }

    private func rate(_ value: Int) {
        let e = item.entry
        app.ratings[e.id] = value
        let chatId = lane.chatId
        Task {
            await app.perform { try await app.api.feedback(messageId: e.id, chatId: chatId, botId: e.botId, rating: value) }
        }
    }
}

/// One chip per answer the bot offered (ask_user); a tap sends it.
private struct AskChips: View {
    let ask: AskUser
    let lane: ChatController

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            FlowRow(spacing: 8) {
                ForEach(ask.options, id: \.self) { option in
                    Button(option) { lane.send(option) }
                        .buttonStyle(.bordered)
                        .tint(.ember)
                        .font(.subheadline)
                }
            }
            if ask.other {
                Text("or type your own answer below").font(.caption).foregroundStyle(.secondary)
            }
        }
        .accessibilityElement(children: .contain)
        .accessibilityLabel(ask.question)
    }
}

/// Three dots while a reply starts.
private struct TypingDots: View {
    var body: some View {
        TimelineView(.animation(minimumInterval: 0.3)) { ctx in
            let n = Int(ctx.date.timeIntervalSinceReferenceDate / 0.3) % 3
            HStack(spacing: 4) {
                ForEach(0..<3, id: \.self) { i in
                    Circle().fill(Color.secondary).frame(width: 6, height: 6).opacity(i == n ? 1 : 0.35)
                }
            }
        }
        .accessibilityLabel("Typing")
    }
}

// MARK: - steps and approvals

/// One step of a reply: a command (tap to see its output) or a tool.
struct StepRow: View {
    let step: LiveStep
    @State private var open = false

    private var isCommand: Bool { step.command || step.label.hasPrefix("$") }
    private var label: String {
        isCommand ? String(step.label.drop { $0 == "$" || $0 == " " }) : Format.stripLeadingEmoji(step.label)
    }
    private var expandable: Bool { isCommand && (step.output != nil || step.running) }

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            Button {
                if expandable { withAnimation(.snappy) { open.toggle() } }
            } label: {
                HStack(spacing: 6) {
                    Image(systemName: ToolLabels.symbol(for: step)).frame(width: 16).foregroundStyle(.secondary)
                    Text(label)
                        .font(isCommand ? .caption.monospaced() : .caption)
                        .lineLimit(1).truncationMode(.tail)
                    Spacer(minLength: 4)
                    end
                    if expandable {
                        Image(systemName: "chevron.right").font(.caption2).rotationEffect(.degrees(open ? 90 : 0)).foregroundStyle(.secondary)
                    }
                }
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            if open {
                ScrollView(.horizontal, showsIndicators: false) {
                    Text(step.output ?? (step.running ? "…" : "(no output kept)"))
                        .font(.caption2.monospaced())
                        .textSelection(.enabled)
                        .padding(8)
                }
                .frame(maxHeight: 260)
                .background(Color(.secondarySystemBackground), in: RoundedRectangle(cornerRadius: 8))
            }
        }
    }

    @ViewBuilder private var end: some View {
        if step.running {
            ProgressView().controlSize(.mini)
        } else if let exit = step.exit {
            if exit == 0 {
                Image(systemName: "checkmark").font(.caption2.bold()).foregroundStyle(Color.ok)
            } else {
                Text("exit \(exit)").font(.caption2.monospaced()).foregroundStyle(Color.bad)
            }
        }
    }
}

/// "Allow this?" with the command and Allow / Deny, or how it was decided.
struct ApprovalCard: View {
    let approval: LiveApproval
    let lane: ChatController

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(alignment: .firstTextBaseline, spacing: 6) {
                Image(systemName: "checkmark.shield").foregroundStyle(Color.warn)
                Text("Allow this?").font(.subheadline.weight(.semibold))
                Text(approval.reason).font(.footnote).foregroundStyle(.secondary)
            }
            ScrollView(.horizontal, showsIndicators: false) {
                Text(approval.command).font(.caption.monospaced()).textSelection(.enabled).padding(8)
            }
            .background(Color(.tertiarySystemBackground), in: RoundedRectangle(cornerRadius: 8))
            switch approval.state {
            case .pending:
                HStack {
                    ActButton { await lane.decide(approval.id, allow: true) } label: { Text("Allow").bold() }
                        .buttonStyle(.borderedProminent).tint(.primary)
                    ActButton { await lane.decide(approval.id, allow: false) } label: { Text("Deny") }
                        .buttonStyle(.bordered)
                }
            case .allowed: Pill("Allowed", tint: .ok)
            case .denied: Pill("Denied", tint: .bad)
            case .error: Text(approval.error ?? "Couldn't decide").font(.caption).foregroundStyle(Color.bad)
            }
        }
        .padding(12)
        .background(Color(.secondarySystemBackground), in: RoundedRectangle(cornerRadius: 14))
    }
}

/// Chips that wrap onto new lines.
struct FlowRow: Layout {
    var spacing: CGFloat = 8

    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        let width = proposal.width ?? .infinity
        var x: CGFloat = 0, y: CGFloat = 0, rowH: CGFloat = 0, maxX: CGFloat = 0
        for s in subviews {
            let size = s.sizeThatFits(.unspecified)
            if x > 0, x + size.width > width { x = 0; y += rowH + spacing; rowH = 0 }
            x += size.width + spacing
            rowH = max(rowH, size.height)
            maxX = max(maxX, x - spacing)
        }
        return CGSize(width: min(maxX, width), height: y + rowH)
    }

    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        var x = bounds.minX, y = bounds.minY, rowH: CGFloat = 0
        for s in subviews {
            let size = s.sizeThatFits(.unspecified)
            if x > bounds.minX, x + size.width > bounds.maxX { x = bounds.minX; y += rowH + spacing; rowH = 0 }
            s.place(at: CGPoint(x: x, y: y), proposal: ProposedViewSize(size))
            x += size.width + spacing
            rowH = max(rowH, size.height)
        }
    }
}
