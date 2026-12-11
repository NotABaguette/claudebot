import XCTest

/// QA of the chat thread and composer. Findings are logged (not asserted) so one run covers a lot; artifacts
/// (screenshots, logs) go to `out`. Run against the demo server for destructive tests and the real server for
/// real conversations (`-only-testing:ForgeUITests/QAThreadTests/<name>`).
final class QAThreadTests: XCTestCase {
    static let out = "/private/tmp/claude-501/s/500170672927/scratchpad/qa/thread/"
    override func setUp() { continueAfterFailure = true }

    // MARK: helpers

    @MainActor func snap(_ name: String) {
        let s = XCUIScreen.main.screenshot()
        try? s.pngRepresentation.write(to: URL(fileURLWithPath: Self.out + name + ".png"))
        let a = XCTAttachment(screenshot: s); a.name = name; a.lifetime = .keepAlways; add(a)
    }
    func log(_ s: String) {
        let p = Self.out + "log-\(name.split(separator: " ").last?.dropLast() ?? "x").txt"
        let line = s + "\n"
        if let h = FileHandle(forWritingAtPath: p) { h.seekToEndOfFile(); h.write(line.data(using: .utf8)!); try? h.close() }
        else { try? line.write(toFile: p, atomically: true, encoding: .utf8) }
    }
    @MainActor func texts(_ app: XCUIApplication) -> [String] {
        app.staticTexts.allElementsBoundByIndex.filter { $0.exists && $0.frame.height > 0 && $0.frame.minY > 150 && $0.frame.maxY < 760 }
            .map { $0.label }.filter { !$0.isEmpty }
    }
    @MainActor func drag(_ app: XCUIApplication, x: CGFloat = 0.5, from: CGFloat, to: CGFloat, v: XCUIGestureVelocity = .default) {
        app.coordinate(withNormalizedOffset: CGVector(dx: x, dy: from))
            .press(forDuration: 0.05, thenDragTo: app.coordinate(withNormalizedOffset: CGVector(dx: x, dy: to)), withVelocity: v, thenHoldForDuration: 0)
    }
    @MainActor func open(_ route: String, extra: [String] = []) throws -> XCUIApplication {
        try XCTSkipIf(ForgeUI.demoURL.isEmpty)
        let app = ForgeUI.launch(route: route, extra: extra)
        _ = app.buttons["Chat menu"].waitForExistence(timeout: 30)
        sleep(2)
        return app
    }
    @MainActor func tap(_ el: XCUIElement, _ what: String, wait: TimeInterval = 5) -> Bool {
        if el.waitForExistence(timeout: wait) { el.tap(); return true }
        log("MISSING: \(what)"); return false
    }
    @MainActor func toBottom(_ app: XCUIApplication) {
        for _ in 0..<6 { drag(app, from: 0.75, to: 0.25, v: .fast) }
    }

    // MARK: scrolling

    /// Scroll up the whole thread in small steps, then back down, and check that every row seen is still there
    /// on the way back (rows must never vanish). Drags start in the margin and on the middle of the screen.
    @MainActor func testScrollNoVanish() throws {
        let app = try open("chat-team")
        snap("scroll-00-open")
        var seen = Set<String>()
        var perStep: [[String]] = []
        for i in 1...14 {
            drag(app, x: i % 2 == 0 ? 0.04 : 0.5, from: 0.4, to: 0.6)
            usleep(500_000)
            let t = texts(app)
            perStep.append(t)
            seen.formUnion(t)
            log("up\(i): \(t.count) texts; first=\(t.first?.prefix(24) ?? "-")")
            if i % 3 == 0 { snap(String(format: "scroll-up-%02d", i)) }
        }
        log("distinct rows seen going up: \(seen.count)")
        // coming back down in small steps
        var seenDown = Set<String>()
        for i in 1...14 {
            drag(app, x: i % 2 == 0 ? 0.04 : 0.5, from: 0.6, to: 0.4)
            usleep(500_000)
            let t = texts(app)
            seenDown.formUnion(t)
            // a row visible at this step on the way up should be visible again unless scrolled out of the window
            if i % 3 == 0 { snap(String(format: "scroll-down-%02d", i)) }
        }
        let vanished = seen.subtracting(seenDown).filter { !$0.hasPrefix("Pixel") }
        log("rows seen going up but never on the way down: \(vanished.map { String($0.prefix(30)) })")
        snap("scroll-99-end")
        // jump button
        let jump = app.buttons.matching(NSPredicate(format: "label CONTAINS 'scroll to bottom' OR label == 'Scroll to bottom'")).firstMatch
        log("jump-to-bottom button exists after scrolling back: \(jump.exists)")
    }

    /// Fast flicks, both directions, 20 times, screenshot mid-way; checks for blank screens.
    @MainActor func testScrollFast() throws {
        let app = try open("chat-team")
        for i in 1...10 {
            drag(app, from: 0.25, to: 0.8, v: .fast)
            if i == 3 { snap("fast-up") }
            drag(app, from: 0.8, to: 0.25, v: .fast)
            if i == 3 { snap("fast-down") }
            log("flick \(i): \(texts(app).count) texts on screen")
        }
        snap("fast-end")
        let jump = app.buttons["Scroll to bottom"]
        log("jump visible at end (should be gone when at bottom): \(jump.exists)")
        // flick up and tap jump button
        drag(app, from: 0.3, to: 0.85, v: .fast); drag(app, from: 0.3, to: 0.85, v: .fast)
        sleep(1); snap("fast-scrolled-up")
        let jump2 = app.buttons.matching(NSPredicate(format: "label CONTAINS 'croll to bottom'")).firstMatch
        if tap(jump2, "scroll-to-bottom button", wait: 3) { sleep(1); snap("fast-after-jump") }
    }

    // MARK: content

    @MainActor func testMarkdownAndSteps() throws {
        let app = try open("chat-team")
        toBottom(app)
        snap("md-bottom")
        // go up through the thread taking screenshots of every page
        for i in 1...8 {
            drag(app, x: 0.04, from: 0.35, to: 0.8)
            usleep(600_000)
            snap(String(format: "md-page-%02d", i))
            let copy = app.buttons["Copy code"]
            if copy.exists && copy.isHittable {
                copy.tap(); usleep(400_000)
                log("copy code tapped on page \(i); label now: \(app.buttons["Copied"].exists ? "Copied" : "NOT 'Copied'")")
                snap(String(format: "md-copied-%02d", i))
            }
            let steps = app.buttons.matching(NSPredicate(format: "label BEGINSWITH 'Used '")).firstMatch
            if steps.exists && steps.isHittable {
                steps.tap(); usleep(500_000); snap(String(format: "md-steps-expanded-%02d", i))
                steps.tap(); usleep(500_000); snap(String(format: "md-steps-folded-%02d", i))
            }
        }
        log("links: \(app.links.count), tables/other: \(app.otherElements.matching(NSPredicate(format: "label CONTAINS 'Plan'")).count)")
    }

    @MainActor func testChipsAndLongPress() throws {
        let app = try open("chat-team")
        toBottom(app)
        let chip = app.buttons["Calm & minimal"]
        if chip.waitForExistence(timeout: 5) {
            snap("chip-before")
            chip.tap(); sleep(2); snap("chip-after")
            log("after chip tap: chip still exists=\(app.buttons["Calm & minimal"].exists); texts=\(texts(app).suffix(4))")
        } else { log("MISSING: option chip (maybe off-screen)"); snap("chip-missing") }
        // long-press a message
        let msg = app.staticTexts.matching(NSPredicate(format: "label BEGINSWITH 'Here are three'")).firstMatch
        if msg.exists {
            msg.press(forDuration: 1.2); sleep(1); snap("longpress-bot")
            let items = app.buttons.allElementsBoundByIndex.filter { $0.exists }.map { $0.label }
            log("long-press menu buttons: \(items)")
            if app.buttons["Select text"].exists { app.buttons["Select text"].tap(); sleep(1); snap("select-text-sheet") }
        }
    }

    // MARK: composer

    @MainActor func testComposer() throws {
        let app = try open("chat-team")
        let field = app.textFields.firstMatch.exists ? app.textFields.firstMatch : app.textViews.firstMatch
        guard tap(field, "composer field") else { snap("composer-nofield"); return }
        let before = texts(app).count
        sleep(1); snap("composer-focus")
        log("mic visible when focused: \(app.buttons["Dictate"].exists)")
        let h0 = field.frame.height
        for (i, w) in ["one", "two", "three", "four", "five", "six", "seven", "eight"].enumerated() {
            field.typeText("line \(w)" + (i < 7 ? "\n" : ""))
            usleep(700_000)
            log("after typing line \(i + 1): thread texts visible=\(texts(app).count) (before typing: \(before)), composer h=\(Int(field.frame.height))")
            if i == 0 || i == 2 || i == 4 || i == 7 { snap("composer-line-\(i + 1)") }
        }
        sleep(1); snap("composer-multiline")
        log("composer height \(h0) -> \(field.frame.height)")
        log("send button exists: \(app.buttons["Send"].exists), voice button exists: \(app.buttons["Voice mode"].exists)")
        // scroll dismisses keyboard
        drag(app, from: 0.3, to: 0.6)
        sleep(1); snap("composer-after-scroll")
        log("keyboard visible after scroll: \(app.keyboards.count > 0)")
        // ⌘↩ sends
        if app.keyboards.count == 0 { field.tap(); sleep(1) }
        app.typeKey(.return, modifierFlags: .command)
        sleep(2); snap("composer-after-cmd-return")
        log("after ⌘↩ field value: '\(field.value as? String ?? "?")'")
        // attach menu
        if tap(app.buttons["Attach"], "Attach") { sleep(1); snap("composer-attach-menu"); log("attach items: \(app.buttons.allElementsBoundByIndex.filter{$0.exists}.map{$0.label}.prefix(12))"); app.typeKey(.escape, modifierFlags: []) ; if app.buttons["Photos"].exists { app.tap() } }
        // dictation
        field.tap(); sleep(1)
        if tap(app.buttons["Dictate"], "Dictate") { sleep(2); snap("composer-dictate"); log("after Dictate tap alert: \(app.alerts.count)"); if app.alerts.count > 0 { snap("composer-dictate-alert"); app.alerts.buttons.firstMatch.tap() } }
        // voice mode
        app.tap()
        if tap(app.buttons["Voice mode"], "Voice mode") { sleep(3); snap("voice-mode"); log("voice screen buttons: \(app.buttons.allElementsBoundByIndex.filter{$0.exists}.map{$0.label})"); if app.alerts.count > 0 { snap("voice-alert"); app.alerts.buttons.firstMatch.tap() }; _ = tap(app.buttons["End voice mode"], "End voice mode", wait: 3); sleep(1); snap("voice-ended") }
    }

    // MARK: menu

    @MainActor func testMenu() throws {
        let app = try open("chat-team")
        guard tap(app.buttons["Chat menu"], "Chat menu") else { return }
        sleep(1); snap("menu-open")
        log("menu items: \(app.buttons.allElementsBoundByIndex.filter{$0.exists}.map{$0.label}.prefix(20))")
        if tap(app.buttons["Workspace"], "Workspace submenu", wait: 2) { sleep(1); snap("menu-workspace"); log("workspace items: \(app.buttons.allElementsBoundByIndex.filter{$0.exists}.map{$0.label}.prefix(20))"); app.coordinate(withNormalizedOffset: CGVector(dx: 0.1, dy: 0.95)).tap() }
        else { _ = tap(app.buttons["Chat menu"], "Chat menu") }
        sleep(1)
        // clear with confirm, then cancel
        if app.buttons["Chat menu"].exists, !app.buttons["Clear conversation"].exists { app.buttons["Chat menu"].tap(); sleep(1) }
        if tap(app.buttons["Clear conversation"], "Clear conversation", wait: 2) { sleep(1); snap("menu-clear-confirm"); log("clear confirm buttons: \(app.buttons.allElementsBoundByIndex.filter{$0.exists}.map{$0.label}.prefix(8))"); if app.buttons["Cancel"].exists { app.buttons["Cancel"].tap() } }
        sleep(1)
        _ = tap(app.buttons["Chat menu"], "Chat menu")
        sleep(1)
        if tap(app.buttons["Delete chat"], "Delete chat", wait: 2) { sleep(1); snap("menu-delete-confirm"); if app.buttons["Cancel"].exists { app.buttons["Cancel"].tap() } }
        sleep(1)
        _ = tap(app.buttons["Chat menu"], "Chat menu"); sleep(1)
        if tap(app.buttons["Turn YOLO mode on"], "YOLO on", wait: 2) { sleep(1); snap("menu-yolo-alert"); log("yolo alert buttons: \(app.alerts.buttons.allElementsBoundByIndex.map{$0.label})"); if app.buttons["Cancel"].exists { app.buttons["Cancel"].tap() } }
        snap("menu-end")
        log("thread intact after cancels: \(texts(app).count) texts")
    }

    @MainActor func testHeaderTapAndOpenWork() throws {
        let app = try open("chat-team")
        let header = app.buttons.matching(NSPredicate(format: "label ENDSWITH 'Team settings'")).firstMatch
        if tap(header, "header") { sleep(2); snap("header-team-settings"); app.navigationBars.buttons.firstMatch.tap(); sleep(1) }
        let cap = app.buttons.matching(NSPredicate(format: "label CONTAINS 'open'")).firstMatch
        if tap(cap, "open work capsule") {
            sleep(2); snap("openwork-sheet")
            log("openwork buttons: \(app.buttons.allElementsBoundByIndex.filter{$0.exists}.map{$0.label}.prefix(20))")
            let tf = app.textFields.firstMatch
            if tf.waitForExistence(timeout: 3) {
                tf.tap(); tf.typeText("QA todo from UI test"); _ = tap(app.buttons["Add"], "Add todo", wait: 2); sleep(2); snap("openwork-added")
            }
            // swipe first row for Done
            let row = app.cells.firstMatch
            if row.exists { row.swipeLeft(); sleep(1); snap("openwork-swipe-left"); row.swipeRight(); sleep(1); snap("openwork-swipe-right") }
        }
    }

    @MainActor func testApprovalsInThread() throws {
        let app = try open("chat-team")
        let pill = app.buttons.matching(NSPredicate(format: "label CONTAINS 'waiting on you'")).allElementsBoundByIndex.last
        log("approvals pill: \(pill?.label ?? "none")")
        if let pill, pill.exists { pill.tap(); sleep(2); snap("approvals-sheet") }
        toBottom(app)
        for i in 1...6 {
            drag(app, x: 0.04, from: 0.35, to: 0.8)
            usleep(500_000)
            if app.buttons["Allow"].exists || app.buttons["Deny"].exists { snap("approval-in-thread-\(i)"); log("Allow/Deny visible at page \(i)") }
        }
    }

    // MARK: appearance

    @MainActor func testLargeTypeDark() throws {
        let app = try open("chat-team", extra: ["-UIPreferredContentSizeCategoryName", "UICTContentSizeCategoryAccessibilityXL"])
        snap("axl-open")
        toBottom(app); snap("axl-bottom")
        drag(app, x: 0.04, from: 0.35, to: 0.8); snap("axl-up1")
        app.terminate()
        let dark = ForgeUI.launch(route: "chat-team", extra: ["-AppleInterfaceStyle", "Dark"])
        _ = dark.buttons["Chat menu"].waitForExistence(timeout: 30); sleep(2)
        snap("dark-open")
        drag(dark, x: 0.04, from: 0.2, to: 0.85); snap("dark-up1")
        dark.terminate()
        let rm = ForgeUI.launch(route: "chat-solo", extra: ["-UIAccessibilityReduceMotionEnabled", "YES"])
        _ = rm.buttons["Chat menu"].waitForExistence(timeout: 30); sleep(2)
        snap("solo-open")
    }

    @MainActor func testSwitchChatsFast() throws {
        let app = try open("chat-team")
        for i in 1...4 {
            app.navigationBars.buttons.firstMatch.tap(); usleep(300_000)
            let row = app.staticTexts[i % 2 == 0 ? "Tidepool launch crew" : "Writing desk"]
            if row.waitForExistence(timeout: 5) { row.tap() }
            usleep(400_000)
        }
        sleep(2); snap("switch-end")
        log("after fast switching, texts on screen: \(texts(app).count)")
    }

    // MARK: real server (read-only scrolling of existing chats; never sends anything)

    /// Opens the chats list and scrolls the longest-looking chats up and down, 14 flicks each way, recording what is
    /// on screen after each flick. A row seen on the way up must be seen again on the way down.
    @MainActor func testRealScrollReadOnly() throws {
        try XCTSkipIf(ForgeUI.demoURL.isEmpty)
        let app = ForgeUI.launch(route: "chats")
        sleep(4); snap("real-chats-list")
        let cells = app.cells
        log("chat rows: \(cells.count)")
        for idx in 0..<min(3, cells.count) {
            let row = app.cells.element(boundBy: idx)
            guard row.waitForExistence(timeout: 5) else { break }
            let title = row.label
            log("== opening chat #\(idx): \(title)")
            row.tap(); sleep(4)
            snap("real-\(idx)-open")
            var up = Set<String>()
            for i in 1...14 {
                drag(app, x: 0.04, from: 0.35, to: 0.8, v: .fast)
                usleep(900_000)
                let t = texts(app); up.formUnion(t)
                let empty = t.isEmpty
                log("chat\(idx) up\(i): texts=\(t.count) blank=\(empty)")
                if i % 2 == 0 || empty { snap("real-\(idx)-up-\(i)") }
            }
            var down = Set<String>()
            for i in 1...14 {
                drag(app, x: 0.04, from: 0.8, to: 0.35, v: .fast)
                usleep(900_000)
                let t = texts(app); down.formUnion(t)
                log("chat\(idx) down\(i): texts=\(t.count) blank=\(t.isEmpty)")
                if i % 2 == 0 || t.isEmpty { snap("real-\(idx)-down-\(i)") }
            }
            log("chat\(idx) rows seen going up but not coming down: \(up.subtracting(down).count)")
            app.navigationBars.buttons.firstMatch.tap(); sleep(2)
        }
    }
}
