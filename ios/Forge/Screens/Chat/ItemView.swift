import SwiftUI
import UIKit
import ForgeCore

/// What a row of the thread can ask the screen to do.
struct ItemActions {
    var edit: (LaneItem, Int) -> Void
    var teach: (LaneItem) -> Void
    var openAttachment: (Entry, Int) -> Void
    /// Shows the text in a sheet where it can be selected (long press opens the context menu instead).
    var selectText: (String) -> Void
}

/// Where a row sits in the thread, worked out by the screen.
struct ItemPlace: Equatable {
    /// Continues the previous item's speaker group (same bot, within 5 minutes): no avatar or name.
    var grouped = false
    /// The newest reply-group header of its bot: its avatar is the zoom source into the bot's settings.
    var zoomAvatar = false
}

/// One row of the thread, as the web app's ItemView draws it: a live message from a background run, a notice, your
/// message, a handoff, a run's report, a note, or a bot's reply with its steps, approvals, questions and actions.
/// Equatable on what it shows, so a streaming tick re-renders only the reply that changed.
struct ItemView: View, Equatable {
    let item: LaneItem
    let ctl: LaneState.Control
    var place = ItemPlace()
    let lane: ChatController
    let actions: ItemActions

    static func == (a: ItemView, b: ItemView) -> Bool {
        a.item == b.item && a.ctl == b.ctl && a.place == b.place && a.lane === b.lane
    }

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
            default: BotReplyView(item: item, ctl: ctl, place: place, lane: lane, actions: actions)
            }
        }
    }

    /// The arrival transition for this kind of row: your message grows out of the composer's corner, everything
    /// else rises and fades in.
    static func transition(for item: LaneItem, reduce: Bool) -> AnyTransition {
        guard !reduce else { return .opacity }
        if item.system == nil, item.entry.kind == "user" {
            return .asymmetric(insertion: .scale(scale: 0.96, anchor: .bottomTrailing).combined(with: .opacity), removal: .opacity)
        }
        return .arrive(reduce: reduce)
    }
}

/// "2m", "Yesterday"… for VoiceOver and menus.
private func spokenTime(_ at: String) -> String {
    guard let d = Format.date(at) else { return "" }
    return d.formatted(.relative(presentation: .named))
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
                Image(systemName: "cloud")
                    .foregroundStyle(.secondary)
                    .frame(width: Avatar.Size.md.side, height: Avatar.Size.md.side)
                    .background(Color.surface, in: .forge(Avatar.Size.md.side * 0.3))
                    .accessibilityHidden(true)
            }
            VStack(alignment: .leading, spacing: 6) {
                HStack(spacing: 6) {
                    BotName(id: bot?.id ?? "", name: item.bot?.name ?? "Background run")
                    Pill("Background", icon: "cloud")
                }
                MarkdownText(text: item.entry.text)
                if let runId = item.system?.runId {
                    NavigationLink(value: Route.run(runId)) {
                        OpenRunLabel()
                    }
                    .buttonStyle(.borderless)
                }
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

/// "Open run ›", the one link style for a run from the thread.
private struct OpenRunLabel: View {
    var title = "Open run"

    var body: some View {
        HStack(spacing: 2) {
            Text(title)
            Image(systemName: "chevron.right").imageScale(.small)
        }
        .font(.footnote.weight(.medium))
        .foregroundStyle(Color.emberText)
        .frame(minHeight: 44)
        .contentShape(Rectangle())
    }
}

// MARK: - B. notices (errors, approvals from background work, info)

private struct SystemRow: View {
    let item: LaneItem
    let ctl: LaneState.Control
    let lane: ChatController

    private var isError: Bool { item.system?.tone == .error }

    private var icon: String {
        guard let sys = item.system else { return "info.circle" }
        if sys.tone == .error { return "exclamationmark.triangle.fill" }
        if sys.approval != nil { return "checkmark.shield" }
        if sys.runId != nil { return "cloud" }
        return "info.circle"
    }

    var body: some View {
        let sys = item.system
        let content = VStack(alignment: .leading, spacing: 8) {
            HStack(alignment: .firstTextBaseline, spacing: 6) {
                Image(systemName: icon)
                    .foregroundStyle(isError ? Color.bad : Color.secondary)
                    .frame(width: 16)
                    .accessibilityHidden(true)
                Text(item.entry.text).font(.footnote).foregroundStyle(isError ? Color.bad : Color.secondary)
                    .fixedSize(horizontal: false, vertical: true)
                if let runId = sys?.runId, sys?.approval == nil {
                    NavigationLink(value: Route.run(runId)) { OpenRunLabel(title: "Open") }
                        .buttonStyle(.borderless)
                }
            }
            if isError, item.key.hasPrefix("err-"), let last = ctl.lastUserId, !ctl.busy {
                ActButton {
                    try await lane.redo(last)
                } label: {
                    Label("Retry", systemImage: "arrow.clockwise").font(.subheadline.weight(.semibold))
                }
                .buttonStyle(.bordered)
                .controlSize(.regular)
            }
            if let approval = sys?.approval {
                ApprovalCard(approval: approval, lane: lane)
            }
        }
        if isError {
            content.card(tone: .bad)
        } else {
            content.frame(maxWidth: .infinity, alignment: .leading)
        }
    }
}

// MARK: - C. your message

private struct UserMessageView: View {
    @Environment(AppModel.self) private var app
    let item: LaneItem
    let ctl: LaneState.Control
    let lane: ChatController
    let actions: ItemActions

    private static let shape = UnevenRoundedRectangle(
        topLeadingRadius: Radius.bubble, bottomLeadingRadius: Radius.bubble,
        bottomTrailingRadius: Radius.bubbleTail, topTrailingRadius: Radius.bubble, style: .continuous)

    var body: some View {
        VStack(alignment: .trailing, spacing: 6) {
            bubble
                .contentShape(.contextMenuPreview, Self.shape)
                .contextMenu { menu }
                .accessibilityElement(children: .combine)
                .accessibilityLabel(accessibilityText)
                .accessibilityIdentifier("thread.message")
                .accessibilityActions { a11yActions }
                .frame(maxWidth: .infinity, alignment: .trailing)
                .containerRelativeFrame(.horizontal, alignment: .trailing) { w, _ in w * 0.8 }

            ForEach(Array(images.enumerated()), id: \.offset) { _, i in
                attachmentThumb(i)
            }

            if let failed = item.failed {
                HStack(spacing: 4) {
                    Label("Not sent", systemImage: "exclamationmark.circle.fill")
                        .font(.footnote.weight(.medium))
                        .foregroundStyle(Color.bad)
                        .accessibilityLabel("Not sent: \(failed)")
                    Button { lane.retry(item) } label: {
                        Text("Retry").font(.footnote.weight(.semibold)).padding(.horizontal, 8).hitTarget()
                    }
                    .buttonStyle(.borderless)
                    .tint(Color.emberText)
                }
            }
        }
        .frame(maxWidth: .infinity, alignment: .trailing)
        .opacity(item.pending ? 0.55 : 1)
        .motion(Motion.fade, value: item.pending)
    }

    /// The images attached, shown as thumbnails under the bubble once sent.
    private var images: [Int] {
        guard !item.pending, item.failed == nil else { return [] }
        return (item.entry.attachments ?? []).indices.filter { item.entry.attachments?[$0].type == "image" }
    }

    private var bubble: some View {
        let e = item.entry
        return VStack(alignment: .leading, spacing: 6) {
            if !e.text.isEmpty {
                Text(e.text).fixedSize(horizontal: false, vertical: true)
            }
            ForEach(Array((e.attachments ?? []).enumerated()), id: \.offset) { i, a in
                if a.type != "image" || item.pending || item.failed != nil {
                    fileRow(a, index: i)
                }
            }
        }
        .padding(.horizontal, 14).padding(.vertical, 10)
        .foregroundStyle(Color.onYou)
        .background(Color.you, in: Self.shape)
    }

    @ViewBuilder private func fileRow(_ a: PublicAttachment, index: Int) -> some View {
        let label = Label(a.name, systemImage: a.type == "image" ? "photo" : a.type == "pdf" ? "doc.richtext" : "doc.text")
            .font(.footnote)
            .lineLimit(1)
        if item.pending || item.failed != nil {
            label
        } else {
            Button { actions.openAttachment(item.entry, index) } label: {
                label.underline().frame(minHeight: 32).contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .zoomSource(id: AttachmentRef(entry: item.entry, index: index).zoomID)
            .accessibilityHint("Opens the attachment")
        }
    }

    private func attachmentThumb(_ i: Int) -> some View {
        let name = item.entry.attachments?[i].name ?? "Image"
        return Button { actions.openAttachment(item.entry, i) } label: {
            AttachmentThumbnail(chatId: lane.chatId, entryId: item.entry.id, index: i)
        }
        .buttonStyle(.plain)
        .zoomSource(id: AttachmentRef(entry: item.entry, index: i).zoomID)
        .accessibilityLabel("Image: \(name)")
        .accessibilityHint("Opens the image")
    }

    private var accessibilityText: String {
        let e = item.entry
        var s = "You, \(spokenTime(e.at)): \(e.text)"
        let n = e.attachments?.count ?? 0
        if n > 0 { s += ", \(n) attachment\(n == 1 ? "" : "s")" }
        if item.pending { s += ", sending" }
        return s
    }

    @ViewBuilder private var menu: some View {
        let e = item.entry
        if !e.text.isEmpty {
            Button { Clipboard.copy(e.text, app) } label: { Label("Copy", systemImage: "doc.on.doc") }
        }
        if !item.pending, item.failed == nil, !ctl.busy {
            Button { actions.edit(item, ctl.after) } label: { Label("Edit and resend", systemImage: "pencil") }
        }
        if !e.text.isEmpty {
            Button { actions.selectText(e.text) } label: { Label("Select text", systemImage: "selection.pin.in.out") }
        }
    }

    @ViewBuilder private var a11yActions: some View {
        let e = item.entry
        if !e.text.isEmpty {
            Button("Copy") { Clipboard.copy(e.text, app) }
        }
        if !item.pending, item.failed == nil, !ctl.busy {
            Button("Edit and resend") { actions.edit(item, ctl.after) }
        }
    }
}

/// An image you sent, downloaded with your token, at a fixed 160 x 120 so the thread never jumps when it loads.
private struct AttachmentThumbnail: View {
    @Environment(AppModel.self) private var app
    let chatId: String
    let entryId: String
    let index: Int
    @State private var image: UIImage?
    @State private var failed = false

    private static let cache = NSCache<NSString, UIImage>()
    private var key: NSString { "\(chatId)/\(entryId)#\(index)" as NSString }

    var body: some View {
        ZStack {
            Color.surface
            if let image {
                Image(uiImage: image).resizable().scaledToFill().transition(.opacity)
            } else {
                Image(systemName: failed ? "photo.badge.exclamationmark" : "photo")
                    .font(.title2).foregroundStyle(.tertiary)
            }
        }
        .frame(width: 160, height: 120)
        .clipShape(.forge(14))
        .overlay(RoundedRectangle.forge(14).strokeBorder(Color(.separator).opacity(0.5), lineWidth: 0.5))
        .motion(Motion.fade, value: image != nil)
        .task(id: key) { await load() }
    }

    private func load() async {
        if let hit = Self.cache.object(forKey: key) { image = hit; return }
        do {
            let (data, _) = try await app.api.attachment(chatId: chatId, entryId: entryId, index: index)
            guard let ui = UIImage(data: data), let small = await ui.byPreparingThumbnail(ofSize: CGSize(width: 480, height: 360)) else {
                failed = true
                return
            }
            Self.cache.setObject(small, forKey: key)
            image = small
        } catch {
            failed = true
        }
    }
}

// MARK: - D. a handoff

private struct HandoffRow: View {
    @Environment(AppModel.self) private var app
    @Environment(\.accessibilityReduceMotion) private var reduce
    let entry: Entry
    @State private var appeared = false

    /// Handed over just now (not loaded from history): the hairlines grow in and a soft tap plays.
    private var live: Bool {
        guard let d = Format.date(entry.at) else { return false }
        return Date().timeIntervalSince(d) < 30
    }

    var body: some View {
        let from = app.bot(entry.botId)
        let to = app.bot(entry.toBotId)
        let grown = appeared || reduce || !live
        HStack(spacing: 10) {
            hairline.scaleEffect(x: grown ? 1 : 0, anchor: .trailing)
            HStack(spacing: 6) {
                if let from { Avatar(bot: from, size: .xs) }
                Text(from?.name ?? "A bot")
                Image(systemName: "arrow.right").imageScale(.small)
                if let to { Avatar(bot: to, size: .xs) }
                Text(to?.name ?? "another bot")
            }
            .font(.footnote.weight(.medium))
            .foregroundStyle(.secondary)
            .lineLimit(1)
            .fixedSize()
            hairline.scaleEffect(x: grown ? 1 : 0, anchor: .leading)
        }
        .padding(.vertical, 2)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("\(from?.name ?? "A bot") handed over to \(to?.name ?? "another bot")")
        .sensoryFeedback(.handoff, trigger: appeared) { _, new in new && live }
        .onAppear {
            guard !appeared else { return }
            withMotion(Motion.smooth) { appeared = true }
        }
    }

    private var hairline: some View {
        Rectangle().fill(Color(.separator)).frame(height: 0.5).frame(maxWidth: .infinity)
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
                Image(systemName: "cloud").foregroundStyle(.secondary).frame(width: 16).accessibilityHidden(true)
                Text(plain(entry.text)).font(.footnote).foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
                Spacer(minLength: 0)
                if let runId = entry.runId {
                    NavigationLink(value: Route.run(runId)) { OpenRunLabel() }
                        .buttonStyle(.borderless)
                }
            }
            MarkdownText(text: report)
                .frame(maxHeight: long && !whole ? 190 : nil, alignment: .top)
                .clipped()
                .mask {
                    LinearGradient(stops: [.init(color: .black, location: 0),
                                           .init(color: .black, location: long && !whole ? 0.6 : 1),
                                           .init(color: long && !whole ? .clear : .black, location: 1)],
                                   startPoint: .top, endPoint: .bottom)
                }
            if long {
                Button {
                    withMotion(Motion.smooth) { whole.toggle() }
                } label: {
                    Label(whole ? "Show less" : "Show more", systemImage: "chevron.down")
                        .labelStyle(ChevronLast(open: whole))
                        .font(.footnote.weight(.medium))
                        .foregroundStyle(Color.emberText)
                        .frame(minHeight: 44)
                        .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
            }
        }
        .card()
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
            Image(systemName: entry.kind == "goal" ? "target" : entry.runId != nil ? "cloud" : "info.circle")
                .foregroundStyle(entry.kind == "goal" ? Color.emberText : Color.secondary)
                .frame(width: 16)
                .accessibilityHidden(true)
            Text(entry.runId != nil ? plain(entry.text) : entry.text)
                .font(.footnote).foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)
            if let runId = entry.runId {
                NavigationLink(value: Route.run(runId)) { OpenRunLabel() }
                    .buttonStyle(.borderless)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

// MARK: - G. a bot's reply

private struct BotReplyView: View {
    @Environment(AppModel.self) private var app
    @Environment(\.scenePhase) private var scenePhase
    @Environment(\.dynamicTypeSize) private var typeSize
    let item: LaneItem
    let ctl: LaneState.Control
    let place: ItemPlace
    let lane: ChatController
    let actions: ItemActions
    @ScaledMetric(relativeTo: .body) private var scale: CGFloat = 1

    var body: some View {
        let e = item.entry
        let bot = app.bot(e.botId)
        let id = bot?.id ?? item.bot?.id ?? e.botId ?? "bot"
        let name = bot?.name ?? item.bot?.name ?? "Bot"
        HStack(alignment: .top, spacing: 10) {
            if place.grouped {
                // continues the group above: the avatar's column stays empty so text lines up
                Color.clear.frame(width: Avatar.Size.md.side * min(scale, 1.35), height: 1)
            } else {
                avatar(bot: bot, id: id, emoji: bot?.emoji ?? item.bot?.emoji ?? "🤖", name: name)
            }
            VStack(alignment: .leading, spacing: 8) {
                if !place.grouped || item.stopped {
                    header(id: id, name: name)
                }
                let steps = item.shownSteps
                if !steps.isEmpty { StepList(steps: steps) }
                ForEach(item.approvals) { a in ApprovalCard(approval: a, lane: lane) }
                textSlot(name: name)
                if item.live, let status = item.status, status != "thinking" {
                    HStack(spacing: 6) {
                        ProgressView().controlSize(.mini)
                        Text(status.capitalizedFirst + "…")
                            .font(.footnote).foregroundStyle(.secondary)
                            .contentTransition(.opacity)
                    }
                    .accessibilityElement(children: .combine)
                    .motion(Motion.snappy, value: item.status)
                }
                if !item.live, let ask = e.ask, ctl.answerable, !ctl.busy {
                    AskChips(ask: ask, lane: lane)
                        .transition(.opacity)
                }
                if !item.live, ctl.latest {
                    ReplyActions(item: item, ctl: ctl, lane: lane, actions: actions)
                        .transition(.opacity)
                }
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .motion(Motion.fade, value: item.live)
        .motion(Motion.fade, value: e.text.isEmpty)
        .sensoryFeedback(.firstToken, trigger: e.text.isEmpty) { old, new in
            old && !new && item.live && scenePhase == .active
        }
    }

    @ViewBuilder private func avatar(bot: Bot?, id: String, emoji: String, name: String) -> some View {
        let tile = Avatar(id: id, emoji: emoji, size: .md)
        if let bot {
            NavigationLink(value: Route.bot(bot.id)) {
                if place.zoomAvatar { tile.zoomSource(id: "bot-\(bot.id)") } else { tile }
            }
            .buttonStyle(.plain)
            .accessibilityLabel("\(name)'s settings")
        } else {
            tile
        }
    }

    private func header(id: String, name: String) -> some View {
        HStack(spacing: 6) {
            BotName(id: id, name: name)
            if ctl.latest && !item.live && !typeSize.isAccessibilitySize {
                Text(Format.ago(item.entry.at)).font(.caption).foregroundStyle(.secondary)
                    .accessibilityHidden(true)
            }
            if item.stopped { Pill("Stopped", icon: "stop.fill") }
        }
    }

    /// The reply's text, or the typing dots in the same place until the first words arrive.
    @ViewBuilder private func textSlot(name: String) -> some View {
        let e = item.entry
        if !e.text.isEmpty {
            MarkdownText(text: e.text, streaming: item.live)
                .environment(\.markdownSelectable, false)
                .contentShape(.contextMenuPreview, .forge(Radius.field))
                .contextMenu { menu }
                .accessibilityElement(children: .combine)
                .accessibilityLabel("\(name), \(spokenTime(e.at)): \(e.text)")
                .accessibilityIdentifier("thread.message")
                .accessibilityAddTraits(item.live ? .updatesFrequently : [])
                .accessibilityActions { a11yActions }
                .transition(.opacity)
        } else if item.live, item.status == nil || item.status == "thinking", item.approvals.isEmpty {
            TypingDots(name: name).transition(.opacity)
        }
    }

    @ViewBuilder private var menu: some View {
        let e = item.entry
        let rating = app.ratings[e.id] ?? 0
        Section(spokenTime(e.at).capitalizedFirst) {
            Button { Clipboard.copy(e.text, app) } label: { Label("Copy", systemImage: "doc.on.doc") }
            Button { actions.selectText(e.text) } label: { Label("Select text", systemImage: "selection.pin.in.out") }
            ShareLink(item: e.text) { Label("Share", systemImage: "square.and.arrow.up") }
        }
        if e.canRate, !item.live {
            Section {
                Button { Rating.set(rating == 1 ? 0 : 1, for: item, lane: lane, app: app) } label: {
                    Label("Good reply", systemImage: rating == 1 ? "hand.thumbsup.fill" : "hand.thumbsup")
                }
                Button { Rating.set(rating == -1 ? 0 : -1, for: item, lane: lane, app: app) } label: {
                    Label("Bad reply", systemImage: rating == -1 ? "hand.thumbsdown.fill" : "hand.thumbsdown")
                }
                Button { actions.teach(item) } label: { Label("Teach a better answer", systemImage: "pencil") }
            }
        }
        if ctl.latest && !ctl.busy {
            Button { Task { await app.perform { try await lane.redo(e.id) } } } label: {
                Label("Answer again", systemImage: "arrow.clockwise")
            }
        }
    }

    @ViewBuilder private var a11yActions: some View {
        let e = item.entry
        Button("Copy") { Clipboard.copy(e.text, app) }
        if e.canRate, !item.live {
            Button("Good reply") { Rating.set(1, for: item, lane: lane, app: app) }
            Button("Bad reply") { Rating.set(-1, for: item, lane: lane, app: app) }
            Button("Teach a better answer") { actions.teach(item) }
        }
    }
}

/// Rating a reply: saved on this device and sent as feedback; the first rating ever says what it does.
@MainActor
private enum Rating {
    static func set(_ value: Int, for item: LaneItem, lane: ChatController, app: AppModel) {
        let e = item.entry
        app.ratings[e.id] = value
        if value != 0, !UserDefaults.standard.bool(forKey: "forge.ratedOnce") {
            UserDefaults.standard.set(true, forKey: "forge.ratedOnce")
            app.show("Thanks. The bot will learn from this.", kind: .success)
        }
        let chatId = lane.chatId
        Task {
            await app.perform { try await app.api.feedback(messageId: e.id, chatId: chatId, botId: e.botId, rating: value) }
        }
    }
}

/// Under the latest reply only: 👍 / 👎, teach, copy and answer again. Everything else is in the context menu.
private struct ReplyActions: View {
    @Environment(AppModel.self) private var app
    let item: LaneItem
    let ctl: LaneState.Control
    let lane: ChatController
    let actions: ItemActions

    var body: some View {
        let e = item.entry
        let rating = app.ratings[e.id] ?? 0
        HStack(spacing: 4) {
            if e.canRate && !e.text.isEmpty {
                Button { Rating.set(rating == 1 ? 0 : 1, for: item, lane: lane, app: app) } label: {
                    Image(systemName: rating == 1 ? "hand.thumbsup.fill" : "hand.thumbsup")
                        .foregroundStyle(rating == 1 ? Color.emberText : Color.secondary)
                        .symbolEffect(.bounce, value: rating == 1)
                        .hitTarget()
                }
                .accessibilityLabel("Good reply")
                .accessibilityAddTraits(rating == 1 ? .isSelected : [])
                Button { Rating.set(rating == -1 ? 0 : -1, for: item, lane: lane, app: app) } label: {
                    Image(systemName: rating == -1 ? "hand.thumbsdown.fill" : "hand.thumbsdown")
                        .foregroundStyle(rating == -1 ? Color.emberText : Color.secondary)
                        .symbolEffect(.bounce, value: rating == -1)
                        .hitTarget()
                }
                .accessibilityLabel("Bad reply")
                .accessibilityAddTraits(rating == -1 ? .isSelected : [])
                Button { actions.teach(item) } label: { Image(systemName: "pencil").hitTarget() }
                    .accessibilityLabel("Teach a better answer")
            }
            if !e.text.isEmpty {
                Button { Clipboard.copy(e.text, app) } label: { Image(systemName: "doc.on.doc").hitTarget() }
                    .accessibilityLabel("Copy")
            }
            if ctl.latest && !ctl.busy {
                ActButton {
                    try await lane.redo(e.id)
                } label: {
                    Image(systemName: "arrow.clockwise").hitTarget()
                }
                .accessibilityLabel("Answer again")
            }
        }
        .font(.body)
        .foregroundStyle(.secondary)
        .buttonStyle(.plain)
        .padding(.leading, -12) // the first target's padding lines its glyph up with the text
        .motion(Motion.snappy, value: rating)
    }
}

/// One chip per answer the bot offered (ask_user); a tap sends it. The chosen one keeps a checkmark and the
/// others fade until your message arrives.
private struct AskChips: View {
    let ask: AskUser
    let lane: ChatController
    @State private var chosen: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            FlowLayout(spacing: 8) {
                ForEach(ask.options, id: \.self) { option in
                    if chosen == nil || chosen == option {
                        Button {
                            guard chosen == nil else { return }
                            withMotion(Motion.snappy) { chosen = option }
                            lane.send(option)
                        } label: {
                            HStack(spacing: 4) {
                                if chosen == option { Image(systemName: "checkmark").transition(.opacity) }
                                Text(option)
                            }
                            .font(.subheadline)
                        }
                        .chipButton()
                        .transition(.opacity)
                    }
                }
            }
            if ask.other && chosen == nil {
                Text("or type your own answer below").font(.caption).foregroundStyle(.secondary)
            }
        }
        .sensoryFeedback(.selection, trigger: chosen)
        .accessibilityElement(children: .contain)
        .accessibilityLabel(ask.question)
    }
}

/// The dots in a reply's place until its first words arrive: one line of body text tall, so the words replace them
/// without a jump. Still under Reduce Motion.
private struct TypingDots: View {
    let name: String
    @Environment(\.accessibilityReduceMotion) private var reduce
    @ScaledMetric(relativeTo: .body) private var line: CGFloat = 22

    var body: some View {
        Image(systemName: "ellipsis")
            .font(.title3.weight(.bold))
            .foregroundStyle(.secondary)
            .symbolEffect(.variableColor.iterative.dimInactiveLayers.nonReversing, options: .repeating, isActive: !reduce)
            .frame(height: line, alignment: .leading)
            .accessibilityLabel("\(name) is typing")
    }
}

// MARK: - steps and approvals

/// A reply's steps. More than three fold into one summary row ("Used 6 tools · 1 running"); the step running now
/// stays in sight beneath it.
private struct StepList: View {
    let steps: [LiveStep]
    @State private var open = false

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            if steps.count <= 3 {
                ForEach(Array(steps.enumerated()), id: \.offset) { _, s in StepRow(step: s) }
            } else {
                let running = steps.filter(\.running).count
                Button {
                    withMotion(Motion.snappy) { open.toggle() }
                } label: {
                    HStack(spacing: 6) {
                        Image(systemName: "wrench.and.screwdriver").frame(width: 16).foregroundStyle(.secondary)
                        Text("Used \(steps.count) tools" + (running > 0 ? " · \(running) running" : ""))
                            .font(.footnote)
                            .contentTransition(.numericText(value: Double(steps.count)))
                        Spacer(minLength: 4)
                        Image(systemName: "chevron.right").font(.caption2.weight(.semibold))
                            .rotationEffect(.degrees(open ? 90 : 0)).foregroundStyle(.secondary)
                    }
                    .frame(minHeight: 44)
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .accessibilityLabel("Used \(steps.count) tools" + (running > 0 ? ", \(running) running" : ""))
                .accessibilityValue(open ? "Shown" : "Hidden")
                .accessibilityHint(open ? "Hides the steps" : "Shows every step")
                .motion(Motion.snappy, value: steps.count)
                if open {
                    ForEach(Array(steps.enumerated()), id: \.offset) { _, s in
                        StepRow(step: s).transition(.opacity.combined(with: .move(edge: .top)))
                    }
                } else if let i = steps.lastIndex(where: \.running) {
                    StepRow(step: steps[i]).transition(.opacity)
                }
            }
        }
        .clipped()
    }
}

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
                if expandable { withMotion(Motion.snappy) { open.toggle() } }
            } label: {
                HStack(spacing: 6) {
                    Image(systemName: ToolLabels.symbol(for: step)).frame(width: 16).foregroundStyle(.secondary)
                    Text(label)
                        .font(isCommand ? .footnote.monospaced() : .footnote)
                        .lineLimit(1).truncationMode(.tail)
                    Spacer(minLength: 4)
                    end
                    if expandable {
                        Image(systemName: "chevron.right").font(.caption2.weight(.semibold))
                            .rotationEffect(.degrees(open ? 90 : 0)).foregroundStyle(.secondary)
                    }
                }
                .frame(minHeight: expandable ? 44 : 28)
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .disabled(!expandable)
            .accessibilityElement(children: .ignore)
            .accessibilityLabel(spoken)
            .accessibilityValue(step.running ? "Running" : "")
            .accessibilityAddTraits(expandable ? .isButton : [])
            .accessibilityHint(expandable ? (open ? "Hides the output" : "Shows the output") : "")
            if open {
                ScrollView(.horizontal, showsIndicators: false) {
                    Text(step.output.map { $0.isEmpty ? "(no output)" : $0 } ?? (step.running ? "…" : "(no output kept)"))
                        .font(.caption.monospaced())
                        .textSelection(.enabled)
                        .padding(10)
                }
                .frame(maxHeight: 260)
                .background(Color.surfaceSunk, in: .forge(Radius.field))
                .transition(.opacity.combined(with: .scale(scale: 0.98, anchor: .top)))
            }
        }
        .motion(Motion.snappy, value: step.running)
    }

    /// "Ran command ls -la, succeeded" / "failed with exit 1".
    private var spoken: String {
        let what = isCommand ? "Command \(label)" : label
        guard !step.running else { return what }
        guard let exit = step.exit else { return isCommand ? "Ran command \(label)" : label }
        return exit == 0 ? (isCommand ? "Ran command \(label), succeeded" : "\(label), succeeded") : "\(what), failed with exit \(exit)"
    }

    @ViewBuilder private var end: some View {
        if step.running {
            ProgressView().controlSize(.mini).transition(.opacity)
        } else if let exit = step.exit {
            if exit == 0 {
                Image(systemName: "checkmark").font(.caption2.bold()).foregroundStyle(Color.ok)
                    .transition(.scale(scale: 0.5).combined(with: .opacity))
            } else {
                Text("exit \(exit)").font(.caption2.monospaced()).foregroundStyle(Color.bad)
                    .transition(.opacity)
            }
        }
    }
}

/// A live approval in the thread, on the shared `ApprovalCard`.
extension ApprovalCard where Footer == EmptyView {
    init(approval: LiveApproval, lane: ChatController) {
        let decision: Decision = switch approval.state {
        case .pending: .pending
        case .allowed: .allowed
        case .denied: .denied
        case .error: .failed(approval.error ?? "Couldn't decide")
        }
        self.init(title: "Allow this?", detail: approval.reason, command: approval.command, decision: decision) { allow in
            await lane.decide(approval.id, allow: allow)
        }
    }
}
