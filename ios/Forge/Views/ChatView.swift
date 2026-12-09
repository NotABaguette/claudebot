import SwiftUI
import UIKit
import ForgeCore

struct ChatView: View {
    @Environment(AppModel.self) private var model
    let chatId: String

    @State private var showLibrary = false
    @State private var showCloud = false
    @State private var showLoops = false
    @State private var showVoice = false
    @State private var editingGoal = false
    @State private var goalDraft = ""
    @State private var correcting: ThreadEntry?
    @State private var correction = ""
    @State private var editingRepo = false
    @State private var repoDraft = ""
    @State private var showTerminal = false
    @State private var askingPort = false
    @State private var portDraft = "3000"
    @State private var preview: PreviewLink?
    @State private var confirmReset = false
    @State private var openRun: RunLink?
    @State private var teaching: ThreadEntry?
    @State private var showGoals = false

    var body: some View {
        let meta = model.chat(chatId)
        let entries = model.thread(chatId)
        let live = model.liveReplies(in: chatId)
        ScrollView {
            LazyVStack(alignment: .leading, spacing: 14) {
                if entries.isEmpty && live.isEmpty, let meta { Intro(chat: meta.info) }
                ForEach(entries) { e in
                    EntryRow(entry: e, chatId: chatId, onCorrect: { correcting = e }, onTeach: { teaching = e }, onOpenRun: { openRun = RunLink(id: $0) })
                }
                ForEach(live) { r in LiveRow(reply: r) }
            }
            .padding(.horizontal)
            .padding(.vertical, 12)
        }
        .defaultScrollAnchor(.bottom)
        .defaultScrollAnchor(.bottom, for: .sizeChanges)
        .scrollDismissesKeyboard(.interactively)
        .safeAreaInset(edge: .top, spacing: 0) {
            if let meta, meta.info.isGroup || meta.info.goal != nil {
                GoalBar(goal: meta.info.goal) {
                    goalDraft = meta.info.goal ?? ""
                    editingGoal = true
                }
            }
        }
        .safeAreaInset(edge: .bottom, spacing: 0) {
            Composer(chatId: chatId, onVoice: { showVoice = true })
        }
        .navigationTitle(meta?.info.title ?? "Chat")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .principal) {
                VStack(spacing: 0) {
                    Text(meta?.info.title ?? "Chat").font(.headline).lineLimit(1)
                    Text(model.members(of: chatId).map { "\($0.emoji) \($0.name)" }.joined(separator: "  "))
                        .font(.caption2).foregroundStyle(.secondary).lineLimit(1)
                }
            }
            ToolbarItem(placement: .topBarTrailing) {
                Menu {
                    Button { showLibrary = true } label: { Label("Library", systemImage: "books.vertical") }
                    Button { showCloud = true } label: { Label("Background run", systemImage: "cloud") }
                    Button { showLoops = true } label: { Label("Loop mode", systemImage: "repeat") }
                    Button { goalDraft = meta?.info.goal ?? ""; editingGoal = true } label: { Label("Lock goal", systemImage: "scope") }
                    Button { showGoals = true } label: { Label("Standing goals", systemImage: "target") }
                    Button { showVoice = true } label: { Label("Voice mode", systemImage: "waveform") }
                    Button { repoDraft = meta?.info.repo?.url ?? ""; editingRepo = true } label: { Label("Project repo", systemImage: "arrow.triangle.branch") }
                    Section("Team machine") {
                        Button { showTerminal = true } label: { Label("Terminal", systemImage: "terminal") }
                        Button { askingPort = true } label: { Label("Open preview…", systemImage: "safari") }
                        Button(role: .destructive) { confirmReset = true } label: { Label("Restart machine", systemImage: "arrow.counterclockwise") }
                    }
                    Divider()
                    Button { model.wrapUp(chatId: chatId) } label: { Label("Wrap up & learn", systemImage: "brain") }
                } label: { Image(systemName: "ellipsis.circle") }
            }
        }
        .sheet(isPresented: $showLibrary) { NavigationStack { LibraryView(chatId: chatId) } }
        .sheet(isPresented: $showCloud) { NavigationStack { CloudRunStartView(chatId: chatId) } }
        .sheet(item: $openRun) { r in NavigationStack { CloudRunView(chatId: chatId, runId: r.id) } }
        // while background work is going, pull its results every 10 s (pushes and foregrounding also sync)
        .task(id: model.hasActiveRuns) {
            while model.hasActiveRuns && !Task.isCancelled {
                try? await Task.sleep(for: .seconds(10))
                if Task.isCancelled { break }
                await model.syncFeed()
            }
        }
        .sheet(isPresented: $showLoops) { NavigationStack { LoopHubView(chatId: chatId) } }
        .sheet(isPresented: $showGoals) { NavigationStack { GoalsView(chatId: chatId) } }
        .sheet(item: $teaching) { e in NavigationStack { TeachView(entry: e, chatId: chatId) } }
        .fullScreenCover(isPresented: $showVoice) { VoiceView(chatId: chatId) }
        .fullScreenCover(isPresented: $showTerminal) { TerminalScreen(chatId: chatId) }
        .sheet(item: $preview) { p in SafariView(url: p.url).ignoresSafeArea() }
        .alert("Open a preview", isPresented: $askingPort) {
            TextField("Port", text: $portDraft).keyboardType(.numberPad)
            Button("Open") {
                guard let port = Int(portDraft), (1...65535).contains(port) else { model.banner = "Enter a port from 1 to 65535."; return }
                Task { if let url = await model.previewURL(chatId: chatId, port: port) { preview = PreviewLink(url: url) } }
            }
            Button("Cancel", role: .cancel) {}
        } message: {
            Text("Opens a server a bot started on the team machine (e.g. a dev server on port 3000). The link works for 12 hours.")
        }
        .confirmationDialog("Restart the team machine?", isPresented: $confirmReset, titleVisibility: .visible) {
            Button("Restart", role: .destructive) { model.resetMachine(chatId: chatId) }
        } message: {
            Text("Stops everything running on it and starts a fresh container. Files in /workspace and memories are kept.")
        }
        .alert("Lock a goal", isPresented: $editingGoal) {
            TextField("e.g. Launch the landing page by Friday", text: $goalDraft)
            Button("Lock") { model.setGoal(goalDraft, chatId: chatId) }
            if meta?.info.goal != nil { Button("Clear", role: .destructive) { model.setGoal("", chatId: chatId) } }
            Button("Cancel", role: .cancel) {}
        } message: {
            Text("Every bot works toward this one outcome and flags anything off-goal.")
        }
        .alert("Project repo", isPresented: $editingRepo) {
            TextField("https://github.com/owner/repo", text: $repoDraft)
                .textInputAutocapitalization(.never).autocorrectionDisabled()
            Button("Save") { model.setRepo(repoDraft, chatId: chatId) }
            Button("Cancel", role: .cancel) {}
        } message: {
            Text("The team machine clones this repo into /workspace/repo. Bots work on forge/ branches, never the default branch, and pushing asks you first. Leave empty to remove.")
        }
        .alert("What should it have done?", isPresented: Binding(get: { correcting != nil }, set: { if !$0 { correcting = nil } })) {
            TextField("Correction (optional)", text: $correction)
            Button("Send") {
                if let e = correcting { model.rate(e, chatId: chatId, rating: -1, correction: correction) }
                correction = ""
            }
            Button("Cancel", role: .cancel) { correction = "" }
        } message: {
            Text("Corrections teach the team. The Coach turns them into memories and better skills.")
        }
    }
}

private struct Intro: View {
    @Environment(AppModel.self) private var model
    let chat: ChatInfo

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            ForEach(chat.botIds.compactMap { model.bot($0) }) { b in
                HStack(alignment: .top) {
                    Text(b.emoji).font(.title2)
                    VStack(alignment: .leading) {
                        HStack {
                            Text(b.name).bold()
                            if chat.isGroup && chat.effectiveLeadId == b.id { Text("LEAD").font(.caption2.bold()).foregroundStyle(.tint) }
                        }
                        Text(b.role).font(.caption).foregroundStyle(.secondary)
                    }
                }
            }
            Text(chat.isGroup ? "Tell the team what to build. The Lead plans and hands off; @mention a bot to talk to it directly, or @everyone." : "Tell it what to build.")
                .font(.callout).foregroundStyle(.secondary)
                .padding(.top, 4)
        }
        .padding()
        .background(.quaternary.opacity(0.4), in: RoundedRectangle(cornerRadius: 16))
    }
}

struct GoalBar: View {
    let goal: String?
    let onEdit: () -> Void

    var body: some View {
        Button(action: onEdit) {
            HStack(spacing: 8) {
                Image(systemName: "scope")
                Text(goal ?? "Lock a goal for the team").lineLimit(1)
                Spacer()
                Image(systemName: "pencil").font(.caption)
            }
            .font(.subheadline.weight(goal == nil ? .regular : .semibold))
            .foregroundStyle(goal == nil ? Color.secondary : Color.primary)
            .padding(.horizontal, 14).padding(.vertical, 8)
            .frame(maxWidth: .infinity)
            .background(.bar)
        }
        .buttonStyle(.plain)
    }
}

struct EntryRow: View {
    @Environment(AppModel.self) private var model
    let entry: ThreadEntry
    let chatId: String
    var onCorrect: () -> Void = {}
    var onTeach: () -> Void = {}
    var onOpenRun: (String) -> Void = { _ in }

    var body: some View {
        switch entry.kind {
        case .user: userBubble
        case .bot: botMessage
        case .handoff: HandoffChip(from: model.bot(entry.botId), to: model.bot(entry.toBotId), task: entry.text)
        case .goal:
            Label(entry.text, systemImage: "scope").font(.caption.bold()).foregroundStyle(.tint).frame(maxWidth: .infinity)
        case .note:
            if let runId = entry.runId {
                Button { onOpenRun(runId) } label: {
                    HStack(spacing: 4) {
                        Text(entry.text)
                        Text(model.runStatusLabel(runId)).foregroundStyle(.tertiary)
                        Image(systemName: "chevron.right").font(.caption2)
                    }
                    .font(.caption).foregroundStyle(.secondary).frame(maxWidth: .infinity)
                }
                .buttonStyle(.plain)
            } else {
                Text(entry.text).font(.caption).foregroundStyle(.secondary).frame(maxWidth: .infinity)
            }
        }
    }

    private var userBubble: some View {
        HStack {
            Spacer(minLength: 48)
            VStack(alignment: .trailing, spacing: 6) {
                ForEach(Array(entry.attachments.enumerated()), id: \.offset) { _, a in AttachmentView(attachment: a) }
                if !entry.text.isEmpty {
                    Text(entry.text)
                        .padding(.horizontal, 14).padding(.vertical, 10)
                        .foregroundStyle(.white)
                        .background(Color.accentColor, in: RoundedRectangle(cornerRadius: 18))
                        .textSelection(.enabled)
                }
            }
        }
    }

    private var botMessage: some View {
        let bot = model.bot(entry.botId)
        return VStack(alignment: .leading, spacing: 6) {
            BotHeader(bot: bot, model: entry.turn?.model)
            if let thinking = entry.turn?.thinkingSummary, !thinking.isEmpty {
                ThinkingView(text: thinking, live: false)
            }
            if let messages = entry.turn?.messages {
                let steps = MachineStep.steps(in: messages)
                if !steps.isEmpty { MachineStepsView(steps: steps) }
            }
            MarkdownText(text: entry.text)
            if let citations = entry.turn?.citations, !citations.isEmpty {
                SourcesView(citations: citations)
            }
        }
        .contextMenu {
            Button { UIPasteboard.general.string = entry.text } label: { Label("Copy", systemImage: "doc.on.doc") }
            Button { model.rate(entry, chatId: chatId, rating: 1) } label: { Label("Good", systemImage: "hand.thumbsup") }
            Button { onCorrect() } label: { Label("Needs work", systemImage: "hand.thumbsdown") }
            Button { onTeach() } label: { Label("Edit to teach", systemImage: "pencil.line") }
            if let runId = entry.runId {
                Section("Background result") {
                    Button { model.setOutcome(runId: runId, .good) } label: { Label("Good result", systemImage: "checkmark.seal") }
                    Button { model.setOutcome(runId: runId, .bad) } label: { Label("Bad result", systemImage: "xmark.seal") }
                }
            }
            ShareLink(item: entry.text)
        }
    }
}

struct BotHeader: View {
    let bot: Bot?
    var model: String?

    var body: some View {
        HStack(spacing: 6) {
            Text(bot?.emoji ?? "🤖")
            Text(bot?.name ?? "Bot").font(.subheadline.bold())
            if let model, !model.isEmpty {
                Text(AppModel.modelLabel(model))
                    .font(.caption2).foregroundStyle(.secondary)
                    .padding(.horizontal, 5).padding(.vertical, 1)
                    .background(.quaternary, in: Capsule())
            }
        }
    }
}

struct LiveRow: View {
    @Environment(AppModel.self) private var model
    let reply: LiveReply

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            BotHeader(bot: model.bot(reply.botId), model: reply.model)
            if !reply.thinking.isEmpty && reply.text.isEmpty {
                ThinkingView(text: reply.thinking, live: true)
            }
            ForEach(reply.commands) { c in LiveCommandView(command: c) }
            if reply.text.isEmpty {
                HStack(spacing: 6) {
                    ProgressView().controlSize(.small)
                    Text(reply.activity ?? "…").font(.caption).foregroundStyle(.secondary)
                }
            } else {
                MarkdownText(text: reply.text)
                if let activity = reply.activity {
                    Label(activity, systemImage: "sparkles").font(.caption).foregroundStyle(.secondary)
                }
            }
        }
    }
}

struct HandoffChip: View {
    let from: Bot?
    let to: Bot?
    let task: String
    @State private var expanded = false

    var body: some View {
        Button { withAnimation(.snappy) { expanded.toggle() } } label: {
            HStack(alignment: .top, spacing: 6) {
                Text("\(from?.emoji ?? "🤖") \(from?.name ?? "Bot")").bold()
                Image(systemName: "arrow.right").font(.caption)
                Text("\(to?.emoji ?? "🤖") \(to?.name ?? "Bot")").bold()
                Text(task).lineLimit(expanded ? nil : 1).foregroundStyle(.secondary)
            }
            .font(.caption)
            .padding(.horizontal, 10).padding(.vertical, 6)
            .background(.tint.opacity(0.12), in: Capsule())
            .multilineTextAlignment(.leading)
        }
        .buttonStyle(.plain)
        .frame(maxWidth: .infinity, alignment: .center)
    }
}

struct ThinkingView: View {
    let text: String
    let live: Bool
    @State private var open = false

    var body: some View {
        DisclosureGroup(isExpanded: $open) {
            Text(text).font(.caption).foregroundStyle(.secondary).textSelection(.enabled)
        } label: {
            Label(live ? "Thinking…" : "Thought process", systemImage: "brain").font(.caption).foregroundStyle(.secondary)
        }
        .tint(.secondary)
    }
}

struct SourcesView: View {
    let citations: [Citation]
    var body: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack {
                ForEach(citations, id: \.url) { c in
                    if let url = URL(string: c.url) {
                        Link(destination: url) {
                            Label(c.title.isEmpty ? (url.host ?? c.url) : c.title, systemImage: "link")
                                .lineLimit(1).font(.caption)
                                .padding(.horizontal, 8).padding(.vertical, 4)
                                .background(.quaternary, in: Capsule())
                        }
                    }
                }
            }
        }
    }
}

struct AttachmentView: View {
    let attachment: Attachment
    var body: some View {
        if let img = attachment.thumbnail {
            Image(uiImage: img).resizable().scaledToFit().frame(maxWidth: 220, maxHeight: 220).clipShape(RoundedRectangle(cornerRadius: 14))
        } else {
            Label(attachment.name, systemImage: attachment.kind == .pdf ? "doc.richtext" : "doc.text")
                .font(.caption).padding(8).background(.quaternary, in: RoundedRectangle(cornerRadius: 10))
        }
    }
}

/// Lightweight markdown: fenced code blocks plus inline styling. Fast enough to re-render while streaming.
struct MarkdownText: View {
    let text: String

    enum Block { case text(String), code(lang: String, body: String) }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            ForEach(Array(Self.blocks(text).enumerated()), id: \.offset) { _, block in
                switch block {
                case .text(let s):
                    Text(Self.inline(s)).textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
                case .code(let lang, let body):
                    CodeBlock(lang: lang, code: body)
                }
            }
        }
    }

    static func blocks(_ text: String) -> [Block] {
        var out: [Block] = []
        var buf: [String] = []
        var code: [String]? = nil
        var lang = ""
        func flushText() {
            let s = buf.joined(separator: "\n").trimmingCharacters(in: .newlines)
            if !s.isEmpty { out.append(.text(s)) }
            buf = []
        }
        for line in text.components(separatedBy: "\n") {
            let trimmed = line.trimmingCharacters(in: .whitespaces)
            if trimmed.hasPrefix("```") {
                if let c = code {
                    out.append(.code(lang: lang, body: c.joined(separator: "\n")))
                    code = nil
                } else {
                    flushText()
                    lang = String(trimmed.dropFirst(3))
                    code = []
                }
            } else if code != nil {
                code?.append(line)
            } else {
                buf.append(line)
            }
        }
        if let c = code { out.append(.code(lang: lang, body: c.joined(separator: "\n"))) } // still streaming
        flushText()
        return out
    }

    static func inline(_ s: String) -> AttributedString {
        // headings and bullets as plain styling the inline parser understands
        let lines = s.components(separatedBy: "\n").map { line -> String in
            let t = line.trimmingCharacters(in: .whitespaces)
            if t.hasPrefix("#") {
                let title = t.drop(while: { $0 == "#" }).trimmingCharacters(in: .whitespaces)
                return title.isEmpty ? "" : "**\(title)**"
            }
            let indent = String(line.prefix(while: { $0 == " " }))
            for (marker, symbol) in [("- [ ] ", "☐ "), ("- [x] ", "☑︎ "), ("- ", "• "), ("* ", "• ")] where t.hasPrefix(marker) {
                return indent + symbol + t.dropFirst(marker.count)
            }
            return line
        }
        let joined = lines.joined(separator: "\n")
        let opts = AttributedString.MarkdownParsingOptions(interpretedSyntax: .inlineOnlyPreservingWhitespace, failurePolicy: .returnPartiallyParsedIfPossible)
        return (try? AttributedString(markdown: joined, options: opts)) ?? AttributedString(joined)
    }
}

struct CodeBlock: View {
    let lang: String
    let code: String
    @State private var copied = false

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack {
                Text(lang.isEmpty ? "code" : lang).font(.caption2).foregroundStyle(.secondary)
                Spacer()
                Button {
                    UIPasteboard.general.string = code
                    copied = true
                } label: { Image(systemName: copied ? "checkmark" : "doc.on.doc").font(.caption) }
                .buttonStyle(.plain)
            }
            .padding(.horizontal, 10).padding(.vertical, 6)
            ScrollView(.horizontal, showsIndicators: false) {
                Text(code).font(.system(.footnote, design: .monospaced)).textSelection(.enabled).padding(10)
            }
        }
        .background(Color(.secondarySystemBackground), in: RoundedRectangle(cornerRadius: 12))
    }
}

/// A background run to open from a chat note.
struct RunLink: Identifiable, Hashable {
    let id: String
}
