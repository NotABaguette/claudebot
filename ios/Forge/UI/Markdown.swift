import SwiftUI
import UIKit
import ForgeCore

/// Bot output as Markdown, with the web app's rules (ForgeCore `Markdown`): single newlines break, HTML is shown as
/// text, links only for http, https and mailto, images never loaded. Used for replies, run reports, library pages,
/// memory files and the charter.
struct MarkdownText: View {
    let text: String
    /// While a reply streams: parsed incrementally (finished blocks are kept, only the tail is parsed again), no bare
    /// links found, no text selection, and no animation as the text grows.
    var streaming = false
    @State private var cache = MarkdownCache()

    var body: some View {
        MarkdownBlocksView(blocks: cache.blocks(for: text, incremental: streaming), streaming: streaming)
            .transaction { t in if streaming { t.animation = nil } }
    }

    /// One paragraph's inline Markdown, made safe.
    static func inline(_ s: String, linkify: Bool = true) -> AttributedString {
        let opts = AttributedString.MarkdownParsingOptions(interpretedSyntax: .inlineOnlyPreservingWhitespace, failurePolicy: .returnPartiallyParsedIfPossible)
        let source = Markdown.inlineSource(s)
        var a = (try? AttributedString(markdown: source, options: opts)) ?? AttributedString(s)
        // only safe links stay links
        for run in a.runs {
            if let url = run.link, Markdown.safeURL(url.absoluteString) == nil {
                a[run.range].link = nil
            }
        }
        if linkify { linkBareURLs(&a) }
        for run in a.runs where run.link != nil {
            a[run.range].foregroundColor = Color.emberText
            a[run.range].underlineStyle = Text.LineStyle(pattern: .solid)
        }
        return a
    }

    /// GitHub-flavoured Markdown links bare URLs; so do we, outside code.
    private static func linkBareURLs(_ a: inout AttributedString) {
        let plain = String(a.characters)
        guard plain.contains("http"), let detector = try? NSDataDetector(types: NSTextCheckingResult.CheckingType.link.rawValue) else { return }
        let ns = plain as NSString
        for m in detector.matches(in: plain, range: NSRange(location: 0, length: ns.length)) {
            guard let url = m.url, ["http", "https"].contains(url.scheme?.lowercased() ?? ""),
                  let r = Range(m.range, in: plain) else { continue }
            let lower = plain.distance(from: plain.startIndex, to: r.lowerBound)
            let upper = plain.distance(from: plain.startIndex, to: r.upperBound)
            let start = a.characters.index(a.startIndex, offsetBy: lower)
            let end = a.characters.index(a.startIndex, offsetBy: upper)
            let range = start..<end
            if a[range].runs.contains(where: { $0.link != nil || $0.inlinePresentationIntent?.contains(.code) == true }) { continue }
            a[range].link = url
        }
    }
}

/// Remembers the last parse. While text streams in, every block up to the last safe break (a blank line outside a
/// code fence, before a line that can't continue the block above it) is parsed once and kept; only the tail is
/// parsed again on each tick, so a long reply costs the same per tick as a short one.
final class MarkdownCache {
    private var text: String?
    private var blocks: [MDBlock] = []
    /// The part of the text whose blocks are final, and those blocks.
    private var stable = ""
    private var stableBlocks: [MDBlock] = []

    func blocks(for t: String, incremental: Bool) -> [MDBlock] {
        if t == text { return blocks }
        text = t
        guard incremental else {
            stable = ""
            stableBlocks = []
            blocks = Markdown.parse(t)
            return blocks
        }
        if !t.hasPrefix(stable) {
            stable = ""
            stableBlocks = []
        }
        var tail = t.dropFirst(stable.count)
        if let cut = Self.safeBreak(in: tail) {
            let done = String(tail[..<cut])
            stableBlocks += Markdown.parse(done)
            stable += done
            tail = tail[cut...]
        }
        blocks = stableBlocks + Markdown.parse(String(tail))
        return blocks
    }

    /// The start of the last complete line that begins a new top-level block after a blank line, outside any code
    /// fence, and can't continue a list above it (not indented, not a list item). Everything before it parses the
    /// same alone as with the rest.
    static func safeBreak(in s: Substring) -> Substring.Index? {
        var fence: (char: Character, count: Int)?
        var afterBlank = false
        var best: Substring.Index?
        var lineStart = s.startIndex
        while let nl = s[lineStart...].firstIndex(of: "\n") {
            let line = s[lineStart..<nl]
            let trimmed = line.trimmingCharacters(in: .whitespaces)
            let lead = line.prefix { $0 == " " }.count
            if let f = fence {
                if lead < 4, let m = fenceMarker(trimmed), m.char == f.char, m.count >= f.count, m.info.isEmpty { fence = nil }
                afterBlank = false
            } else if trimmed.isEmpty {
                afterBlank = true
            } else {
                if afterBlank, lead == 0, !isListItem(line) { best = lineStart }
                if lead < 4, let m = fenceMarker(trimmed) { fence = (m.char, m.count) }
                afterBlank = false
            }
            lineStart = s.index(after: nl)
        }
        return best
    }

    private static func fenceMarker(_ t: String) -> (char: Character, count: Int, info: String)? {
        guard let c = t.first, c == "`" || c == "~" else { return nil }
        let run = t.prefix { $0 == c }.count
        guard run >= 3 else { return nil }
        return (c, run, t.dropFirst(run).trimmingCharacters(in: .whitespaces))
    }

    private static func isListItem(_ line: Substring) -> Bool {
        line.firstMatch(of: #/^([-*+]|\d{1,9}[.)])( |$)/#) != nil
    }
}

struct MarkdownBlocksView: View {
    let blocks: [MDBlock]
    var streaming = false

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            // Blocks only ever append while streaming, so the offset is a stable id; every block but the last is
            // unchanged and skipped by `.equatable()`.
            ForEach(Array(blocks.enumerated()), id: \.offset) { _, block in
                MarkdownBlockView(block: block, streaming: streaming).equatable()
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

struct MarkdownBlockView: View, Equatable {
    let block: MDBlock
    var streaming = false

    var body: some View {
        switch block {
        case .heading(let level, let text):
            Text(MarkdownText.inline(text, linkify: !streaming))
                .font(level == 1 ? .title3.bold() : level == 2 ? .headline : .subheadline.bold())
                .padding(.top, 2)
                .fixedSize(horizontal: false, vertical: true)
                .accessibilityAddTraits(.isHeader)
        case .paragraph(let text):
            Text(MarkdownText.inline(text, linkify: !streaming))
                .fixedSize(horizontal: false, vertical: true)
                .modifier(Selectable(enabled: !streaming))
        case .code(let lang, let body):
            CodeBlock(lang: lang, code: body, streaming: streaming)
        case .quote(let inner):
            HStack(alignment: .top, spacing: 8) {
                RoundedRectangle.forge(1.5).fill(Color.secondary.opacity(0.4)).frame(width: 3)
                MarkdownBlocksView(blocks: inner, streaming: streaming).foregroundStyle(.secondary)
            }
        case .list(let ordered, let start, let items):
            VStack(alignment: .leading, spacing: 4) {
                ForEach(Array(items.enumerated()), id: \.offset) { i, item in
                    HStack(alignment: .firstTextBaseline, spacing: 6) {
                        Group {
                            if let checked = item.checked {
                                Image(systemName: checked ? "checkmark.square.fill" : "square")
                                    .foregroundStyle(checked ? Color.ok : Color.secondary)
                                    .accessibilityLabel(checked ? "Done" : "Not done")
                            } else if ordered {
                                Text("\(start + i).").monospacedDigit()
                            } else {
                                Text("•").accessibilityHidden(true)
                            }
                        }
                        .foregroundStyle(.secondary)
                        MarkdownBlocksView(blocks: item.blocks, streaming: streaming)
                    }
                }
            }
        case .table(let header, let rows):
            MarkdownTable(header: header, rows: rows, streaming: streaming)
        case .rule:
            Divider().padding(.vertical, 4)
        }
    }
}

/// Text selection on finished text only (it's costly while text streams), and not where a context menu owns the
/// long press (chat replies offer "Select text" there instead).
private struct Selectable: ViewModifier {
    let enabled: Bool
    @Environment(\.markdownSelectable) private var selectable

    func body(content: Content) -> some View {
        if enabled && selectable { content.textSelection(.enabled) } else { content }
    }
}

private struct MarkdownSelectableKey: EnvironmentKey {
    static let defaultValue = true
}

extension EnvironmentValues {
    /// Whether Markdown text can be selected in place (off in the chat thread, where long press opens the
    /// message's context menu).
    var markdownSelectable: Bool {
        get { self[MarkdownSelectableKey.self] }
        set { self[MarkdownSelectableKey.self] = newValue }
    }
}

/// A table: a header row on `surfaceSunk`, sideways scrolling, and a fade at the trailing edge while more columns
/// are hidden there.
private struct MarkdownTable: View {
    let header: [String]
    let rows: [[String]]
    let streaming: Bool
    @State private var more = false

    var body: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            Grid(alignment: .leading, horizontalSpacing: 0, verticalSpacing: 0) {
                GridRow {
                    ForEach(Array(header.enumerated()), id: \.offset) { _, h in
                        cell(Text(MarkdownText.inline(h, linkify: false)).font(.footnote.bold()))
                            .background(Color.surfaceSunk)
                    }
                }
                ForEach(Array(rows.enumerated()), id: \.offset) { i, row in
                    if i > 0 { Divider().gridCellUnsizedAxes(.horizontal) }
                    GridRow {
                        ForEach(Array(row.enumerated()), id: \.offset) { _, text in
                            cell(Text(MarkdownText.inline(text, linkify: !streaming)).font(.footnote))
                        }
                    }
                }
            }
        }
        .onScrollGeometryChange(for: Bool.self) { g in
            g.contentOffset.x + g.containerSize.width < g.contentSize.width - 1
        } action: { _, hidden in
            more = hidden
        }
        .mask {
            HStack(spacing: 0) {
                Rectangle()
                LinearGradient(colors: [.black, more ? .clear : .black], startPoint: .leading, endPoint: .trailing)
                    .frame(width: 28)
            }
        }
        .background(Color.surface, in: .forge(Radius.field))
        .clipShape(.forge(Radius.field))
    }

    private func cell(_ content: some View) -> some View {
        content
            .fixedSize(horizontal: false, vertical: true)
            .padding(.horizontal, 10).padding(.vertical, 6)
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .leading)
    }
}

/// A fenced code block: monospaced, scrolls sideways, with a copy button that confirms for 1.5 s. Long code shows
/// its first 16 lines with "Show all".
struct CodeBlock: View {
    let lang: String
    let code: String
    var streaming = false
    @State private var copies = 0
    @State private var copied = false
    @State private var whole = false

    private static let cap = 16

    var body: some View {
        let lines = code.split(separator: "\n", omittingEmptySubsequences: false)
        let long = !streaming && lines.count > Self.cap + 2
        VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 4) {
                Text(lang.isEmpty ? "code" : lang).font(.caption).foregroundStyle(.secondary)
                Spacer()
                Button(action: copy) {
                    HStack(spacing: 4) {
                        if copied {
                            Text("Copied").font(.caption.weight(.medium)).transition(.opacity)
                        }
                        Image(systemName: copied ? "checkmark" : "doc.on.doc")
                            .font(.caption.weight(.medium))
                            .contentTransition(.symbolEffect(.replace))
                    }
                    .foregroundStyle(copied ? Color.ok : Color.secondary)
                    .padding(.horizontal, 10)
                    .hitTarget()
                }
                .buttonStyle(.plain)
                .disabled(streaming)
                .accessibilityLabel(copied ? "Copied" : "Copy code")
            }
            .padding(.leading, 10)
            .frame(height: 32)
            .background(Color.surfaceSunk)
            ScrollView(.horizontal, showsIndicators: false) {
                Text(long && !whole ? lines.prefix(Self.cap).joined(separator: "\n") : code)
                    .font(.system(.footnote, design: .monospaced))
                    .modifier(Selectable(enabled: !streaming))
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(10)
            }
            if long {
                Button {
                    withMotion(Motion.smooth) { whole.toggle() }
                } label: {
                    Label(whole ? "Show less" : "Show all \(lines.count) lines", systemImage: "chevron.down")
                        .labelStyle(ChevronLast(open: whole))
                        .font(.footnote.weight(.medium))
                        .frame(maxWidth: .infinity, minHeight: 44)
                        .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .foregroundStyle(Color.emberText)
                .overlay(alignment: .top) { Divider() }
            }
        }
        .background(Color.surface, in: .forge(Radius.field))
        .clipShape(.forge(Radius.field))
        .motion(Motion.snappy, value: copied)
        .sensoryFeedback(.success, trigger: copies)
        .task(id: copies) {
            // The checkmark goes back to the copy icon after 1.5 s (a new copy restarts the wait).
            guard copies > 0 else { return }
            try? await Task.sleep(for: .seconds(1.5))
            guard !Task.isCancelled else { return }
            copied = false
        }
    }

    private func copy() {
        UIPasteboard.general.string = code
        copied = true
        copies += 1
    }
}

/// A label with its chevron after the title, turned over when open.
struct ChevronLast: LabelStyle {
    let open: Bool

    func makeBody(configuration: Configuration) -> some View {
        HStack(spacing: 4) {
            configuration.title
            configuration.icon.imageScale(.small).rotationEffect(.degrees(open ? 180 : 0))
        }
    }
}
