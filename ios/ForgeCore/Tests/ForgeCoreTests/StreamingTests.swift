import XCTest
@testable import ForgeCore

final class StreamingTests: XCTestCase {
    func testSSEParserHandlesCRLFCommentsAndMultilineData() {
        var p = SSEParser()
        XCTAssertNil(p.feed(": keep-alive\r"))
        XCTAssertNil(p.feed("event: ping\r"))
        XCTAssertNil(p.feed("data: {\"a\":\r"))
        XCTAssertNil(p.feed("data: 1}\r"))
        let ev = p.feed("\r")
        XCTAssertEqual(ev?.event, "ping")
        XCTAssertEqual(ev?.data, "{\"a\":\n1}")
        XCTAssertNil(p.feed(""))
    }
}
