import XCTest
@testable import ForgeCore

/// Bot output is shown with the web app's rules: single newlines break, HTML is text, only safe links, no images.
final class MarkdownTests: XCTestCase {
    func testBlocks() {
        let md = """
        # Plan
        First line
        second line

        - one
        - [x] two
          - nested
        1. a
        2. b

        > quoted
        > more

        ```swift title
        let x = 1
        ```

        | Name | Cost |
        |------|-----:|
        | A | $1 |
        | B |

        ---
        """
        let b = Markdown.parse(md)
        XCTAssertEqual(b[0], .heading(level: 1, text: "Plan"))
        XCTAssertEqual(b[1], .paragraph("First line\nsecond line"))
        guard case .list(false, 1, let items) = b[2] else { return XCTFail("\(b[2])") }
        XCTAssertEqual(items.count, 2)
        XCTAssertNil(items[0].checked)
        XCTAssertEqual(items[1].checked, true)
        XCTAssertEqual(items[1].blocks, [.paragraph("two"), .list(ordered: false, start: 1, items: [MDListItem(checked: nil, blocks: [.paragraph("nested")])])])
        guard case .list(true, 1, let numbered) = b[3] else { return XCTFail("\(b[3])") }
        XCTAssertEqual(numbered.count, 2)
        XCTAssertEqual(b[4], .quote([.paragraph("quoted\nmore")]))
        XCTAssertEqual(b[5], .code(lang: "swift", body: "let x = 1"))
        XCTAssertEqual(b[6], .table(header: ["Name", "Cost"], rows: [["A", "$1"], ["B", ""]]))
        XCTAssertEqual(b[7], .rule)
    }

    func testAnUnfinishedCodeBlockStillShowsWhileStreaming() {
        XCTAssertEqual(Markdown.parse("Here:\n```js\nconsole.log(1)"), [.paragraph("Here:"), .code(lang: "js", body: "console.log(1)")])
    }

    func testOnlySafeLinksAndNoImages() {
        XCTAssertNotNil(Markdown.safeURL("https://example.com"))
        XCTAssertNotNil(Markdown.safeURL("mailto:a@b.c"))
        XCTAssertNil(Markdown.safeURL("javascript:alert(1)"))
        XCTAssertNil(Markdown.safeURL("file:///etc/passwd"))
        XCTAssertEqual(Markdown.inlineSource("![chart](https://x.io/a.png)"), "[chart](https://x.io/a.png)")
        XCTAssertEqual(Markdown.inlineSource("![](javascript:x)"), "image")
        XCTAssertEqual(Markdown.inlineSource("<b>bold</b> and `<i>code</i>`"), "\\<b>bold\\</b> and `<i>code</i>`")
        XCTAssertEqual(Markdown.inlineSource("a < b and <https://forge.dev>"), "a < b and <https://forge.dev>")
    }
}
