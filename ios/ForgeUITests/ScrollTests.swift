import XCTest

/// Regression test for "when you scroll, some messages go away": a long team thread is scrolled up and down, fast
/// and slow, while a reply streams and while older messages load. After every scroll the visible part of the
/// thread must be covered by message cells with text and a sensible frame: no blank stretch where messages were.
///
/// Needs a demo server whose bots answer (server/scripts/demo-server.sh starts its fake model). It builds the long
/// thread through the server's API first (about 2 minutes on a fresh server). Set FORGE_SHOTS_DIR to also write
/// each screenshot there as a PNG.
final class ScrollTests: XCTestCase {
    private var shotsDir: String { ProcessInfo.processInfo.environment["FORGE_SHOTS_DIR"] ?? "" }
    private var shotCount = 0
    /// The last checked frame's thread band, to tell whether swipes moved the thread.
    private var last: [UInt8] = []

    override func setUpWithError() throws {
        try XCTSkipIf(ForgeUI.demoURL.isEmpty, "FORGE_DEMO_URL not set")
        continueAfterFailure = true
    }

    @MainActor
    func testMessagesStayWhileScrolling() async throws {
        let chat = try await Demo.teamChatId()
        try await Demo.fill(chat, entries: 90)

        let app = ForgeUI.launch(route: "chat-team")
        let thread = app.scrollViews["thread"]
        XCTAssertTrue(thread.waitForExistence(timeout: 20))
        XCTAssertTrue(app.descendants(matching: .any).matching(identifier: "thread.message").firstMatch.waitForExistence(timeout: 20))
        sleep(1)
        check(app, thread, "opened")

        // a reply streams while you scroll away from it and back
        send(app, "Give me a long status update with a table, please.")
        sleep(1)
        for i in 0..<3 {
            drag(app, down: true, fast: true)
            check(app, thread, "streaming-up-\(i)")
        }
        for i in 0..<3 {
            drag(app, down: false, fast: true)
            check(app, thread, "streaming-down-\(i)")
        }

        // all the way up, fast: older pages load as you get near the top
        var before: [UInt8] = []
        for i in 0..<12 {
            drag(app, down: true, fast: true)
            check(app, thread, "fast-up-\(i)")
            if i == 0 { before = last }
        }
        XCTAssertNotEqual(before, last, "eleven fast swipes up did not move the thread")
        // back down slowly, then fast
        for i in 0..<6 {
            drag(app, down: false, fast: false)
            check(app, thread, "slow-down-\(i)")
        }
        for i in 0..<12 {
            drag(app, down: false, fast: true)
            check(app, thread, "fast-down-\(i)")
        }
        // short drags back and forth, the way you skim
        for i in 0..<10 {
            let start = thread.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: i.isMultiple(of: 2) ? 0.35 : 0.7))
            let end = thread.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: i.isMultiple(of: 2) ? 0.7 : 0.35))
            start.press(forDuration: 0.05, thenDragTo: end)
            check(app, thread, "skim-\(i)")
        }

        // one more reply, read from the middle of the thread while it streams, then back at the bottom
        send(app, "And what should we do first today?")
        for i in 0..<4 {
            if i < 2 { drag(app, down: true, fast: false) } else { drag(app, down: false, fast: true) }
            check(app, thread, "streaming2-\(i)")
        }
        for _ in 0..<8 { drag(app, down: false, fast: true) }
        sleep(7)
        check(app, thread, "end")
    }

    // MARK: checks

    /// Waits for the scroll to settle, then checks the visible part of the thread and keeps a screenshot.
    @MainActor
    private func check(_ app: XCUIApplication, _ thread: XCUIElement, _ name: String) {
        usleep(700_000)
        let s = shot(name)
        // What you see, not what the accessibility tree says a moment later: the band between the nav bar and the
        // top of the keyboard must have text in it.
        let ink = Pixels.inkRows(s.image, from: 0.14, to: 0.55)
        XCTAssertGreaterThan(ink, 0.08, "\(name): the thread is blank on screen (\(Int(ink * 100))% of rows have text)")
        last = Pixels.signature(s.image, from: 0.14, to: 0.55)
        let view = thread.frame
        // the part of the thread you can read: between the bars (the composer and nav bar float over it)
        let top = view.minY + 110, bottom = view.maxY - 120
        let cells = app.descendants(matching: .any).matching(identifier: "thread.message").allElementsBoundByIndex
        var spans: [(CGFloat, CGFloat)] = []
        for c in cells {
            let f = c.frame
            guard f.maxY > top, f.minY < bottom else { continue }
            XCTAssertFalse(c.label.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty, "\(name): a visible message has no text")
            XCTAssertGreaterThan(f.height, 10, "\(name): a visible message is \(f.height) pt tall")
            XCTAssertGreaterThan(f.width, 60, "\(name): a visible message is \(f.width) pt wide")
            XCTAssertTrue(c.isHittable || f.height > view.height, "\(name): a visible message can't be reached: \(c.label.prefix(60))")
            spans.append((max(f.minY, top), min(f.maxY, bottom)))
        }
        XCTAssertFalse(spans.isEmpty, "\(name): no message on screen")
        // no blank stretch taller than a third of the screen between messages (handoffs and notes are short)
        spans.sort { $0.0 < $1.0 }
        var reach = spans.first?.0 ?? top
        var widest: CGFloat = 0
        for s in spans {
            widest = max(widest, s.0 - reach)
            reach = max(reach, s.1)
        }
        XCTAssertLessThan(widest, view.height / 3, "\(name): a blank stretch of \(Int(widest)) pt between messages")
    }

    @MainActor
    private func send(_ app: XCUIApplication, _ text: String) {
        let field = app.textViews.firstMatch.exists ? app.textViews.firstMatch : app.textFields.firstMatch
        field.tap()
        field.typeText(text)
        let send = app.buttons["Send"]
        if send.waitForExistence(timeout: 3) { send.tap() } else { field.typeText("\n") }
        // Close the keyboard: a swipe that lands on it would swipe-type into the composer.
        let thread = app.scrollViews["thread"]
        thread.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.2))
            .press(forDuration: 0.05, thenDragTo: thread.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.75)))
    }

    /// A finger across the middle of the screen (above the keyboard), as you would scroll: down shows older messages.
    @MainActor
    private func drag(_ app: XCUIApplication, down: Bool, fast: Bool) {
        let from = app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: down ? 0.25 : 0.5))
        let to = app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: down ? 0.5 : 0.25))
        from.press(forDuration: 0.02, thenDragTo: to, withVelocity: fast ? 2500 : 350, thenHoldForDuration: 0)
    }

    @MainActor
    @discardableResult
    private func shot(_ name: String) -> XCUIScreenshot {
        shotCount += 1
        let s = XCUIScreen.main.screenshot()
        let a = XCTAttachment(screenshot: s)
        a.name = name
        a.lifetime = .keepAlways
        add(a)
        guard !shotsDir.isEmpty else { return s }
        try? FileManager.default.createDirectory(atPath: shotsDir, withIntermediateDirectories: true)
        try? s.pngRepresentation.write(to: URL(fileURLWithPath: shotsDir).appendingPathComponent(String(format: "%03d-%@.png", shotCount, name)))
        return s
    }
}

/// The demo server's API, to build a long thread before the app opens it.
private enum Demo {
    static func call(_ method: String, _ path: String, _ body: [String: Any]? = nil) async throws -> Any {
        var r = URLRequest(url: URL(string: ForgeUI.demoURL + path)!)
        r.httpMethod = method
        r.setValue("Bearer \(ForgeUI.demoToken)", forHTTPHeaderField: "authorization")
        if let body {
            r.setValue("application/json", forHTTPHeaderField: "content-type")
            r.httpBody = try JSONSerialization.data(withJSONObject: body)
        }
        let (data, _) = try await URLSession.shared.data(for: r)
        return try JSONSerialization.jsonObject(with: data)
    }

    /// The team chat the app opens with -ForgeRoute chat-team (the first team with a lead).
    static func teamChatId() async throws -> String {
        let chats = try await call("GET", "/chats") as? [[String: Any]] ?? []
        let team = chats.first { ($0["botIds"] as? [Any])?.count ?? 0 > 1 && $0["leadId"] is String } ?? chats.first
        return try XCTUnwrap(team?["id"] as? String)
    }

    /// Sends messages until the thread has `entries` entries, and waits for the bots to answer them all.
    static func fill(_ chat: String, entries: Int) async throws {
        let prompts = ["What's the status?", "Break the launch into steps.", "Any risks I should know about?",
                       "Summarise the numbers from last week.", "What would you cut to ship sooner?",
                       "Check the machine and tell me what's there.", "Draft the release notes.",
                       "Who owns the pricing page?", "Show me the plan as a table.", "What's blocking the beta?"]
        var n = try await count(chat)
        var i = 0
        while n < entries {
            let need = max(1, (entries - n) / 2)
            for _ in 0..<need {
                let id = "qa-fill-\(UUID().uuidString.prefix(12))"
                _ = try await call("POST", "/chats/\(chat)/messages", ["clientId": id, "text": prompts[i % prompts.count]])
                i += 1
            }
            try await idle(chat)
            n = try await count(chat)
        }
    }

    static func count(_ chat: String) async throws -> Int {
        let page = try await call("GET", "/chats/\(chat)/thread?limit=200") as? [String: Any]
        return (page?["entries"] as? [Any])?.count ?? 0
    }

    /// Waits until nothing runs or waits in the chat (at most 8 minutes).
    static func idle(_ chat: String) async throws {
        for _ in 0..<480 {
            let page = try await call("GET", "/chats/\(chat)/thread?limit=1") as? [String: Any]
            let status = page?["status"] as? [String: Any]
            let running = status?["running"] is String
            let queued = (status?["queued"] as? [Any])?.count ?? 0
            if !running && queued == 0 { return }
            try await Task.sleep(for: .seconds(1))
        }
        XCTFail("the bots never finished answering")
    }
}

/// Reads a screenshot's pixels: how much of a band has text, and a coarse fingerprint of it.
enum Pixels {
    /// Grey values of the image scaled to 60 x 130, row by row.
    private static func grey(_ image: UIImage) -> (px: [UInt8], w: Int, h: Int) {
        let w = 60, h = 130
        var px = [UInt8](repeating: 0, count: w * h)
        guard let cg = image.cgImage,
              let ctx = CGContext(data: &px, width: w, height: h, bitsPerComponent: 8, bytesPerRow: w,
                                  space: CGColorSpaceCreateDeviceGray(), bitmapInfo: CGImageAlphaInfo.none.rawValue)
        else { return (px, w, h) }
        ctx.interpolationQuality = .medium
        ctx.draw(cg, in: CGRect(x: 0, y: 0, width: w, height: h))
        return (px, w, h)
    }

    /// The share of rows in the band (fractions of the height, from the top) whose pixels differ: a row of text
    /// has light and dark in it, an empty row is one colour.
    static func inkRows(_ image: UIImage, from top: CGFloat, to bottom: CGFloat) -> Double {
        let (px, w, h) = grey(image)
        let rows = Array(Int(top * CGFloat(h))..<Int(bottom * CGFloat(h)))
        let inked = rows.filter { r in
            let row = px[(r * w)..<(r * w + w)]
            return (row.max() ?? 0) - (row.min() ?? 0) > 40
        }
        return rows.isEmpty ? 0 : Double(inked.count) / Double(rows.count)
    }

    /// The band's pixels, coarse: equal when the thread did not move.
    static func signature(_ image: UIImage, from top: CGFloat, to bottom: CGFloat) -> [UInt8] {
        let (px, w, h) = grey(image)
        return Array(px[(Int(top * CGFloat(h)) * w)..<(Int(bottom * CGFloat(h)) * w)]).map { $0 / 32 }
    }
}
