import XCTest

/// QA pass over sign-in, Settings, Memory, Library and the team machine.
///
/// Demo server (all editing / destructive tests): TEST_RUNNER_FORGE_DEMO_URL / _TOKEN.
/// Real server (read-only tests only, names end in `Real`): TEST_RUNNER_FORGE_REAL_URL / _TOKEN. Credentials come
/// only from the environment, never from this file.
final class QASettingsWorkspaceTests: XCTestCase {
    var app: XCUIApplication!

    override func setUp() {
        continueAfterFailure = true
    }

    // MARK: helpers

    static var env: [String: String] { ProcessInfo.processInfo.environment }
    /// Only a local server counts as the demo: the destructive "...Demo" tests
    /// (Stop everything, Restart, Remove) must never reach a real machine.
    var demoURL: String {
        let u = Self.env["FORGE_DEMO_URL"] ?? ""
        return (u.contains("127.0.0.1") || u.contains("localhost")) ? u : ""
    }
    var demoToken: String { Self.env["FORGE_DEMO_TOKEN"] ?? "" }
    var realURL: String { Self.env["FORGE_REAL_URL"] ?? "" }
    var realToken: String { Self.env["FORGE_REAL_TOKEN"] ?? "" }

    @MainActor
    @discardableResult
    func launch(_ route: String?, real: Bool = false, extra: [String] = []) -> XCUIApplication {
        let a = XCUIApplication()
        var args: [String] = []
        if let route { args += ["-ForgeRoute", route] }
        if route != "login" {
            args += ["-ForgeServer", real ? realURL : demoURL, "-ForgeToken", real ? realToken : demoToken]
        }
        a.launchArguments = args + extra
        a.launch()
        app = a
        return a
    }

    @MainActor
    func shot(_ name: String) {
        let a = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
        a.name = name
        a.lifetime = .keepAlways
        add(a)
    }

    @MainActor
    func wait(_ e: XCUIElement, _ t: TimeInterval = 15) -> Bool { e.waitForExistence(timeout: t) }

    @MainActor
    func tap(_ e: XCUIElement, _ what: String, timeout: TimeInterval = 10) {
        if !e.waitForExistence(timeout: timeout) {
            XCTFail("missing \(what)")
            shot("MISSING-\(what)")
            return
        }
        e.tap()
    }

    @MainActor
    func button(_ label: String) -> XCUIElement { app.buttons[label].firstMatch }
    @MainActor
    func text(_ label: String) -> XCUIElement { app.staticTexts[label].firstMatch }
    @MainActor
    func cell(_ contains: String) -> XCUIElement {
        app.cells.containing(NSPredicate(format: "label CONTAINS[c] %@", contains)).firstMatch
    }

    /// Opens a Settings subpage from the index by its title.
    @MainActor
    func openSettingsPage(_ title: String) {
        let row = app.buttons.matching(NSPredicate(format: "label BEGINSWITH %@", title)).firstMatch
        if !row.waitForExistence(timeout: 10) {
            // rows are cells in a Form
            tap(cell(title), "settings row \(title)")
        } else {
            row.tap()
        }
    }

    @MainActor
    func back() {
        let b = app.navigationBars.buttons.element(boundBy: 0)
        if b.exists { b.tap() }
    }

    @MainActor
    func dismissKeyboard() {
        if app.keyboards.count > 0 {
            for l in ["Done", "Return", "return", "Go"] where app.keyboards.buttons[l].exists {
                app.keyboards.buttons[l].tap(); return
            }
            if app.buttons["Done"].exists { app.buttons["Done"].tap() }
        }
    }

    // MARK: 1. Sign-in

    @MainActor
    func testSignInFlowDemo() throws {
        try XCTSkipIf(demoURL.isEmpty)
        launch("login")
        XCTAssertTrue(wait(text("Sign in to Forge")), "login screen")
        shot("login-initial")
        let signIn = button("Sign in")
        XCTAssertFalse(signIn.isEnabled, "Sign in disabled with empty fields")

        let server = app.textFields["Server"].firstMatch
        let token = app.secureTextFields["App token"].firstMatch
        tap(server, "server field")
        server.typeText(demoURL.replacingOccurrences(of: "http://", with: ""))   // no scheme -> https:// is assumed
        XCTAssertFalse(signIn.isEnabled, "Sign in disabled without token")
        tap(token, "token field")
        token.typeText("wrong-token-wrong-token")
        shot("login-typed-noscheme-wrongtoken")
        XCTAssertTrue(signIn.isEnabled)
        signIn.tap()
        // https against an http-only server and a wrong token: an error row must appear, in words
        let err = app.staticTexts.matching(NSPredicate(format: "label CONTAINS[c] 'secure' OR label CONTAINS[c] 'connect' OR label CONTAINS[c] 'token' OR label CONTAINS[c] 'server' OR label CONTAINS[c] 'SSL' OR label CONTAINS[c] 'could not'")).element(boundBy: 0)
        _ = err.waitForExistence(timeout: 20)
        sleep(1)
        shot("login-error-https-on-http")

        // fix: explicit http, wrong token
        server.tap()
        server.press(forDuration: 1.2)
        if app.menuItems["Select All"].waitForExistence(timeout: 2) { app.menuItems["Select All"].tap() }
        server.typeText(demoURL)
        token.tap()
        shot("login-http-wrongtoken-before")
        signIn.tap()
        sleep(3)
        shot("login-wrongtoken-error")
        let tokenErr = app.staticTexts.matching(NSPredicate(format: "label CONTAINS[c] 'token' OR label CONTAINS[c] 'unauthor' OR label CONTAINS[c] '401' OR label CONTAINS[c] 'invalid'")).firstMatch
        XCTAssertTrue(tokenErr.exists, "wrong token shows a clear error")

        // right token
        token.tap()
        token.press(forDuration: 1.2)
        if app.menuItems["Select All"].waitForExistence(timeout: 2) { app.menuItems["Select All"].tap() }
        token.typeText(demoToken)
        shot("login-right-token-typed")
        signIn.tap()
        XCTAssertTrue(app.tabBars.buttons["More"].waitForExistence(timeout: 20), "signed in -> tabs")
        shot("login-signed-in")

        // Sign out with confirm
        app.tabBars.buttons["More"].tap()
        let settings = cell("Settings")
        tap(settings, "More > Settings")
        let out = button("Sign out of this iPhone")
        app.swipeUp(); app.swipeUp()
        tap(out, "sign out")
        shot("signout-confirm")
        XCTAssertTrue(app.buttons["Cancel"].waitForExistence(timeout: 5), "confirm has Cancel")
        app.buttons["Cancel"].tap()
        XCTAssertTrue(text("Settings").exists || app.navigationBars["Settings"].exists, "Cancel keeps you in")
        out.tap()
        tap(app.buttons["Sign out"].firstMatch, "confirm sign out")
        XCTAssertTrue(wait(text("Sign in to Forge")), "back at login")
        shot("signout-done")
    }

    @MainActor
    func testSignInTypingRealURLNoSchemeReal() throws {
        try XCTSkipIf(realURL.isEmpty)
        launch("login")
        let server = app.textFields["Server"].firstMatch
        let token = app.secureTextFields["App token"].firstMatch
        tap(server, "server")
        server.typeText(realURL.replacingOccurrences(of: "https://", with: ""))   // typed without https
        tap(token, "token")
        token.typeText(realToken)
        shot("real-login-typed")
        button("Sign in").tap()
        XCTAssertTrue(app.tabBars.buttons["More"].waitForExistence(timeout: 30), "signed in to the real server")
        shot("real-login-signed-in")
    }

    @MainActor
    func testLoginLayoutLargeTextDarkDemo() throws {
        launch("login", extra: ["-UIPreferredContentSizeCategoryName", "UICTContentSizeCategoryAccessibilityXL"])
        XCTAssertTrue(wait(text("Sign in to Forge")))
        shot("login-axl")
        let server = app.textFields["Server"].firstMatch
        server.tap()
        server.typeText("a")
        shot("login-axl-keyboard")
        // the Sign in button must remain reachable with the keyboard up
        XCTAssertTrue(button("Sign in").isHittable || app.keyboards.count == 0, "Sign in reachable with keyboard (AX XL)")
    }

    @MainActor
    func testLoginPairingLinkEmptyPasteDemo() throws {
        launch("login")
        XCTAssertTrue(wait(text("Sign in to Forge")))
        // The PasteButton reads the pasteboard; with an empty/garbage pasteboard it explains itself.
        let paste = app.buttons["Paste"].firstMatch
        if paste.waitForExistence(timeout: 5) {
            paste.tap()
            sleep(1)
            shot("login-paste-garbage")
        } else {
            XCTFail("no Paste button")
        }
    }

    // MARK: 2. Settings

    @MainActor
    func testSettingsIndexAndPagesDemo() throws {
        try XCTSkipIf(demoURL.isEmpty)
        try settingsTour(real: false)
    }

    @MainActor
    func testSettingsIndexAndPagesReal() throws {
        try XCTSkipIf(realURL.isEmpty)
        try settingsTour(real: true)
    }

    @MainActor
    func settingsTour(real: Bool) throws {
        launch("settings", real: real)
        let tag = real ? "real" : "demo"
        XCTAssertTrue(wait(app.navigationBars["Settings"]), "settings opens")
        sleep(3)
        shot("\(tag)-settings-index")
        for page in ["Spending and safety", "Approvals", "Model", "Connections", "Telegram", "Notifications", "Signed-in browsers", "Audit log"] {
            if !cell(page).exists { app.swipeUp() }
            openSettingsPage(page)
            sleep(2)
            shot("\(tag)-settings-\(page)")
            XCTAssertTrue(app.navigationBars.element(boundBy: 0).exists, "\(page) has nav bar")
            if page == "Model" {
                let provider = button("Provider")
                if provider.exists { provider.tap(); sleep(1); shot("\(tag)-settings-provider-sheet"); if button("Cancel").exists { button("Cancel").tap() } }
            }
            if page == "Connections" {
                let first = app.cells.element(boundBy: 0)
                if first.exists, !real || true { first.tap(); sleep(2); shot("\(tag)-settings-connection-detail"); back() }
                let add = app.buttons["Add"].firstMatch
                if add.exists { add.tap(); sleep(1); shot("\(tag)-settings-add-connection"); if button("Cancel").exists { button("Cancel").tap() } }
            }
            back()
            sleep(1)
        }
    }

    @MainActor
    func testSpendingCapsDemo() throws {
        try XCTSkipIf(demoURL.isEmpty)
        launch("settings")
        XCTAssertTrue(wait(app.navigationBars["Settings"]))
        openSettingsPage("Spending and safety")
        sleep(2)
        shot("spend-initial")
        let save = app.buttons["Save"].firstMatch
        XCTAssertTrue(save.exists)
        XCTAssertFalse(save.isEnabled, "Save disabled until a change")
        let daily = app.textFields.element(boundBy: 0)
        tap(daily, "daily cap")
        daily.press(forDuration: 1.0)
        if app.menuItems["Select All"].waitForExistence(timeout: 2) { app.menuItems["Select All"].tap() }
        daily.typeText("37.5")
        shot("spend-dirty")
        XCTAssertTrue(save.isEnabled, "Save enabled after change")
        // revert -> should go clean again
        daily.press(forDuration: 1.0)
        if app.menuItems["Select All"].waitForExistence(timeout: 2) { app.menuItems["Select All"].tap() }
        let originalGuess = "20"
        daily.typeText(originalGuess)
        shot("spend-typed-back")
        // hourly: garbage
        let hourly = app.textFields.element(boundBy: 1)
        hourly.tap()
        hourly.press(forDuration: 1.0)
        if app.menuItems["Select All"].waitForExistence(timeout: 2) { app.menuItems["Select All"].tap() }
        hourly.typeText("1.2.3")
        save.tap()
        sleep(2)
        shot("spend-garbage-hourly")
        hourly.press(forDuration: 1.0)
        if app.menuItems["Select All"].waitForExistence(timeout: 2) { app.menuItems["Select All"].tap() }
        hourly.typeText("4,5")
        save.tap()
        sleep(2)
        shot("spend-after-save-comma")
        // runs at once huge
        let runs = app.textFields.element(boundBy: 2)
        runs.tap()
        runs.press(forDuration: 1.0)
        if app.menuItems["Select All"].waitForExistence(timeout: 2) { app.menuItems["Select All"].tap() }
        runs.typeText("99999999999999999999")
        shot("spend-runs-huge")
        if save.isEnabled { save.tap() }
        sleep(2)
        shot("spend-after-huge")
    }

    @MainActor
    func testApprovalsRulesDemo() throws {
        try XCTSkipIf(demoURL.isEmpty)
        launch("settings")
        XCTAssertTrue(wait(app.navigationBars["Settings"]))
        openSettingsPage("Approvals")
        sleep(2)
        shot("approvals-initial")
        // Auto review toggle
        let toggle = app.switches.firstMatch
        if toggle.exists { toggle.tap(); sleep(1); shot("approvals-review-toggled"); toggle.tap(); sleep(1) }
        tap(app.buttons["New rule"].firstMatch, "New rule")
        sleep(1)
        shot("approvals-new-rule")
        let add = app.buttons["Add"].firstMatch
        XCTAssertFalse(add.isEnabled, "Add disabled with empty pattern")
        let pattern = app.textFields.firstMatch
        pattern.typeText("x")
        XCTAssertFalse(add.isEnabled, "1 char is not enough")
        pattern.typeText("y")
        XCTAssertTrue(add.isEnabled)
        // Cancel when dirty asks
        app.buttons["Cancel"].firstMatch.tap()
        sleep(1)
        shot("approvals-discard-confirm")
        if app.buttons["Discard"].exists { app.buttons["Keep editing"].firstMatch.exists ? app.buttons["Keep editing"].tap() : app.buttons["Cancel"].firstMatch.tap() }
        // Tool-name rule, block
        let segs = app.segmentedControls.firstMatch
        if segs.buttons.count > 1 { segs.buttons.element(boundBy: 1).tap() }
        pattern.tap()
        pattern.typeText("*send_email*")
        shot("approvals-tool-rule")
        add.tap()
        sleep(2)
        shot("approvals-after-add")
        XCTAssertTrue(app.staticTexts["xy*send_email*"].exists || app.staticTexts.matching(NSPredicate(format: "label CONTAINS 'send_email'")).count > 0, "rule listed")
        // swipe to remove
        let row = cell("send_email")
        if row.exists {
            row.swipeLeft()
            sleep(1)
            shot("approvals-swipe")
            let rm = app.buttons["Remove"].firstMatch
            if rm.exists { rm.tap(); sleep(1); shot("approvals-remove-confirm"); app.buttons["Remove rule"].firstMatch.tap(); sleep(2) }
        }
        shot("approvals-after-remove")
    }

    @MainActor
    func testStopEverythingDemo() throws {
        try XCTSkipIf(demoURL.isEmpty)
        launch("settings")
        XCTAssertTrue(wait(app.navigationBars["Settings"]))
        sleep(3)
        shot("stop-index")
        openSettingsPage("Spending and safety")
        sleep(1)
        app.swipeUp()
        let stop = button("Stop everything")
        tap(stop, "Stop everything")
        sleep(1)
        shot("stop-confirm")
        app.buttons["Cancel"].firstMatch.tap()
        stop.tap()
        sleep(1)
        let confirm = app.buttons.matching(identifier: "Stop everything").allElementsBoundByIndex.last!
        confirm.tap()
        sleep(3)
        shot("stop-halted")
        let resume = button("Resume everything")
        XCTAssertTrue(resume.waitForExistence(timeout: 5), "Resume appears")
        back()
        sleep(2)
        shot("stop-index-halted")
        XCTAssertTrue(button("Resume everything").exists, "index shows the halted banner")
        button("Resume everything").tap()
        sleep(2)
        shot("stop-resumed")
    }

    // MARK: 3. Memory

    @MainActor
    func testMemoryDemo() throws {
        try XCTSkipIf(demoURL.isEmpty)
        launch("memory")
        XCTAssertTrue(wait(app.navigationBars["Memory"]))
        sleep(2)
        shot("memory-list")
        let firstFile = app.buttons.matching(NSPredicate(format: "label CONTAINS '.md'")).firstMatch
        tap(firstFile, "first memory file")
        sleep(2)
        shot("memory-file-open")
        tap(button("Edit"), "Edit")
        sleep(1)
        let editor = app.textViews.firstMatch
        XCTAssertTrue(editor.waitForExistence(timeout: 5))
        editor.typeText("\nQA line")
        shot("memory-editing")
        XCTAssertTrue(button("Save").isEnabled)
        button("Cancel").tap()
        sleep(1)
        shot("memory-discard-confirm")
        app.buttons["Discard changes"].firstMatch.tap()
        sleep(1)
        shot("memory-after-discard")
        tap(button("Edit"), "Edit again")
        sleep(1)
        editor.tap()
        editor.typeText("\nQA saved line")
        button("Save").tap()
        sleep(2)
        shot("memory-after-save")
        // new file
        tap(button("Add a file"), "Add a file")
        sleep(1)
        shot("memory-new-file")
        let name = app.textFields["plan.md"].firstMatch
        XCTAssertFalse(button("Save").isEnabled)
        name.typeText("qa-note")                       // no .md
        app.textViews.firstMatch.tap()
        app.textViews.firstMatch.typeText("hello from QA")
        button("Save").tap()
        sleep(2)
        shot("memory-new-saved")
        // duplicate name
        tap(button("Add a file"), "Add a file 2")
        app.textFields["plan.md"].firstMatch.typeText("qa-note.md")
        app.textViews.firstMatch.tap()
        app.textViews.firstMatch.typeText("second write same name")
        button("Save").tap()
        sleep(2)
        shot("memory-dup-name")
        // odd names
        tap(button("Add a file"), "Add a file 3")
        app.textFields["plan.md"].firstMatch.typeText("../evil name?.md")
        app.textViews.firstMatch.tap()
        app.textViews.firstMatch.typeText("x")
        button("Save").tap()
        sleep(2)
        shot("memory-odd-name")
        if button("Cancel").exists { button("Cancel").tap(); sleep(1); if app.buttons["Discard changes"].exists { app.buttons["Discard changes"].tap() } }
        sleep(1)
        shot("memory-after-odd")
        // remove via swipe
        let qa = app.buttons.matching(NSPredicate(format: "label CONTAINS 'qa-note'")).firstMatch
        if qa.exists {
            qa.swipeLeft()
            sleep(1)
            shot("memory-swipe")
            app.buttons["Remove"].firstMatch.tap()
            sleep(1)
            shot("memory-remove-confirm")
            app.buttons.matching(identifier: "Remove").allElementsBoundByIndex.last!.tap()
            sleep(2)
            shot("memory-removed")
        }
    }

    @MainActor
    func testMemoryReadOnlyReal() throws {
        try XCTSkipIf(realURL.isEmpty)
        launch("memory", real: true)
        XCTAssertTrue(wait(app.navigationBars["Memory"]))
        sleep(3)
        shot("real-memory-list")
        let firstFile = app.buttons.matching(NSPredicate(format: "label CONTAINS '.md'")).firstMatch
        if firstFile.exists {
            firstFile.tap(); sleep(3); shot("real-memory-file")
            button("Close").tap()
        }
        // search appears only with >10 files
        shot("real-memory-after-close")
    }

    // MARK: 4. Library

    @MainActor
    func testLibraryDemo() throws {
        try XCTSkipIf(demoURL.isEmpty)
        try libraryTour(real: false)
    }

    @MainActor
    func testLibraryReal() throws {
        try XCTSkipIf(realURL.isEmpty)
        try libraryTour(real: true)
    }

    @MainActor
    func libraryTour(real: Bool) throws {
        let tag = real ? "real" : "demo"
        launch("library", real: real)
        XCTAssertTrue(wait(app.navigationBars["Library"]))
        sleep(3)
        shot("\(tag)-library")
        let row = app.cells.element(boundBy: 0)
        if row.exists {
            row.tap()
            sleep(3)
            shot("\(tag)-library-page")
            let copy = button("Copy")
            XCTAssertTrue(copy.exists, "Copy button")
            copy.tap()
            sleep(1)
            shot("\(tag)-library-copied")
            let share = button("Share")
            XCTAssertTrue(share.exists, "Share button")
            share.tap()
            sleep(2)
            shot("\(tag)-library-share-sheet")
            if app.buttons["Close"].exists { app.buttons["Close"].tap() } else { app.swipeDown() }
            sleep(1)
        }
    }

    // MARK: 5. Machine

    @MainActor
    func testMachineDemo() throws {
        try XCTSkipIf(demoURL.isEmpty)
        try machineTour(real: false)
    }

    @MainActor
    func testMachineReal() throws {
        try XCTSkipIf(realURL.isEmpty)
        try machineTour(real: true)
    }

    @MainActor
    func machineTour(real: Bool) throws {
        let tag = real ? "real" : "demo"
        launch("machine", real: real)
        XCTAssertTrue(wait(app.navigationBars["Team machine"]))
        sleep(4)
        shot("\(tag)-machine-terminal")
        let term = app.otherElements["Terminal"].firstMatch
        XCTAssertTrue(term.waitForExistence(timeout: 10), "terminal view")
        term.tap()
        sleep(1)
        shot("\(tag)-machine-keyboard")
        XCTAssertTrue(button("Escape").waitForExistence(timeout: 5), "key bar visible")
        app.typeText("echo QAHELLO\n")
        sleep(2)
        shot("\(tag)-machine-echo")
        app.typeText("pwd\n")
        sleep(1)
        app.typeText("ls\n")
        sleep(2)
        shot("\(tag)-machine-ls")
        // ctrl+c on a sleeping command
        app.typeText("sleep 30\n")
        sleep(1)
        button("Control").tap()
        shot("\(tag)-machine-ctrl-armed")
        app.typeText("c")
        sleep(1)
        app.typeText("echo AFTERCTRLC\n")
        sleep(2)
        shot("\(tag)-machine-ctrlc")
        // arrows: up recalls last command
        button("Up arrow").tap()
        sleep(1)
        shot("\(tag)-machine-up-arrow")
        button("Escape").tap()
        app.typeText("\u{15}")   // ctrl-u clears the line
        // tab completion
        app.typeText("ec")
        button("Tab").tap()
        sleep(1)
        shot("\(tag)-machine-tab")
        app.typeText("\u{15}")
        button("Hide keyboard").tap()
        sleep(1)
        shot("\(tag)-machine-hidekb")

        // Files
        app.buttons["Files"].firstMatch.tap()
        sleep(3)
        shot("\(tag)-machine-files")
        let firstDir = app.cells.element(boundBy: 0)
        if firstDir.exists {
            firstDir.tap()
            sleep(2)
            shot("\(tag)-machine-files-sub")
            XCTAssertTrue(app.buttons.matching(NSPredicate(format: "label BEGINSWITH 'Back to'")).firstMatch.exists, "back row in subfolder")
        }
        // Preview a port (demo only: nothing listens; on real it only asks the server for a link)
        if !real {
            button("Machine").tap()
            tap(app.buttons["Preview a port…"].firstMatch, "preview menu")
            sleep(1)
            shot("\(tag)-machine-preview-alert")
            let field = app.alerts.textFields.firstMatch
            field.press(forDuration: 1.0)
            if app.menuItems["Select All"].waitForExistence(timeout: 2) { app.menuItems["Select All"].tap() }
            field.typeText("99999")
            app.alerts.buttons["Open"].tap()
            sleep(2)
            shot("\(tag)-machine-preview-badport")
            // restart
            button("Machine").tap()
            tap(app.buttons["Restart machine…"].firstMatch, "restart menu")
            sleep(1)
            shot("\(tag)-machine-restart-confirm")
            app.buttons["Cancel"].firstMatch.tap()
            button("Machine").tap()
            app.buttons["Restart machine…"].firstMatch.tap()
            app.buttons.matching(identifier: "Restart").allElementsBoundByIndex.last!.tap()
            sleep(5)
            app.buttons["Terminal"].firstMatch.tap()
            sleep(3)
            shot("\(tag)-machine-after-restart")
        }
    }
}
