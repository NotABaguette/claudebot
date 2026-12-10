import Foundation

// Bot output is untrusted: the app shows Markdown the way the web app does (server/web/src/ui/Markdown.tsx).
// Single newlines are line breaks, raw HTML is shown as text, links work only for http, https and mailto, and
// images are never loaded (they become a link). This file splits the text into blocks; the app renders each
// block's inline Markdown itself.

public indirect enum MDBlock: Equatable, Sendable {
    case heading(level: Int, text: String)
    /// Inline Markdown; single newlines are line breaks.
    case paragraph(String)
    case code(lang: String, body: String)
    case quote([MDBlock])
    case list(ordered: Bool, start: Int, items: [MDListItem])
    case table(header: [String], rows: [[String]])
    case rule
}

public struct MDListItem: Equatable, Sendable {
    /// nil: not a task; true or false: a checkbox.
    public var checked: Bool?
    public var blocks: [MDBlock]
    public init(checked: Bool?, blocks: [MDBlock]) { self.checked = checked; self.blocks = blocks }
}

public enum Markdown {
    /// A link the app may open: http, https or mailto.
    public static func safeURL(_ s: String) -> URL? {
        guard let u = URL(string: s.trimmingCharacters(in: .whitespaces)), let scheme = u.scheme?.lowercased(),
              ["http", "https", "mailto"].contains(scheme) else { return nil }
        return u
    }

    public static func parse(_ text: String) -> [MDBlock] {
        let lines = text.replacingOccurrences(of: "\r\n", with: "\n").replacingOccurrences(of: "\r", with: "\n")
            .components(separatedBy: "\n").map { $0.replacingOccurrences(of: "\t", with: "    ") }
        return Parser(lines: lines).blocks()
    }

    /// Prepares a paragraph for an inline Markdown parser: images become links (or their text), and anything that
    /// looks like an HTML tag is escaped so it shows as text. Code spans are left alone.
    public static func inlineSource(_ s: String) -> String {
        var out = ""
        var i = s.startIndex
        while i < s.endIndex {
            let c = s[i]
            if c == "`" {
                // copy a whole code span untouched
                var run = 0
                var j = i
                while j < s.endIndex, s[j] == "`" { run += 1; j = s.index(after: j) }
                let fence = String(repeating: "`", count: run)
                if let close = s.range(of: fence, range: j..<s.endIndex) {
                    out += s[i..<close.upperBound]
                    i = close.upperBound
                } else {
                    out += fence
                    i = j
                }
                continue
            }
            if c == "\\", s.index(after: i) < s.endIndex {
                let n = s.index(after: i)
                out.append(c); out.append(s[n])
                i = s.index(after: n)
                continue
            }
            if c == "!", let m = image(in: s, at: i) {
                if let url = safeURL(m.url) {
                    out += "[\(m.alt.isEmpty ? "image" : m.alt)](\(url.absoluteString))"
                } else {
                    out += m.alt.isEmpty ? "image" : m.alt
                }
                i = m.end
                continue
            }
            if c == "<" {
                let n = s.index(after: i)
                if n < s.endIndex, s[n].isLetter || s[n] == "/" || s[n] == "!" || s[n] == "?" {
                    // an autolink like <https://x> stays a link; anything else is shown as text
                    if let close = s[n...].firstIndex(of: ">"), safeURL(String(s[n..<close])) != nil, !s[n..<close].contains(" ") {
                        out += s[i...close]
                        i = s.index(after: close)
                        continue
                    }
                    out += "\\<"
                    i = n
                    continue
                }
            }
            out.append(c)
            i = s.index(after: i)
        }
        return out
    }

    private static func image(in s: String, at i: String.Index) -> (alt: String, url: String, end: String.Index)? {
        let rest = s[i...]
        guard rest.hasPrefix("!["), let closeAlt = rest.range(of: "](") else { return nil }
        let alt = rest[rest.index(i, offsetBy: 2)..<closeAlt.lowerBound]
        guard !alt.contains("\n"), let closeURL = rest[closeAlt.upperBound...].firstIndex(of: ")") else { return nil }
        var url = String(rest[closeAlt.upperBound..<closeURL])
        if let space = url.firstIndex(of: " ") { url = String(url[..<space]) }
        return (String(alt), url, s.index(after: closeURL))
    }
}

private struct Parser {
    let lines: [String]

    func blocks() -> [MDBlock] {
        var out: [MDBlock] = []
        var i = 0
        while i < lines.count {
            let line = lines[i]
            if blank(line) { i += 1; continue }
            if let f = fence(line) {
                var body: [String] = []
                i += 1
                while i < lines.count {
                    if let close = fence(lines[i]), close.char == f.char, close.count >= f.count, close.info.isEmpty { i += 1; break }
                    body.append(dedent(lines[i], f.indent))
                    i += 1
                }
                out.append(.code(lang: f.info.firstMatch(of: #/[\w+-]+/#).map { String($0.output) } ?? "", body: body.joined(separator: "\n")))
                continue
            }
            if let h = heading(line) { out.append(.heading(level: h.level, text: h.text)); i += 1; continue }
            if rule(line) { out.append(.rule); i += 1; continue }
            if quoteBody(line) != nil {
                var inner: [String] = []
                while i < lines.count, let q = quoteBody(lines[i]) { inner.append(q); i += 1 }
                out.append(.quote(Parser(lines: inner).blocks()))
                continue
            }
            if i + 1 < lines.count, line.contains("|"), separator(lines[i + 1]) {
                let header = cells(line)
                var rows: [[String]] = []
                i += 2
                while i < lines.count, !blank(lines[i]), lines[i].contains("|") {
                    var r = cells(lines[i])
                    if r.count < header.count { r += Array(repeating: "", count: header.count - r.count) }
                    rows.append(Array(r.prefix(header.count)))
                    i += 1
                }
                out.append(.table(header: header, rows: rows))
                continue
            }
            if let first = item(line) {
                let (block, next) = list(from: i, first: first)
                out.append(block)
                i = next
                continue
            }
            var para: [String] = []
            while i < lines.count, !blank(lines[i]) {
                if !para.isEmpty, startsBlock(lines[i], next: i + 1 < lines.count ? lines[i + 1] : nil) { break }
                para.append(lines[i].trimmingCharacters(in: .whitespaces))
                i += 1
            }
            out.append(.paragraph(para.joined(separator: "\n")))
        }
        return out
    }

    // MARK: lists

    struct Item { var indent: Int; var ordered: Bool; var number: Int; var width: Int; var content: String }

    func item(_ line: String) -> Item? {
        guard let m = line.firstMatch(of: #/^( *)([-*+]|\d{1,9}[.)])( +|$)(.*)$/#) else { return nil }
        let marker = String(m.output.2)
        let ordered = marker.first!.isNumber
        let spaces = min(max(m.output.3.count, 1), 4)
        return Item(indent: m.output.1.count, ordered: ordered, number: ordered ? Int(marker.dropLast()) ?? 1 : 1,
                    width: m.output.1.count + marker.count + spaces, content: String(m.output.4))
    }

    func list(from start: Int, first: Item) -> (MDBlock, Int) {
        var items: [MDListItem] = []
        var i = start
        while i < lines.count, let it = item(lines[i]), it.indent == first.indent, it.ordered == first.ordered {
            var body = [it.content]
            i += 1
            while i < lines.count {
                let l = lines[i]
                if blank(l) {
                    var j = i
                    while j < lines.count, blank(lines[j]) { j += 1 }
                    if j < lines.count, indent(lines[j]) >= it.width {
                        body.append("")
                        i += 1
                        continue
                    }
                    break
                }
                let ind = indent(l)
                if ind >= it.width { body.append(dedent(l, it.width)); i += 1; continue }
                if item(l) != nil {
                    // a nested item indented less than the text: still this item's
                    if ind > first.indent { body.append(dedent(l, ind)); i += 1; continue }
                    break
                }
                if startsBlock(l, next: i + 1 < lines.count ? lines[i + 1] : nil) { break }
                body.append(l.trimmingCharacters(in: .whitespaces))
                i += 1
            }
            var checked: Bool?
            if let m = body[0].firstMatch(of: #/^\[([ xX])\] +(.*)$/#) {
                checked = m.output.1 != " "
                body[0] = String(m.output.2)
            }
            items.append(MDListItem(checked: checked, blocks: Parser(lines: body).blocks()))
            // blank lines between items
            var j = i
            while j < lines.count, blank(lines[j]) { j += 1 }
            if j < lines.count, let n = item(lines[j]), n.indent == first.indent, n.ordered == first.ordered { i = j }
        }
        return (.list(ordered: first.ordered, start: first.number, items: items), i)
    }

    // MARK: line kinds

    func blank(_ l: String) -> Bool { l.allSatisfy { $0 == " " } }
    func indent(_ l: String) -> Int { l.prefix { $0 == " " }.count }
    func dedent(_ l: String, _ n: Int) -> String { String(l.dropFirst(min(n, indent(l)))) }

    func fence(_ l: String) -> (char: Character, count: Int, info: String, indent: Int)? {
        guard let m = l.firstMatch(of: #/^( {0,3})(`{3,}|~{3,})(.*)$/#) else { return nil }
        let info = m.output.3.trimmingCharacters(in: .whitespaces)
        if m.output.2.first == "`", info.contains("`") { return nil }
        return (m.output.2.first!, m.output.2.count, info, m.output.1.count)
    }

    func heading(_ l: String) -> (level: Int, text: String)? {
        guard let m = l.firstMatch(of: #/^ {0,3}(#{1,6})(?: +(.*?))?(?: +#+)? *$/#) else { return nil }
        return (m.output.1.count, String(m.output.2 ?? ""))
    }

    func rule(_ l: String) -> Bool {
        let s = l.filter { $0 != " " }
        guard s.count >= 3, indent(l) <= 3, let c = s.first, "-*_".contains(c) else { return false }
        return s.allSatisfy { $0 == c }
    }

    func quoteBody(_ l: String) -> String? {
        guard let m = l.firstMatch(of: #/^ {0,3}> ?(.*)$/#) else { return nil }
        return String(m.output.1)
    }

    func separator(_ l: String) -> Bool {
        l.contains("-") && l.wholeMatch(of: #/^ *\|? *:?-+:? *(\| *:?-+:? *)*\|? *$/#) != nil
    }

    func cells(_ l: String) -> [String] {
        var s = l.trimmingCharacters(in: .whitespaces)
        if s.hasPrefix("|") { s.removeFirst() }
        if s.hasSuffix("|"), !s.hasSuffix("\\|") { s.removeLast() }
        var out: [String] = []
        var cur = ""
        var escaped = false
        for c in s {
            if escaped { cur.append(c); escaped = false; continue }
            if c == "\\" { escaped = true; cur.append(c); continue }
            if c == "|" { out.append(cur.trimmingCharacters(in: .whitespaces)); cur = ""; continue }
            cur.append(c)
        }
        out.append(cur.trimmingCharacters(in: .whitespaces))
        return out.map { $0.replacingOccurrences(of: "\\|", with: "|") }
    }

    /// Whether a line ends a paragraph: a fence, heading, rule, quote, list item or table.
    func startsBlock(_ l: String, next: String?) -> Bool {
        if fence(l) != nil || heading(l) != nil || quoteBody(l) != nil { return true }
        if rule(l), !l.contains("=") { return true }
        if let it = item(l), !it.content.isEmpty, !it.ordered || it.number == 1 { return true }
        if let next, l.contains("|"), separator(next) { return true }
        return false
    }
}
