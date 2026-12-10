import SwiftUI
import UIKit
import ForgeCore

/// Bot output as Markdown, with the web app's rules (ForgeCore `Markdown`): single newlines break, HTML is shown as
/// text, links only for http, https and mailto, images never loaded. Used for replies, run reports, library pages,
/// memory files and the charter.
struct MarkdownText: View {
    let text: String
    /// While a reply streams: the same, without the work of finding bare links.
    var streaming = false

    var body: some View {
        MarkdownBlocksView(blocks: Markdown.parse(text), streaming: streaming)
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
            a[run.range].foregroundColor = Color.ember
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

struct MarkdownBlocksView: View {
    let blocks: [MDBlock]
    var streaming = false

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            ForEach(Array(blocks.enumerated()), id: \.offset) { _, block in
                MarkdownBlockView(block: block, streaming: streaming)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

struct MarkdownBlockView: View {
    let block: MDBlock
    var streaming = false

    var body: some View {
        switch block {
        case .heading(let level, let text):
            Text(MarkdownText.inline(text, linkify: !streaming))
                .font(level == 1 ? .title3.bold() : level == 2 ? .headline : .subheadline.bold())
                .padding(.top, 2)
                .fixedSize(horizontal: false, vertical: true)
        case .paragraph(let text):
            Text(MarkdownText.inline(text, linkify: !streaming))
                .textSelection(.enabled)
                .fixedSize(horizontal: false, vertical: true)
        case .code(let lang, let body):
            CodeBlock(lang: lang, code: body)
        case .quote(let inner):
            HStack(alignment: .top, spacing: 8) {
                RoundedRectangle(cornerRadius: 1.5).fill(Color.secondary.opacity(0.4)).frame(width: 3)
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
                            } else if ordered {
                                Text("\(start + i).").monospacedDigit()
                            } else {
                                Text("•")
                            }
                        }
                        .foregroundStyle(.secondary)
                        MarkdownBlocksView(blocks: item.blocks, streaming: streaming)
                    }
                }
            }
        case .table(let header, let rows):
            ScrollView(.horizontal, showsIndicators: false) {
                Grid(alignment: .leading, horizontalSpacing: 14, verticalSpacing: 6) {
                    GridRow {
                        ForEach(Array(header.enumerated()), id: \.offset) { _, h in
                            Text(MarkdownText.inline(h, linkify: false)).font(.footnote.bold())
                        }
                    }
                    Divider()
                    ForEach(Array(rows.enumerated()), id: \.offset) { _, row in
                        GridRow {
                            ForEach(Array(row.enumerated()), id: \.offset) { _, cell in
                                Text(MarkdownText.inline(cell, linkify: !streaming)).font(.footnote)
                            }
                        }
                    }
                }
                .padding(10)
            }
            .background(Color(.secondarySystemBackground), in: RoundedRectangle(cornerRadius: 10))
        case .rule:
            Divider().padding(.vertical, 4)
        }
    }
}

/// A fenced code block: monospaced, scrolls sideways, with a copy button.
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
                } label: {
                    Image(systemName: copied ? "checkmark" : "doc.on.doc").font(.caption)
                }
                .buttonStyle(.plain)
                .accessibilityLabel("Copy code")
            }
            .padding(.horizontal, 10).padding(.vertical, 6)
            ScrollView(.horizontal, showsIndicators: false) {
                Text(code).font(.system(.footnote, design: .monospaced)).textSelection(.enabled).padding(10)
            }
        }
        .background(Color(.secondarySystemBackground), in: RoundedRectangle(cornerRadius: 12))
    }
}
