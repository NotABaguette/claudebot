import XCTest

/// Shared helpers for UI tests that drive Forge against a local demo server
/// (`server/scripts/demo-server.sh`). Set FORGE_DEMO_URL / FORGE_DEMO_TOKEN in the test environment
/// (`TEST_RUNNER_FORGE_DEMO_URL=… xcodebuild test …`); each test then launches the app signed in
/// through the DEBUG launch arguments, optionally opening a route.
enum ForgeUI {
    static var demoURL: String { ProcessInfo.processInfo.environment["FORGE_DEMO_URL"] ?? "" }
    static var demoToken: String { ProcessInfo.processInfo.environment["FORGE_DEMO_TOKEN"] ?? "" }

    @MainActor
    static func launch(route: String? = nil, extra: [String] = []) -> XCUIApplication {
        let app = XCUIApplication()
        var args = ["-ForgeServer", demoURL, "-ForgeToken", demoToken]
        if let route { args += ["-ForgeRoute", route] }
        app.launchArguments = args + extra
        app.launch()
        return app
    }

    /// Saves a screenshot into the test results (visible in the .xcresult).
    @MainActor
    static func shot(_ name: String, _ test: XCTestCase) {
        let a = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
        a.name = name
        a.lifetime = .keepAlways
        test.add(a)
    }
}

final class SmokeTests: XCTestCase {
    @MainActor
    func testChatListOpens() throws {
        try XCTSkipIf(ForgeUI.demoURL.isEmpty, "FORGE_DEMO_URL not set")
        let app = ForgeUI.launch(route: "chats")
        XCTAssertTrue(app.staticTexts["Tidepool launch crew"].waitForExistence(timeout: 15))
        ForgeUI.shot("chats", self)
    }
}
