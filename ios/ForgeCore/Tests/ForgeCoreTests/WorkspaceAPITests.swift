import XCTest
@testable import ForgeCore
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

/// A chat's Memory, Library and Machine, decoded from JSON shaped as the server sends it.
final class WorkspaceAPITests: XCTestCase {
    let client = BackendClient(config: BackendConfig(baseURL: URL(string: "https://forge.example.com")!, token: "t"))

    // MARK: memory (server memoryview.ts)

    func testDecodesMemoryView() throws {
        let json = """
        {"scopes":[
          {"scope":"shared","title":"Shared by the team","about":"The team's working agreement, plan, findings and decisions. Every bot on this team reads and writes it.","files":[{"path":"/charter.md","bytes":1280},{"path":"/plan.md","bytes":812}]},
          {"scope":"bot","botId":"bot_1","title":"Ada's own","about":"Only Ada reads and writes this: its notes and lessons about its own job.","files":[]},
          {"scope":"user","title":"About you","about":"What you prefer and are working on. Every bot on every team reads it.","files":[{"path":"/charter.md","bytes":20}]}
        ]}
        """
        let view = try BackendClient.decoder.decode(MemoryOverview.self, from: Data(json.utf8))
        XCTAssertEqual(view.scopes.count, 3)
        XCTAssertTrue(view.isTeam)

        let shared = view.scopes[0], bot = view.scopes[1], user = view.scopes[2]
        XCTAssertEqual(shared.id, "shared")
        XCTAssertEqual(bot.id, "botbot_1")
        XCTAssertEqual(bot.botId, "bot_1")
        XCTAssertEqual(shared.folder, "shared/")
        XCTAssertEqual(bot.folder, "mine/")
        XCTAssertEqual(user.folder, "user/")
        XCTAssertEqual(shared.files.map(\.name), ["charter.md", "plan.md"])
        XCTAssertEqual(shared.files[0].sizeLabel, "1.3 KB")
        XCTAssertEqual(shared.files[1].sizeLabel, "812 B")
        XCTAssertTrue(shared.isWorkingAgreement(shared.files[0]))
        XCTAssertFalse(shared.isWorkingAgreement(shared.files[1]))
        XCTAssertFalse(user.isWorkingAgreement(user.files[0]), "your own charter.md is not a working agreement")
        XCTAssertEqual(shared.emptyText, "Nothing written down yet. The team fills this in as it works: a plan, findings, decisions.")
        XCTAssertEqual(user.emptyText, "Nothing yet. Bots note your preferences here as they learn them.")
        XCTAssertEqual(bot.emptyText, "Nothing yet.")

        // a chat with one bot has no shared scope
        let solo = try BackendClient.decoder.decode(MemoryOverview.self, from: Data(#"{"scopes":[{"scope":"bot","botId":"b","title":"B's own","about":"","files":[]},{"scope":"user","title":"About you","about":"","files":[]}]}"#.utf8))
        XCTAssertFalse(solo.isTeam)
        // missing or new fields don't break it
        let odd = try BackendClient.decoder.decode(MemoryOverview.self, from: Data(#"{"scopes":[{"scope":"user","title":"About you","files":[{"path":"/a.md"}],"extra":1}]}"#.utf8))
        XCTAssertEqual(odd.scopes[0].files[0].bytes, 0)
        XCTAssertEqual(odd.scopes[0].about, "")
    }

    func testMemorySizes() {
        XCTAssertEqual(MemoryFileInfo.sizeLabel(0), "0 B")
        XCTAssertEqual(MemoryFileInfo.sizeLabel(1023), "1023 B")
        XCTAssertEqual(MemoryFileInfo.sizeLabel(1024), "1.0 KB")
        XCTAssertEqual(MemoryFileInfo.sizeLabel(1280), "1.3 KB", "1.25 rounds up, like toFixed(1)")
        XCTAssertEqual(MemoryFileInfo.sizeLabel(10 * 1024 + 51), "10.0 KB")
        XCTAssertEqual(MemoryFileInfo.sizeLabel(2_000_000), "1953.1 KB")
    }

    func testDecodesMemoryFileAndSave() throws {
        let file = try BackendClient.decoder.decode(MemoryFileContent.self, from: Data(##"{"path":"/plan.md","content":"# Plan\n- ship"}"##.utf8))
        XCTAssertEqual(file.path, "/plan.md")
        XCTAssertEqual(file.content, "# Plan\n- ship")

        let ok = try BackendClient.decoder.decode(MemorySaveResult.self, from: Data(#"{"status":"applied","reason":null}"#.utf8))
        XCTAssertTrue(ok.applied)
        XCTAssertNoThrow(try MemoryEdit.check(ok))
        let held = try BackendClient.decoder.decode(MemorySaveResult.self, from: Data(#"{"status":"pending","reason":"waits for review"}"#.utf8))
        XCTAssertThrowsError(try MemoryEdit.check(held)) { XCTAssertEqual($0.localizedDescription, "waits for review") }
        XCTAssertThrowsError(try MemoryEdit.check(MemorySaveResult(status: "pending"))) { XCTAssertEqual($0.localizedDescription, "Not saved") }
    }

    func testNewMemoryFileChecks() {
        XCTAssertEqual(MemoryEdit.newPath(" plan.md "), "/plan.md")
        XCTAssertEqual(MemoryEdit.newPath("//notes/a.md"), "/notes/a.md")
        XCTAssertEqual(MemoryEdit.newPath("  "), "/")
        XCTAssertThrowsError(try MemoryEdit.check(path: "/", content: "x")) { XCTAssertEqual($0.localizedDescription, "Give the file a name, like plan.md") }
        XCTAssertThrowsError(try MemoryEdit.check(path: "/a.md", content: " \n ")) { XCTAssertEqual($0.localizedDescription, "The file is empty") }
        XCTAssertNoThrow(try MemoryEdit.check(path: "/a.md", content: "x"))
    }

    func testMemoryRequests() throws {
        let bot = MemoryScope(scope: "bot", botId: "bot_1", title: "Ada's own")
        let r = client.memoryFileRequest("GET", chatId: "c1", scope: bot, path: "/c++ notes.md")
        XCTAssertEqual(r.httpMethod, "GET")
        XCTAssertEqual(r.url?.path, "/chats/c1/memory/file")
        let q = URLComponents(url: r.url!, resolvingAgainstBaseURL: false)!.percentEncodedQuery!
        XCTAssertEqual(q, "bot=bot_1&path=/c%2B%2B%20notes.md&scope=bot")
        XCTAssertEqual(r.value(forHTTPHeaderField: "Authorization"), "Bearer t")

        let user = MemoryScope(scope: "user", title: "About you")
        let d = client.memoryFileRequest("DELETE", chatId: "c1", scope: user, path: "/plan.md")
        XCTAssertEqual(d.httpMethod, "DELETE")
        XCTAssertEqual(d.url?.query, "path=/plan.md&scope=user", "no bot for a user scope")
    }

    // MARK: library (server chatlane.ts listPages / getPage)

    func testDecodesLibrary() throws {
        let list = try BackendClient.decoder.decode([LibraryPageInfo].self, from: Data(#"[{"title":"Launch plan","updated_at":"2026-12-09T10:00:00.000Z"},{"title":"Notes","updated_at":"2026-12-01 08:00:00"}]"#.utf8))
        XCTAssertEqual(list.map(\.title), ["Launch plan", "Notes"])
        XCTAssertEqual(list[0].updatedAt, "2026-12-09T10:00:00.000Z")
        XCTAssertEqual(list[0].id, "Launch plan")
        XCTAssertNotNil(Format.date(list[1].updatedAt))

        let page = try BackendClient.decoder.decode(LibraryPage.self, from: Data(##"{"title":"Launch plan","markdown":"# Launch\nSoon."}"##.utf8))
        XCTAssertEqual(page.markdown, "# Launch\nSoon.")
    }

    func testLibraryPageRequestEncodesTheTitle() {
        let r = client.libraryPageRequest(chatId: "c1", title: "Q1 / plan: 100% ready?")
        XCTAssertEqual(r.url?.absoluteString, "https://forge.example.com/chats/c1/pages/Q1%20%2F%20plan%3A%20100%25%20ready%3F")
        XCTAssertEqual(r.value(forHTTPHeaderField: "Authorization"), "Bearer t")
        let accents = client.libraryPageRequest(chatId: "c1", title: "Café")
        XCTAssertEqual(accents.url?.absoluteString, "https://forge.example.com/chats/c1/pages/Caf%C3%A9")
    }

    // MARK: machine (server machine.ts listDir / readText, index.ts preview)

    func testDecodesMachineFiles() throws {
        let folder = try BackendClient.decoder.decode(MachineFolder.self, from: Data(#"{"entries":[{"name":"src","type":"dir","size":4096},{"name":"current","type":"link","size":12},{"name":"README.md","type":"file","size":512},{"name":"big.log","type":"file","size":1600}]}"#.utf8))
        XCTAssertEqual(folder.entries.map(\.name), ["src", "current", "README.md", "big.log"])
        XCTAssertTrue(folder.entries[0].isDir)
        XCTAssertFalse(folder.entries[1].isDir)
        XCTAssertNil(folder.entries[0].sizeLabel, "folders have no size")
        XCTAssertNil(folder.entries[1].sizeLabel, "nor do links")
        XCTAssertEqual(folder.entries[2].sizeLabel, "512 B")
        XCTAssertEqual(folder.entries[3].sizeLabel, "2 KB")
        XCTAssertEqual(MachineEntry(name: "a", type: "file", size: 1536).sizeLabel, "2 KB", "Math.round rounds half up")
        XCTAssertNil(MachineEntry(name: "a", type: "file").sizeLabel)

        let read = try BackendClient.decoder.decode(MachineFileText.self, from: Data(#"{"content":"line 1\nline 2","totalLines":2,"startLine":1}"#.utf8))
        XCTAssertEqual(read.display, "line 1\nline 2")
        XCTAssertEqual(read.totalLines, 2)
        let text = try BackendClient.decoder.decode(MachineFileText.self, from: Data(#"{"text":"hi"}"#.utf8))
        XCTAssertEqual(text.display, "hi")
        let other = try BackendClient.decoder.decode(MachineFileText.self, from: Data(#"{"bytes":3}"#.utf8))
        XCTAssertTrue(other.display.contains("\"bytes\" : 3"), other.display)

        let preview = try BackendClient.decoder.decode(JSONValue.self, from: Data(#"{"url":"https://preview.example.com/preview/tok/"}"#.utf8))
        XCTAssertEqual(preview["url"]?.string, "https://preview.example.com/preview/tok/")
    }

    func testMachinePaths() {
        XCTAssertEqual(MachinePath.up("/workspace/src/app"), "/workspace/src")
        XCTAssertEqual(MachinePath.up("/workspace"), "/")
        XCTAssertEqual(MachinePath.up("/"), "/")
        XCTAssertEqual(MachinePath.child("/workspace", "src"), "/workspace/src")
        XCTAssertEqual(MachinePath.child("/", "etc"), "/etc")
        XCTAssertEqual(MachinePath.fileName("/workspace/src/main.ts"), "main.ts")
    }

    func testTerminalFrames() throws {
        XCTAssertEqual(try JSONValue.parse(MachineTerminal.input("ls -la\r")), ["type": "input", "data": "ls -la\r"])
        XCTAssertEqual(try JSONValue.parse(MachineTerminal.input("\u{1b}[A\"/")), ["type": "input", "data": "\u{1b}[A\"/"])
        XCTAssertEqual(try JSONValue.parse(MachineTerminal.resize(cols: 48, rows: 30)), ["type": "resize", "cols": 48, "rows": 30])
        XCTAssertEqual(MachineTerminal.incoming(#"{"type":"error","message":"terminal support (node-pty) is not installed on the server"}"#), .error("terminal support (node-pty) is not installed on the server"))
        XCTAssertEqual(MachineTerminal.incoming(#"{"type":"error"}"#), .error("error"))
        XCTAssertEqual(MachineTerminal.incoming("$ ls\r\n"), .output("$ ls\r\n"))
        XCTAssertEqual(MachineTerminal.incoming(#"{"type":"hello"}"#), .ignored)
        XCTAssertEqual(MachineTerminal.closed(reason: "shell exited"), "Closed: shell exited")
        XCTAssertEqual(MachineTerminal.closed(reason: ""), "Disconnected")
        XCTAssertEqual(MachineTerminal.closed(reason: nil), "Disconnected")

        let ws = client.terminalRequest(chatId: "c1", cols: 48, rows: 30)
        XCTAssertEqual(ws.url?.absoluteString, "wss://forge.example.com/chats/c1/machine/terminal?cols=48&rows=30")
        XCTAssertEqual(ws.value(forHTTPHeaderField: "Authorization"), "Bearer t")
    }
}
