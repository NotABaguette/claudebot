import XCTest
@testable import ForgeCore

final class StreamingTests: XCTestCase {
    func replay(_ name: String) throws -> (MessageAccumulator, [StreamUpdate]) {
        var parser = SSEParser()
        var acc = MessageAccumulator()
        var updates: [StreamUpdate] = []
        for line in try Fixture.lines(name) {
            if let ev = parser.feed(line) { updates += try acc.apply(data: ev.data) }
        }
        if let ev = parser.finish() { updates += try acc.apply(data: ev.data) }
        return (acc, updates)
    }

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

    func testPlainText() throws {
        let (acc, updates) = try replay("text")
        XCTAssertEqual(updates.first, .started(model: "claude-haiku-5-5"))
        XCTAssertEqual(updates.compactMap { if case .textDelta(let t) = $0 { return t } else { return nil } }.joined(), "Goal: ship the page.\nNext: Engineer builds the hero.")
        XCTAssertEqual(acc.stopReason, "end_turn")
        XCTAssertEqual(acc.content.count, 1)
        XCTAssertEqual(acc.content[0]["text"]?.string, "Goal: ship the page.\nNext: Engineer builds the hero.")
        XCTAssertEqual(acc.inputTokens, 120)
        XCTAssertEqual(acc.cacheReadTokens, 100)
        XCTAssertEqual(acc.outputTokens, 17)
        XCTAssertTrue(acc.done)
    }

    func testThinkingSignatureAndToolInputAreKeptExactly() throws {
        let (acc, updates) = try replay("thinking_tool")
        XCTAssertTrue(updates.contains(.thinkingDelta("The Engineer should ")))
        XCTAssertTrue(updates.contains(.toolStarted(name: "handoff")))
        XCTAssertEqual(acc.stopReason, "tool_use")
        let c = acc.content
        XCTAssertEqual(c.map(\.type), ["thinking", "text", "tool_use"])
        XCTAssertEqual(c[0]["thinking"]?.string, "The Engineer should build the schema.")
        XCTAssertEqual(c[0]["signature"]?.string, "sig-abc")
        XCTAssertEqual(acc.thinkingSummary, "The Engineer should build the schema.")
        XCTAssertEqual(acc.toolUses.count, 1)
        XCTAssertEqual(acc.toolUses[0]["input"], ["to": "Engineer", "task": "Design the API schema", "report_back": true])
        XCTAssertEqual(acc.message["role"]?.string, "assistant")
    }

    func testWebSearchCitations() throws {
        let (acc, updates) = try replay("websearch")
        XCTAssertTrue(updates.contains(.searching(query: "swiftui release notes")))
        XCTAssertEqual(acc.content.map(\.type), ["server_tool_use", "web_search_tool_result", "text"])
        XCTAssertEqual(acc.toolUses.count, 0, "server tools are not client tool calls")
        let turn = BotTurn(context: [], messages: [acc.message], model: acc.model)
        XCTAssertEqual(turn.displayText, "There are new APIs.")
        XCTAssertEqual(turn.citations, [Citation(url: "https://developer.apple.com/notes", title: "Release notes")])
    }

    func testFallbackDropsDeclinedModelBlocksBeforeMarker() throws {
        let (acc, updates) = try replay("fallback")
        XCTAssertTrue(updates.contains(.modelSwitched(from: "claude-opus-5-5", to: "claude-sonnet-5-5")))
        // thinking and the unpaired server_tool_use before the marker are dropped; the marker stays
        XCTAssertEqual(acc.content.map(\.type), ["fallback", "text"])
    }

    func testInvalidToolJSONIsFlagged() throws {
        var acc = MessageAccumulator()
        for l in [
            #"{"type":"content_block_start","index":0,"content_block":{"type":"tool_use","id":"t","name":"save_page","input":{}}}"#,
            #"{"type":"content_block_delta","index":0,"delta":{"type":"input_json_delta","partial_json":"{\"title\": \"Pl"}}"#,
            #"{"type":"content_block_stop","index":0}"#,
        ] { _ = try acc.apply(data: l) }
        XCTAssertNotNil(acc.toolUses[0]["input"]?["__invalid_json"])
    }

    func testErrorEventThrows() {
        var acc = MessageAccumulator()
        XCTAssertThrowsError(try acc.apply(data: #"{"type":"error","error":{"type":"overloaded_error","message":"Overloaded"}}"#)) { e in
            XCTAssertEqual(e as? StreamError, StreamError(type: "overloaded_error", message: "Overloaded"))
        }
    }
}
