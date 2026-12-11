import XCTest

/// QA pass over Build (team architect), More, Learning and Skills. Screenshots are saved to the results and, when
/// the directory exists, to the QA scratch folder. Mutating tests refuse to run against a non-demo server.
final class QABuildMoreTests: XCTestCase {
    static let shotDir = "/private/tmp/claude-501/s/500170672927/scratchpad/qa/build-more"
    var app: XCUIApplication!

    override func setUp() {
        continueAfterFailure = true
    }

    var isReal: Bool { !(ForgeUI.demoURL.contains("127.0.0.1") || ForgeUI.demoURL.contains("localhost")) }

    @MainActor
    func snap(_ name: String) {
        let s = XCUIScreen.main.screenshot()
        let a = XCTAttachment(screenshot: s); a.name = name; a.lifetime = .keepAlways; add(a)
        try? s.pngRepresentation.write(to: URL(fileURLWithPath: "\(Self.shotDir)/\(isReal ? "real-" : "")\(name).png"))
    }

    @MainActor
    func launch(_ route: String, extra: [String] = []) {
        app = ForgeUI.launch(route: route, extra: extra)
    }

    @MainActor
    func typeBrief(_ text: String) {
        let f = app.textViews.firstMatch.exists ? app.textViews.firstMatch : app.textFields.firstMatch
        XCTAssertTrue(f.waitForExistence(timeout: 10))
        f.tap()
        f.typeText(text)
    }

    // MARK: Build (demo server: no model)

    @MainActor
    func testBuild01BriefValidation() throws {
        try XCTSkipIf(ForgeUI.demoURL.isEmpty || isReal)
        launch("build")
        XCTAssertTrue(app.staticTexts["What should your team get done?"].waitForExistence(timeout: 20))
        snap("b01-brief-empty")
        let go = app.buttons["Design my team"]
        XCTAssertTrue(go.exists)
        XCTAssertFalse(go.isEnabled, "disabled while empty")
        typeBrief("abc")
        snap("b02-brief-3chars")
        XCTAssertFalse(go.isEnabled)
        XCTAssertTrue(app.staticTexts["A few more words, so the architect has something to work with."].exists, "hint")
        typeBrief("defg")
        XCTAssertFalse(go.isEnabled, "7 chars still too short")
        typeBrief("h")
        snap("b03-brief-8chars")
        XCTAssertTrue(go.isEnabled, "8 chars enough")
    }

    @MainActor
    func testBuild02WhitespaceAndEmoji() throws {
        try XCTSkipIf(ForgeUI.demoURL.isEmpty || isReal)
        launch("build")
        XCTAssertTrue(app.staticTexts["What should your team get done?"].waitForExistence(timeout: 20))
        typeBrief("          ")
        let go = app.buttons["Design my team"]
        snap("b04-brief-spaces")
        XCTAssertFalse(go.isEnabled, "spaces only must not enable")
    }

    @MainActor
    func testBuild03DesignFailsWithoutModel() throws {
        try XCTSkipIf(ForgeUI.demoURL.isEmpty || isReal)
        launch("build")
        XCTAssertTrue(app.staticTexts["What should your team get done?"].waitForExistence(timeout: 20))
        typeBrief("QA a small team to plan a weekend trip")
        snap("b06-brief-filled")
        app.buttons["Design my team"].tap()
        snap("b07-waiting-0s")
        sleep(3)
        snap("b08-waiting-or-failed")
        let cancel = app.buttons["Cancel"]
        print("QA cancel visible after 3s:", cancel.exists)
        sleep(6)
        snap("b09-after-9s")
        if cancel.exists { cancel.tap(); snap("b10-cancelled") }
        let go = app.buttons["Design my team"]
        if go.waitForExistence(timeout: 5) && go.isEnabled {
            go.tap(); go.tap(); go.tap()
            snap("b11-rapid")
        }
    }

    @MainActor
    func testBuild04Examples() throws {
        try XCTSkipIf(ForgeUI.demoURL.isEmpty || isReal)
        launch("build")
        XCTAssertTrue(app.staticTexts["What should your team get done?"].waitForExistence(timeout: 20))
        app.swipeUp()
        snap("b12-examples")
        let ex = app.buttons["Launch a newsletter"]
        if ex.waitForExistence(timeout: 3) { ex.tap() }
        snap("b13-example-picked")
        XCTAssertTrue(app.buttons["Design my team"].isEnabled)
    }

    // MARK: tab switching

    @MainActor
    func testTabSwitching() throws {
        try XCTSkipIf(ForgeUI.demoURL.isEmpty || isReal)
        launch("build")
        XCTAssertTrue(app.staticTexts["What should your team get done?"].waitForExistence(timeout: 20))
        let tabs = app.tabBars.buttons
        print("QA tabs:", tabs.allElementsBoundByIndex.map(\.label))
        typeBrief("keep this brief across tabs")
        for i in 0..<tabs.count { tabs.element(boundBy: i).tap(); snap("tab-\(i)") }
        for _ in 0..<3 { for i in 0..<tabs.count { tabs.element(boundBy: i).tap() } }
        tabs["Build"].tap()
        snap("tab-back-to-build")
    }

    // MARK: More

    @MainActor
    func testMoreRows() throws {
        try XCTSkipIf(ForgeUI.demoURL.isEmpty)
        launch("more")
        XCTAssertTrue(app.staticTexts["Learning"].waitForExistence(timeout: 20))
        snap("m01-more")
        for row in ["Bots", "Learning", "Skills", "Settings"] {
            let cell = app.cells.containing(.staticText, identifier: row).firstMatch
            XCTAssertTrue(cell.exists, row)
            cell.tap()
            XCTAssertTrue(app.navigationBars[row].waitForExistence(timeout: 10), "\(row) opens \(row)")
            snap("m-\(row)")
            app.navigationBars.buttons.firstMatch.tap()
            XCTAssertTrue(app.navigationBars["More"].waitForExistence(timeout: 5), "back from \(row)")
        }
        app.swipeUp()
        snap("m-automations-list")
        let autos = app.cells.matching(NSPredicate(format: "label CONTAINS 'schedule' OR label CONTAINS 'None'"))
        print("QA automation rows:", autos.count)
        if autos.count > 0 {
            autos.firstMatch.tap()
            sleep(2)
            snap("m-automations-open")
            app.navigationBars.buttons.firstMatch.tap()
        }
        app.swipeDown()
        let c = app.cells.containing(.staticText, identifier: "Skills").firstMatch
        if c.exists { c.tap(); c.tap(); sleep(1); snap("m-rapid-skills") }
    }

    // MARK: Learning

    @MainActor
    func testLearningBrowse() throws {
        try XCTSkipIf(ForgeUI.demoURL.isEmpty)
        launch("learning")
        XCTAssertTrue(app.navigationBars["Learning"].waitForExistence(timeout: 20))
        sleep(2)
        snap("l01-waiting")
        app.buttons["Everything"].tap()
        sleep(2)
        snap("l02-everything")
        app.swipeUp(); snap("l03-everything-scrolled")
        app.buttons["Waiting for you"].tap()
        sleep(1)
        snap("l04-back-waiting")
        let show = app.buttons["Show what it says"].firstMatch
        if show.exists { show.tap(); sleep(1); snap("l05-shown") }
    }

    @MainActor
    func testLearningMutations() throws {
        try XCTSkipIf(ForgeUI.demoURL.isEmpty || isReal, "mutating: demo server only")
        launch("learning")
        XCTAssertTrue(app.navigationBars["Learning"].waitForExistence(timeout: 20))
        sleep(2)
        let keep = app.buttons["Keep it"].firstMatch
        XCTAssertTrue(keep.waitForExistence(timeout: 5))
        keep.tap()
        snap("l10-after-keep")
        app.buttons["Reject"].firstMatch.tap()
        snap("l11-after-reject")
        let first = app.cells.firstMatch
        first.swipeRight()
        snap("l12-swipe-right")
        first.swipeLeft(); snap("l13-swipe-left")
        app.buttons["Everything"].tap(); sleep(2)
        snap("l14-everything")
        let forget = app.buttons["Forget"].firstMatch
        if forget.waitForExistence(timeout: 3) {
            forget.tap(); snap("l15-forget-confirm")
            app.buttons["Cancel"].firstMatch.tap()
            app.buttons["Undo"].firstMatch.tap(); snap("l16-undo")
        }
    }

    // MARK: Skills (read only)

    @MainActor
    func testSkillsBrowse() throws {
        try XCTSkipIf(ForgeUI.demoURL.isEmpty)
        launch("skills")
        XCTAssertTrue(app.navigationBars["Skills"].waitForExistence(timeout: 20))
        sleep(2)
        snap("s01-skills")
        app.swipeUp(); snap("s02-scrolled"); app.swipeDown()
        app.cells.containing(.staticText, identifier: "Practice settings").firstMatch.tap()
        sleep(1); snap("s03-practice")
        app.navigationBars.buttons.firstMatch.tap()
        let search = app.searchFields.firstMatch
        if search.waitForExistence(timeout: 3) {
            search.tap(); search.typeText("zzzzqq"); snap("s04-search-empty")
            search.buttons["Clear text"].tap()
            search.typeText("a"); snap("s05-search-a")
            app.buttons["Cancel"].tap()
        }
    }

    @MainActor
    func testSkillPagesAndFiles() throws {
        try XCTSkipIf(ForgeUI.demoURL.isEmpty)
        launch("skills")
        XCTAssertTrue(app.navigationBars["Skills"].waitForExistence(timeout: 20))
        sleep(2)
        let links = app.cells.matching(NSPredicate(format: "label CONTAINS ' · ' OR label CONTAINS 'used'"))
        print("QA link cells:", links.count)
        for i in 0..<min(links.count, 6) {
            let c = links.element(boundBy: i)
            guard c.exists, c.isHittable else { continue }
            c.tap()
            sleep(1)
            snap("sk-page-\(i)")
            let files = app.buttons["Show another file"]
            if files.exists {
                files.tap(); snap("sk-page-\(i)-menu")
                let items = app.buttons.matching(NSPredicate(format: "label CONTAINS '.' AND NOT label CONTAINS 'Files'"))
                if items.count > 1 { items.element(boundBy: 1).tap(); sleep(1); snap("sk-page-\(i)-file2") }
                else { app.tap() }
            }
            app.navigationBars.buttons.firstMatch.tap()
        }
    }

    @MainActor
    func testSkillInstallSheetFailure() throws {
        try XCTSkipIf(ForgeUI.demoURL.isEmpty || isReal, "demo only")
        launch("skills")
        XCTAssertTrue(app.navigationBars["Skills"].waitForExistence(timeout: 20))
        app.buttons["Install skills"].tap()
        XCTAssertTrue(app.navigationBars["Install skills"].waitForExistence(timeout: 5))
        snap("i01-sheet")
        XCTAssertFalse(app.buttons["Preview"].isEnabled)
        let f = app.textFields.firstMatch
        f.tap(); f.typeText("not a url")
        snap("i02-typed")
        app.buttons["Preview"].tap()
        sleep(4); snap("i03-preview-bad")
        f.clearAndType("https://github.com/anthropics/skills")
        app.buttons["Preview"].tap()
        sleep(8); snap("i04-preview-real")
        print("QA install buttons:", app.buttons.matching(NSPredicate(format: "label BEGINSWITH 'Install'")).allElementsBoundByIndex.map(\.label))
        app.buttons["Cancel"].firstMatch.tap()
    }

    // MARK: appearance

    @MainActor
    func testDarkAndLarge() throws {
        try XCTSkipIf(ForgeUI.demoURL.isEmpty || isReal)
        for (tag, extra) in [("dark", ["-AppleInterfaceStyle", "Dark"]),
                             ("ax", ["-UIPreferredContentSizeCategoryName", "UICTContentSizeCategoryAccessibilityXL"])] {
            for route in ["build", "more", "learning", "skills"] {
                launch(route, extra: extra)
                sleep(4)
                snap("\(tag)-\(route)")
                app.terminate()
            }
        }
        launch("build", extra: ["-UIPreferredContentSizeCategoryName", "UICTContentSizeCategoryAccessibilityXL"])
        typeBrief("QA a small team to plan a trip")
        app.buttons["Design my team"].tap()
        sleep(3); snap("ax-build-waiting")
    }

    // MARK: Real server: the architect for real

    @MainActor
    func testRealArchitect() throws {
        try XCTSkipUnless(isReal, "real server only")
        launch("build")
        XCTAssertTrue(app.staticTexts["What should your team get done?"].waitForExistence(timeout: 30))
        typeBrief("QA: a small team to plan a weekend trip")
        snap("r01-brief")
        app.buttons["Design my team"].tap()
        for i in 0..<36 {
            sleep(10)
            if i % 3 == 0 { snap("r02-wait-\(i)") }
            if app.buttons["Create team"].exists || app.buttons["Design it"].exists || app.buttons["Skip, decide for me"].exists { break }
            if app.buttons["Design my team"].exists { break }
        }
        snap("r03-after-wait")
        if app.buttons["Skip, decide for me"].exists || app.buttons["Design it"].exists {
            snap("r04-questions")
            for c in app.cells.allElementsBoundByIndex.prefix(8) where c.buttons.count > 0 && c.isHittable { c.tap(); break }
            snap("r05-answered")
            if app.buttons["Design it"].isEnabled { app.buttons["Design it"].tap() } else { app.buttons["Skip, decide for me"].tap() }
            for i in 0..<36 {
                sleep(10)
                if i % 3 == 0 { snap("r06-wait-\(i)") }
                if app.buttons["Create team"].exists || app.buttons["Design my team"].exists { break }
            }
        }
        snap("r07-design")
    }
}

extension XCUIElement {
    @MainActor func clearAndType(_ s: String) {
        tap()
        if let v = value as? String, !v.isEmpty {
            typeText(String(repeating: XCUIKeyboardKey.delete.rawValue, count: v.count))
        }
        typeText(s)
    }
}
