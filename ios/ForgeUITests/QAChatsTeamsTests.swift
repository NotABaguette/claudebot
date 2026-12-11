import XCTest

/// QA drive of the chat list, new chat / team editor, team settings, Bots list and bot editor.
/// Destructive tests (delete) only run against the demo server; the real-server tests only touch things named "QA ".
final class QAChatsTeamsTests: XCTestCase {
    static let out = "/private/tmp/claude-501/s/500170672927/scratchpad/qa/chats-teams"
    static let dark = ["-AppleInterfaceStyle", "Dark"]
    static let ax = ["-UIPreferredContentSizeCategoryName", "UICTContentSizeCategoryAccessibilityXL"]

    /// True when pointed at the owner's real server (set FORGE_REAL=1 alongside).
    var real: Bool { ProcessInfo.processInfo.environment["FORGE_REAL"] == "1" }

    override func setUpWithError() throws {
        continueAfterFailure = true
        try XCTSkipIf(ForgeUI.demoURL.isEmpty, "FORGE_DEMO_URL not set")
        XCUIDevice.shared.orientation = .portrait
    }

    // MARK: helpers

    @MainActor func shot(_ name: String) {
        ForgeUI.shot(name, self)
        let s = XCUIScreen.main.screenshot()
        try? s.pngRepresentation.write(to: URL(fileURLWithPath: "\(Self.out)/\(real ? "real-" : "")\(name).png"))
    }

    @MainActor func launch(route: String? = "chats", extra: [String] = []) -> XCUIApplication {
        let app = ForgeUI.launch(route: route, extra: extra)
        XCTAssertTrue(app.navigationBars.firstMatch.waitForExistence(timeout: 25), "app did not load")
        sleep(3)
        return app
    }

    @MainActor func row(_ app: XCUIApplication, _ title: String) -> XCUIElement {
        app.buttons.matching(NSPredicate(format: "label BEGINSWITH %@", title)).firstMatch
    }

    /// Swipes the form up until `el` exists (lists are lazy), at most 8 times.
    @MainActor func scrollTo(_ app: XCUIApplication, _ el: XCUIElement) {
        var n = 0
        while !el.exists && n < 8 { app.swipeUp(); n += 1 }
    }

    @MainActor func menuItem(_ app: XCUIApplication, _ title: String) -> XCUIElement {
        app.buttons.matching(NSPredicate(format: "label BEGINSWITH %@", title)).firstMatch
    }

    @MainActor func dump(_ app: XCUIApplication, _ name: String) {
        try? app.debugDescription.write(toFile: "\(Self.out)/\(name).txt", atomically: true, encoding: .utf8)
    }

    // MARK: chat list

    @MainActor func testA_ChatListLightDarkAX() {
        var app = launch()
        shot("list-light")
        dump(app, "list-tree")
        app.terminate()
        app = launch(extra: Self.dark)
        shot("list-dark")
        app.terminate()
        app = launch(extra: Self.ax)
        shot("list-ax")
        app.terminate()
        app = launch(extra: Self.ax + Self.dark)
        shot("list-ax-dark")
    }

    @MainActor func testB0_SearchDiag() {
        let app = launch()
        shot("search-diag-0")
        app.swipeDown()
        sleep(1)
        shot("search-diag-pulled")
        dump(app, "search-diag-tree")
        let any = app.searchFields.firstMatch.exists || app.textFields["Find a chat"].exists || app.otherElements["Find a chat"].exists
        XCTAssertTrue(any, "no search field anywhere on the chat list (searchable prompt 'Find a chat')")
    }

    @MainActor func testB_Search() {
        let app = launch()
        let search = app.searchFields.firstMatch
        XCTAssertTrue(search.waitForExistence(timeout: 5))
        search.tap()
        search.typeText("Growth")
        shot("search-growth")
        XCTAssertTrue(row(app, "Growth lab").exists)
        XCTAssertFalse(row(app, "Tidepool").exists, "non matching row still shown")
        search.clearText()
        search.typeText("zzzzqq")
        shot("search-none")
        XCTAssertTrue(app.staticTexts.matching(NSPredicate(format: "label CONTAINS 'No Results'")).firstMatch.waitForExistence(timeout: 3))
        search.clearText()
        search.typeText("   ")
        shot("search-spaces")
        search.clearText()
        search.typeText("writer")
        shot("search-botname")
        search.clearText()
        search.typeText("😀")
        shot("search-emoji")
        app.buttons["Cancel"].tap()
        shot("search-cancelled")
        XCTAssertTrue(row(app, "Tidepool").exists)
    }

    @MainActor func testC_SwipeReadUnread() {
        let app = launch()
        let r = row(app, "Growth lab")
        XCTAssertTrue(r.exists)
        r.swipeRight()
        shot("swipe-leading")
        dump(app, "swipe-leading-tree")
        let unreadBtn = app.buttons["Unread"]
        if unreadBtn.exists { unreadBtn.tap() } else { XCTFail("no Unread button after leading swipe") }
        shot("after-unread")
        XCTAssertTrue(app.buttons.matching(NSPredicate(format: "label BEGINSWITH 'Growth lab, unread'")).firstMatch.waitForExistence(timeout: 3), "row not marked unread")
        row(app, "Growth lab").swipeRight()
        shot("swipe-leading-2")
        XCTAssertTrue(app.buttons["Read"].exists, "Read button missing on unread row")
        app.buttons["Read"].tap()
        shot("after-read")
        row(app, "Writing desk").swipeRight(velocity: .fast)
        sleep(1)
        shot("after-fullswipe")
    }

    @MainActor func testD_SwipeDelete() throws {
        try XCTSkipIf(real, "destructive: demo only")
        let app = launch()
        app.swipeUp()
        row(app, "Writing desk").swipeLeft()
        shot("swipe-trailing")
        app.buttons["Delete"].tap()
        shot("delete-confirm")
        dump(app, "delete-confirm-tree")
        XCTAssertFalse(app.buttons["Cancel"].exists, "delete confirmation has a Cancel button (expected none: popover)")
        app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.65)).tap()
        sleep(1)
        XCTAssertTrue(row(app, "Writing desk").exists, "row vanished after cancel")
        shot("delete-cancelled")
        row(app, "Writing desk").swipeLeft()
        app.buttons["Delete"].tap()
        let confirm = app.buttons["Delete chat"]
        XCTAssertTrue(confirm.waitForExistence(timeout: 3))
        confirm.tap()
        sleep(2)
        shot("delete-done")
        XCTAssertFalse(row(app, "Writing desk").exists, "row still there after delete")
    }

    @MainActor func testE_LongPressMenu() {
        let app = launch()
        let target = real ? app.cells.firstMatch : row(app, "Growth lab")
        target.press(forDuration: 1.2)
        sleep(1)
        shot("longpress")
        dump(app, "longpress-tree")
        for l in ["Background work", "Delete"] {
            XCTAssertTrue(app.buttons[l].exists, "context menu missing \(l)")
        }
        // dismiss without acting (real: never mark anything)
        if real { app.tap(); return }
        app.buttons["Mark as unread"].tap()
        sleep(1)
        shot("longpress-marked")
        row(app, "Growth lab").press(forDuration: 1.2)
        sleep(1)
        XCTAssertTrue(app.buttons["Mark as read"].exists, "menu didn't flip to Mark as read")
        app.buttons["Team settings"].tap()
        sleep(2)
        shot("longpress-settings")
        XCTAssertTrue(app.navigationBars["Team settings"].exists)
    }

    @MainActor func testF_ComposeMenu() {
        let app = launch()
        app.buttons["New chat"].tap()
        sleep(1)
        shot("compose-menu")
        dump(app, "compose-menu-tree")
        XCTAssertTrue(menuItem(app, "Build a team").exists)
        XCTAssertTrue(menuItem(app, "Pick bots yourself").exists)
        menuItem(app, "Build a team").tap()
        sleep(1)
        shot("compose-build")
        XCTAssertTrue(app.tabBars.buttons["Build"].isSelected, "Build tab not selected")
        app.tabBars.buttons["Chats"].tap()
        app.buttons["New chat"].tap()
        menuItem(app, "Pick bots yourself").tap()
        sleep(1)
        shot("compose-pick")
        XCTAssertTrue(app.navigationBars["New chat"].exists)
        app.buttons["Cancel"].tap()
        sleep(1)
        shot("compose-cancelled")
    }

    @MainActor func testG_RapidDoubleTaps() {
        let app = launch()
        let b = app.buttons["New chat"]
        b.tap(); if b.exists && b.isHittable { b.tap() }
        sleep(1)
        shot("double-menu")
        if menuItem(app, "Pick bots yourself").exists { menuItem(app, "Pick bots yourself").doubleTap() }
        sleep(2)
        shot("double-pick")
        if app.buttons["Cancel"].exists { app.buttons["Cancel"].doubleTap() }
        sleep(1)
        shot("double-after")
        (real ? app.cells.firstMatch : row(app, "Growth lab")).doubleTap()
        sleep(2)
        shot("double-row")
        app.navigationBars.buttons.firstMatch.tap()
        sleep(1)
        shot("double-row-back")
    }

    // MARK: new chat

    @MainActor func openPick(_ app: XCUIApplication) {
        app.buttons["New chat"].tap()
        menuItem(app, "Pick bots yourself").tap()
        XCTAssertTrue(app.navigationBars["New chat"].waitForExistence(timeout: 5))
        sleep(1)
    }

    @MainActor func testH_NewTeamFlow() {
        let app = launch()
        openPick(app)
        shot("new-empty")
        dump(app, "new-empty-tree")
        let start = app.buttons["Pick at least one bot"]
        XCTAssertTrue(start.exists, "disabled start button label missing")
        XCTAssertFalse(start.isEnabled)
        let botRows = app.buttons.matching(NSPredicate(format: "value == 'Not on the team'"))
        XCTAssertGreaterThanOrEqual(botRows.count, 2)
        botRows.element(boundBy: 0).tap()
        shot("new-one")
        botRows.element(boundBy: 0).tap()
        shot("new-two")
        dump(app, "new-two-tree")
        XCTAssertTrue(app.buttons["Start chat"].isEnabled)
        let picked = app.buttons.matching(NSPredicate(format: "value == 'On the team'"))
        XCTAssertEqual(picked.count, 2)
        picked.element(boundBy: 1).swipeRight()
        shot("new-swipe-lead")
        if app.buttons["Make lead"].exists { app.buttons["Make lead"].tap() }
        shot("new-lead")
        let name = app.textFields.element(boundBy: 0)
        name.tap(); name.typeText("QA squad 🚀")
        shot("new-named")
        let goalV = app.textViews["Team goal"]
        scrollTo(app, goalV)
        shot("new-scrolled1")
        let goal = goalV.exists ? goalV : app.textFields["Team goal"]
        if goal.exists { goal.tap(); goal.typeText("Ship the QA report") } else { XCTFail("no goal field"); dump(app, "new-goal-missing") }
        let yolo = app.switches.matching(NSPredicate(format: "label CONTAINS 'YOLO'")).firstMatch
        scrollTo(app, yolo)
        shot("new-scrolled2")
        if yolo.exists {
            yolo.tap()
            sleep(1)
            shot("new-yolo-alert")
            if app.alerts.buttons["Cancel"].exists { app.alerts.buttons["Cancel"].tap() }
            sleep(1)
            XCTAssertEqual(yolo.value as? String, "0", "yolo toggled on after cancel")
            if !real { yolo.tap(); app.alerts.buttons["Turn on"].tap(); sleep(1); shot("new-yolo-on") }
        } else { XCTFail("no yolo toggle"); dump(app, "new-yolo-missing") }
        app.buttons["Start chat"].tap()
        sleep(3)
        shot("new-created")
        dump(app, "new-created-tree")
    }

    @MainActor func testI_NewChatLongName() {
        let app = launch()
        openPick(app)
        let botRows = app.buttons.matching(NSPredicate(format: "value == 'Not on the team'"))
        botRows.element(boundBy: 0).tap()
        let name = app.textFields.element(boundBy: 0)
        name.tap()
        name.typeText("QA " + String(repeating: "Extraordinarily long team name ", count: 12))
        shot("new-longname")
        app.buttons["Start chat"].tap()
        sleep(3)
        shot("new-longname-created")
        app.navigationBars.buttons.firstMatch.tap()
        sleep(1)
        shot("new-longname-list")
    }

    @MainActor func testJ_NewChatSolo() {
        let app = launch()
        openPick(app)
        let botRows = app.buttons.matching(NSPredicate(format: "value == 'Not on the team'"))
        botRows.element(boundBy: 0).tap()
        let name = app.textFields.element(boundBy: 0)
        name.tap(); name.typeText("QA solo")
        shot("new-solo")
        XCTAssertFalse(app.textFields["Team goal"].exists, "goal field shown for solo")
        app.buttons["Start chat"].tap()
        sleep(3)
        shot("new-solo-created")
    }

    @MainActor func testK_NewChatDarkAX() {
        var app = launch(extra: Self.dark)
        openPick(app)
        let botRows = app.buttons.matching(NSPredicate(format: "value == 'Not on the team'"))
        botRows.element(boundBy: 0).tap(); botRows.element(boundBy: 0).tap()
        shot("new-dark")
        app.swipeUp(); app.swipeUp()
        shot("new-dark-2")
        app.terminate()
        app = launch(extra: Self.ax)
        openPick(app)
        shot("new-ax")
        app.swipeUp()
        shot("new-ax-2")
        app.swipeUp(); app.swipeUp(); app.swipeUp()
        shot("new-ax-3")
    }

    // MARK: team settings (demo only: edits an existing chat)

    @MainActor func testL_TeamSettings() throws {
        try XCTSkipIf(real, "edits existing chat: demo only")
        let app = launch(route: "team-settings")
        XCTAssertTrue(app.navigationBars["Team settings"].waitForExistence(timeout: 10))
        sleep(2)
        shot("ts-initial")
        dump(app, "ts-tree")
        let save = app.buttons["Save"]
        XCTAssertTrue(save.exists)
        XCTAssertFalse(save.isEnabled, "Save enabled with no change")
        let botRows = app.buttons.matching(NSPredicate(format: "value == 'Not on the team'"))
        if botRows.count > 0 { botRows.element(boundBy: 0).tap() }
        shot("ts-added")
        XCTAssertTrue(save.isEnabled, "Save not enabled after change")
        let picked = app.buttons.matching(NSPredicate(format: "value == 'On the team'"))
        picked.element(boundBy: picked.count - 1).tap()
        sleep(1)
        shot("ts-reverted")
        XCTAssertFalse(save.isEnabled, "Save still enabled after reverting")
        app.swipeUp()
        let gv = app.textViews["Team goal"]
        scrollTo(app, gv)
        let goal = gv.exists ? gv : app.textFields["Team goal"]
        if goal.exists {
            goal.tap(); goal.typeText(" extra")
            shot("ts-goal")
            XCTAssertTrue(save.isEnabled)
            save.tap()
            sleep(3)
            shot("ts-saved")
        } else { XCTFail("no goal field in team settings") }
    }

    @MainActor func testM_TeamSettingsDarkAX() throws {
        try XCTSkipIf(real, "demo only")
        var app = launch(route: "team-settings", extra: Self.dark)
        XCTAssertTrue(app.navigationBars["Team settings"].waitForExistence(timeout: 10))
        sleep(2)
        shot("ts-dark")
        app.swipeUp(); app.swipeUp()
        shot("ts-dark-2")
        app.terminate()
        app = launch(route: "team-settings", extra: Self.ax)
        sleep(3)
        shot("ts-ax")
        app.swipeUp(); app.swipeUp()
        shot("ts-ax-2")
    }

    // MARK: bots

    @MainActor func testN_BotsList() {
        let app = launch(route: "bots")
        sleep(3)
        shot("bots-list")
        dump(app, "bots-tree")
        XCTAssertTrue(app.navigationBars["Bots"].exists)
        XCTAssertGreaterThan(app.cells.count, 1)
        if real { return }
        app.cells.element(boundBy: 0).swipeLeft()
        shot("bots-swipe")
        app.buttons["Delete"].tap()
        shot("bots-delete-confirm")
        dump(app, "bots-delete-tree")
    }

    @MainActor func testO_BotsDeleteFlow() throws {
        try XCTSkipIf(real, "destructive: demo only")
        let app = launch(route: "bots")
        sleep(3)
        let byte = { app.buttons.matching(NSPredicate(format: "label BEGINSWITH 'Byte'")).firstMatch }
        XCTAssertTrue(byte().exists)
        byte().press(forDuration: 1.2)
        sleep(1)
        shot("bots-context")
        app.buttons["Delete"].tap()
        sleep(1)
        shot("bots-ctx-delete-confirm")
        XCTAssertFalse(app.buttons["Cancel"].exists)
        app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.7)).tap()
        sleep(1)
        XCTAssertTrue(byte().exists, "Byte vanished after dismissing confirm")
        byte().swipeLeft()
        app.buttons["Delete"].tap()
        let confirm = app.buttons["Delete bot"]
        XCTAssertTrue(confirm.waitForExistence(timeout: 3))
        confirm.tap()
        sleep(2)
        shot("bots-deleted")
        XCTAssertFalse(byte().exists, "bot still listed after delete")
        // chats that used Byte: does the chat list / team settings still behave?
        app.tabBars.buttons["Chats"].tap()
        sleep(2)
        shot("bots-deleted-chats")
        app.buttons.matching(NSPredicate(format: "label BEGINSWITH 'Tidepool'")).firstMatch.tap()
        sleep(3)
        shot("bots-deleted-chat-open")
    }

    @MainActor func testP_BotCreate() {
        let app = launch(route: "bots")
        sleep(3)
        app.buttons["New bot"].tap()
        sleep(2)
        shot("bot-new")
        dump(app, "bot-new-tree")
        let create = app.buttons["Give it a name"]
        XCTAssertTrue(create.exists)
        XCTAssertFalse(create.isEnabled)
        let preset = app.buttons.matching(NSPredicate(format: "label CONTAINS[c] 'Researcher' OR label CONTAINS[c] 'Writer'")).firstMatch
        if preset.exists { preset.tap() } else { XCTFail("no preset chip") }
        sleep(1)
        shot("bot-preset")
        let name = app.textFields["Name"]
        name.tap()
        name.clearText()
        name.typeText("QA Bot " + String(repeating: "x", count: 80))
        shot("bot-longname")
        let emoji = app.textFields["Emoji"]
        emoji.tap(); emoji.clearText(); emoji.typeText("🦊🦊🦊🦊🦊")
        shot("bot-emoji")
        let role = app.textFields["Role"]
        role.tap(); role.clearText(); role.typeText("Tests things")
        let instr = app.textFields["Personality and instructions"]
        if instr.exists { instr.tap(); instr.typeText("Be brutal.\nVery brutal.") }
        shot("bot-filled")
        dump(app, "bot-filled-tree")
        app.buttons["Create bot"].tap()
        sleep(3)
        shot("bot-created")
        XCTAssertTrue(app.navigationBars["Bots"].exists, "not back on list after create")
        XCTAssertTrue(app.staticTexts.matching(NSPredicate(format: "label CONTAINS 'QA Bot'")).firstMatch.exists, "new bot missing in list")
    }

    @MainActor func testQ_BotBlankName() {
        let app = launch(route: "bots")
        sleep(3)
        app.buttons["New bot"].tap()
        sleep(2)
        let name = app.textFields["Name"]
        name.tap(); name.typeText("   ")
        shot("bot-spaces")
        XCTAssertTrue(app.buttons["Give it a name"].exists, "button should still say Give it a name for spaces-only")
        XCTAssertFalse(app.buttons["Give it a name"].isEnabled, "create enabled with spaces only")
    }

    @MainActor func testR_BotEditExisting() throws {
        try XCTSkipIf(real, "edits existing bot: demo only")
        let app = launch(route: "bots")
        sleep(3)
        app.cells.element(boundBy: 0).tap()
        sleep(2)
        shot("bot-edit")
        dump(app, "bot-edit-tree")
        let save = app.buttons["Save"]
        XCTAssertTrue(save.exists)
        XCTAssertFalse(save.isEnabled)
        let role = app.textFields["Role"]
        role.tap(); role.typeText(" edited")
        XCTAssertTrue(save.isEnabled)
        shot("bot-edit-dirty")
        save.tap()
        sleep(2)
        shot("bot-edit-saved")
        app.navigationBars.buttons.firstMatch.tap()
        sleep(1)
        shot("bot-edit-list")
        XCTAssertTrue(app.staticTexts.matching(NSPredicate(format: "label CONTAINS 'edited'")).firstMatch.exists, "role edit not reflected in list")
    }

    @MainActor func testS_BotDeleteFromEditor() throws {
        try XCTSkipIf(real, "destructive: demo only")
        let app = launch(route: "bots")
        sleep(3)
        let before = app.cells.count
        app.cells.element(boundBy: 0).tap()
        sleep(2)
        app.swipeUp(); app.swipeUp(); app.swipeUp(); app.swipeUp()
        shot("bot-edit-bottom")
        app.buttons["Delete bot"].tap()
        sleep(1)
        shot("bot-edit-delete-confirm")
        app.buttons["Delete bot"].firstMatch.tap()
        sleep(3)
        shot("bot-edit-deleted")
        XCTAssertTrue(app.navigationBars["Bots"].exists)
        XCTAssertEqual(app.cells.count, before - 1)
    }

    @MainActor func testT_BotsDarkAX() {
        var app = launch(route: "bots", extra: Self.dark)
        sleep(3)
        shot("bots-dark")
        app.cells.element(boundBy: 0).tap(); sleep(2)
        shot("bot-edit-dark")
        app.swipeUp(); app.swipeUp()
        shot("bot-edit-dark-2")
        app.terminate()
        app = launch(route: "bots", extra: Self.ax)
        sleep(3)
        shot("bots-ax")
        app.cells.element(boundBy: 0).tap(); sleep(2)
        shot("bot-edit-ax")
        app.swipeUp(); app.swipeUp()
        shot("bot-edit-ax-2")
    }

    // MARK: navigation churn

    @MainActor func testU_NavigationChurn() {
        let app = launch()
        for i in 0..<6 {
            app.tabBars.buttons["Build"].tap()
            app.tabBars.buttons["Activity"].tap()
            app.tabBars.buttons["More"].tap()
            app.tabBars.buttons["Chats"].tap()
            (real ? app.cells.firstMatch.buttons.firstMatch : row(app, "Growth lab")).tap()
            XCTAssertTrue(app.navigationBars.firstMatch.waitForExistence(timeout: 5))
            if i % 2 == 0 {
                app.navigationBars.buttons.firstMatch.tap()
            } else {
                app.tabBars.buttons["Chats"].tap()
                if app.navigationBars.buttons.firstMatch.exists && !app.navigationBars["Chats"].exists { app.navigationBars.buttons.firstMatch.tap() }
            }
            XCTAssertTrue(app.navigationBars["Chats"].waitForExistence(timeout: 5), "not back at Chats on loop \(i)")
        }
        shot("churn-end")
    }

    @MainActor func testV_Rotation() {
        let app = launch()
        for o in [UIDeviceOrientation.landscapeLeft, .portrait, .landscapeRight, .portrait] {
            XCUIDevice.shared.orientation = o
            sleep(1)
            shot("rot-list-\(o.rawValue)")
        }
        XCUIDevice.shared.orientation = .landscapeLeft
        openPick(app)
        shot("rot-new-landscape")
        XCUIDevice.shared.orientation = .portrait
        sleep(1)
        shot("rot-new-portrait")
        app.buttons["Cancel"].tap()
        XCUIDevice.shared.orientation = .landscapeLeft
        sleep(1)
        (real ? app.cells.firstMatch : row(app, "Growth lab")).tap()
        sleep(2)
        shot("rot-chat-landscape")
        XCUIDevice.shared.orientation = .portrait
        sleep(1)
        shot("rot-chat-portrait")
    }
}

extension XCUIElement {
    func clearText() {
        guard let s = value as? String, !s.isEmpty, s != (placeholderValue ?? "") else { return }
        tap()
        typeText(String(repeating: XCUIKeyboardKey.delete.rawValue, count: s.count + 2))
    }
}
