import Foundation

// Skills: what the bots know how to do (learned, or installed from a repository) and how they keep getting better
// at it, as the web app's Skills screen reads them (server/src/learning.ts skillsView, packs.ts, improve.ts).

// MARK: - The library

/// One skill in the library (GET /skills).
public struct SkillSummary: Decodable, Sendable, Identifiable, Hashable {
    public var name: String
    public var description: String
    public var whenToUse: String
    /// learned | pack
    public var origin: String
    public var packId: String?
    /// Its other files (scripts, reference notes), besides SKILL.md.
    public var files: [String]
    public var hasScripts: Bool
    public var hasServer: Bool
    /// Still exactly as Forge ships it.
    public var builtIn: Bool
    public var versions: Int
    /// Across every version.
    public var uses: Int
    public var ups: Int
    public var downs: Int

    public var id: String { name }

    enum CodingKeys: String, CodingKey {
        case name, description, whenToUse, origin, packId, files, hasScripts, hasServer, builtIn, versions, uses, ups, downs
    }

    public init(name: String, description: String = "", whenToUse: String = "", origin: String = "learned", packId: String? = nil,
                files: [String] = [], hasScripts: Bool = false, hasServer: Bool = false, builtIn: Bool = false,
                versions: Int = 0, uses: Int = 0, ups: Int = 0, downs: Int = 0) {
        self.name = name; self.description = description; self.whenToUse = whenToUse; self.origin = origin; self.packId = packId
        self.files = files; self.hasScripts = hasScripts; self.hasServer = hasServer; self.builtIn = builtIn
        self.versions = versions; self.uses = uses; self.ups = ups; self.downs = downs
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        name = c.soft(.name, ""); description = c.soft(.description, ""); whenToUse = c.soft(.whenToUse, "")
        origin = c.soft(.origin, "learned"); packId = c.soft(.packId); files = c.soft(.files, [])
        hasScripts = c.flag(.hasScripts); hasServer = c.flag(.hasServer); builtIn = c.flag(.builtIn)
        versions = c.skillCount(.versions); uses = c.skillCount(.uses); ups = c.skillCount(.ups); downs = c.skillCount(.downs)
    }

    /// Installed from a repository (removed with its pack, not on its own).
    public var isFromPack: Bool { origin == "pack" }
    /// Learned by the bots: you can remove it.
    public var isLearned: Bool { origin == "learned" }

    /// "Installed", "Built in" or "Learned".
    public var originLabel: String { isFromPack ? "Installed" : builtIn ? "Built in" : "Learned" }

    /// "Used 3 times · 2 👍 1 👎 · 4 versions · from <pack>".
    public func statsLine(packName: String?) -> String {
        var s = uses > 0 ? "Used \(uses) time\(uses == 1 ? "" : "s")" : "Not used yet"
        if ups + downs > 0 { s += " · \(ups) 👍 \(downs) 👎" }
        if versions > 1 { s += " · \(versions) versions" }
        if let packName { s += " · from \(packName)" }
        return s
    }

    /// What Remove asks first.
    public var removeQuestion: String { "Remove \(name)? Its versions\(hasServer ? " and its tools" : "") go with it." }

    /// The file tabs: SKILL.md, then the others.
    public var fileTabs: [String] { ["SKILL.md"] + files }
}

/// One file of a skill (GET /skills/:name[?file=]).
public struct SkillDocument: Decodable, Sendable, Hashable {
    public var name: String
    public var content: String
    public var versionId: String
    public var files: [String]
    public var origin: String

    enum CodingKeys: String, CodingKey { case name, content, versionId, files, origin }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        name = c.soft(.name, ""); content = c.soft(.content, ""); versionId = c.soft(.versionId, "")
        files = c.soft(.files, []); origin = c.soft(.origin, "learned")
    }
}

// MARK: - Packs: skills installed from a repository

/// A skill in a repository (or installed from one).
public struct SkillPackSkill: Decodable, Sendable, Identifiable, Hashable {
    public var name: String
    public var description: String
    /// Where it is in the repository.
    public var path: String
    /// How many files it has.
    public var files: Int
    public var id: String { name }

    enum CodingKeys: String, CodingKey { case name, description, path, files }

    public init(name: String, description: String = "", path: String = "", files: Int = 0) {
        self.name = name; self.description = description; self.path = path; self.files = files
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        name = c.soft(.name, ""); description = c.soft(.description, ""); path = c.soft(.path, ""); files = c.skillCount(.files)
    }
}

/// A tool server a repository mentions (its .mcp.json). Only listed: you add the ones you want as connections.
public struct SkillPackServer: Decodable, Sendable, Identifiable, Hashable {
    public var name: String
    /// remote | stdio
    public var kind: String
    public var url: String?
    public var command: String?
    /// Why it can't simply be added, when it can't.
    public var note: String?
    public var id: String { name }

    enum CodingKeys: String, CodingKey { case name, kind, url, command, note }

    public init(name: String, kind: String = "remote", url: String? = nil, command: String? = nil, note: String? = nil) {
        self.name = name; self.kind = kind; self.url = url; self.command = command; self.note = note
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        name = c.soft(.name, ""); kind = c.soft(.kind, "remote"); url = c.soft(.url); command = c.soft(.command); note = c.soft(.note)
    }

    /// Its address, or the command that starts it.
    public var target: String { url ?? command ?? "" }
}

/// What is in a repository, before you install from it (POST /packs/preview).
public struct SkillPackPreview: Decodable, Sendable, Hashable {
    public var name: String
    public var url: String
    public var commit: String?
    public var skills: [SkillPackSkill]
    public var servers: [SkillPackServer]

    enum CodingKeys: String, CodingKey { case name, url, commit, skills, servers }

    public init(name: String, url: String, commit: String? = nil, skills: [SkillPackSkill] = [], servers: [SkillPackServer] = []) {
        self.name = name; self.url = url; self.commit = commit; self.skills = skills; self.servers = servers
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        name = c.soft(.name, ""); url = c.soft(.url, ""); commit = c.soft(.commit)
        skills = c.soft(.skills, []); servers = c.soft(.servers, [])
    }

    /// "<name>: N skill(s). Your bots will read what you install, so pick what you trust and need."
    public var summary: String {
        "\(name): \(skills.count) skill\(skills.count == 1 ? "" : "s"). Your bots will read what you install, so pick what you trust and need."
    }

    /// What is ticked at first: everything when there are 12 skills or fewer, nothing otherwise.
    public var initiallyPicked: Set<String> { skills.count <= 12 ? Set(skills.map(\.name)) : [] }
}

/// A repository skills were installed from (GET /packs).
public struct SkillPack: Decodable, Sendable, Identifiable, Hashable {
    public var id: String
    public var name: String
    public var url: String
    public var commit: String?
    public var skills: [SkillPackSkill]
    public var servers: [SkillPackServer]
    /// Installed skills a learned skill of the same name has replaced.
    public var replaced: [String]
    public var createdAt: String
    public var updatedAt: String

    enum CodingKeys: String, CodingKey { case id, name, url, commit, skills, servers, replaced, createdAt, updatedAt }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = c.soft(.id, ""); name = c.soft(.name, ""); url = c.soft(.url, ""); commit = c.soft(.commit)
        skills = c.soft(.skills, []); servers = c.soft(.servers, []); replaced = c.soft(.replaced, [])
        createdAt = c.soft(.createdAt, ""); updatedAt = c.soft(.updatedAt, "")
    }

    /// "N skill(s): a, b · updated 2d · abc1234".
    public func summary(now: Date = Date()) -> String {
        var s = "\(skills.count) skill\(skills.count == 1 ? "" : "s"): \(skills.map(\.name).joined(separator: ", ")) · updated \(Format.ago(updatedAt, now: now))"
        if let commit, !commit.isEmpty { s += " · \(commit.prefix(7))" }
        return s
    }

    /// "Replaced by your team's own version: a, b", or nil when none is.
    public var replacedNote: String? {
        replaced.isEmpty ? nil : "Replaced by your team's own version: \(replaced.joined(separator: ", "))"
    }

    /// What Remove asks first.
    public var removeQuestion: String { "Remove \(name) and its skills?" }
}

/// What installing from a repository did (POST /packs).
public struct SkillPackInstall: Decodable, Sendable {
    public var pack: SkillPack
    /// Skills another pack already provides, so they weren't installed twice.
    public var skipped: [String]

    enum CodingKeys: String, CodingKey { case pack, skipped }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        pack = try c.decode(SkillPack.self, forKey: .pack)
        skipped = c.soft(.skipped, [])
    }

    /// "Installed 3 skills (a, b already installed)".
    public var toast: String {
        let n = pack.skills.count
        return "Installed \(n) skill\(n == 1 ? "" : "s")" + (skipped.isEmpty ? "" : " (\(skipped.joined(separator: ", ")) already installed)")
    }
}

// MARK: - Problems bots ran into

/// A problem a bot reported while it worked (GET /problems).
public struct SkillProblem: Decodable, Sendable, Identifiable, Hashable {
    public var id: String
    public var chatId: String?
    public var runId: String?
    /// The bot's name.
    public var bot: String?
    public var what: String
    public var details: String?
    /// open | reviewed | dismissed
    public var status: String
    public var createdAt: String

    enum CodingKeys: String, CodingKey { case id, chatId, runId, bot, what, details, status, createdAt }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = c.soft(.id, ""); chatId = c.soft(.chatId); runId = c.soft(.runId); bot = c.soft(.bot)
        what = c.soft(.what, ""); details = c.soft(.details); status = c.soft(.status, "open"); createdAt = c.soft(.createdAt, "")
    }

    /// "<bot> in <chat> · <ago>" ("A bot", "a chat" when unknown; no " in …" without a chat).
    public func byline(chatTitle: String?, now: Date = Date()) -> String {
        var s = bot ?? "A bot"
        if chatId != nil { s += " in \(chatTitle ?? "a chat")" }
        return s + " · \(Format.ago(createdAt, now: now))"
    }
}

// MARK: - Getting better: the nightly review and practice sessions

/// What happens overnight: a practice session on the team's machine, a quick review, or nothing.
public enum SkillImproveMode: String, Sendable, CaseIterable, Identifiable, Codable {
    case practice, coach, off
    public var id: String { rawValue }
    /// The web app's segment labels.
    public var label: String {
        switch self {
        case .practice: "Practice session"
        case .coach: "Quick review"
        case .off: "Off"
        }
    }
}

/// How the teams improve themselves (GET/PUT /improve).
public struct SkillImproveSettings: Decodable, Sendable, Hashable {
    public var mode: SkillImproveMode
    /// The most one practice session may spend.
    public var budgetUsd: Double
    /// Bots may change skill instructions without your review.
    public var autoSkills: Bool
    /// ...and publish code (scripts, tool servers) without your review.
    public var autoTools: Bool

    enum CodingKeys: String, CodingKey { case mode, budgetUsd, autoSkills, autoTools }

    public init(mode: SkillImproveMode = .practice, budgetUsd: Double = 1, autoSkills: Bool = false, autoTools: Bool = false) {
        self.mode = mode; self.budgetUsd = budgetUsd; self.autoSkills = autoSkills; self.autoTools = autoTools
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        mode = SkillImproveMode(rawValue: c.soft(.mode, "practice")) ?? .practice
        budgetUsd = c.soft(.budgetUsd, 1); autoSkills = c.flag(.autoSkills); autoTools = c.flag(.autoTools)
    }

    /// The budget as the field shows it ("1", "0.5").
    public var budgetText: String { Self.budgetText(budgetUsd) }
    public static func budgetText(_ v: Double) -> String {
        var s = String(format: "%.2f", v)
        while s.hasSuffix("0") { s.removeLast() }
        if s.hasSuffix(".") { s.removeLast() }
        return s
    }

    /// A typed budget, if it is a number above 0 ("0,5" too). The server takes up to 20.
    public static func parseBudget(_ text: String) -> Double? {
        guard let n = Double(text.trimmingCharacters(in: .whitespaces).replacingOccurrences(of: ",", with: ".")), n.isFinite, n > 0 else { return nil }
        return n
    }
}

/// A change to the improve settings: only the fields set are sent.
public struct SkillImprovePatch: Encodable, Sendable {
    public var mode: SkillImproveMode?
    public var budgetUsd: Double?
    public var autoSkills: Bool?
    public var autoTools: Bool?
    public init(mode: SkillImproveMode? = nil, budgetUsd: Double? = nil, autoSkills: Bool? = nil, autoTools: Bool? = nil) {
        self.mode = mode; self.budgetUsd = budgetUsd; self.autoSkills = autoSkills; self.autoTools = autoTools
    }
}

/// What "Practice now" did (POST /chats/:id/practice): a run started, or why not.
public struct SkillPracticeResult: Decodable, Sendable {
    public var runId: String?
    public var skipped: String?

    enum CodingKeys: String, CodingKey { case runId, skipped }

    public init(runId: String? = nil, skipped: String? = nil) { self.runId = runId; self.skipped = skipped }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        runId = c.soft(.runId); skipped = c.soft(.skipped)
    }

    public var toast: String {
        if let runId, !runId.isEmpty { return "Practice session started. Its report will show up in the chat." }
        return "Not started: \(skipped ?? "")"
    }
}

// MARK: - Calls

extension BackendClient {
    /// Every skill, learned and installed.
    public func skillLibrary() async throws -> [SkillSummary] { try await send("GET", "skills") }

    /// SKILL.md, or another of the skill's files.
    public func skillDocument(name: String, file: String? = nil) async throws -> SkillDocument {
        let f = (file?.isEmpty ?? true) || file == "SKILL.md" ? nil : file
        return try await send("GET", "skills/\(name)", query: ["file": f])
    }

    /// Removes a learned skill for good: its versions and its tool server go with it.
    public func removeSkill(name: String) async throws { _ = try await send("DELETE", "skills/\(name)") as JSONValue }

    public func skillPacks() async throws -> [SkillPack] { try await send("GET", "packs") }

    /// What a GitHub repository (or one folder of it) has in it.
    public func previewSkillPack(url: String) async throws -> SkillPackPreview {
        try await send("POST", "packs/preview", json: ["url": url])
    }

    /// Installs the picked skills from a repository.
    public func installSkillPack(url: String, skills: [String]) async throws -> SkillPackInstall {
        struct Body: Encodable { var url: String; var skills: [String] }
        return try await send("POST", "packs", json: Body(url: url, skills: skills))
    }

    /// Fetches the repository again and replaces the installed copies.
    @discardableResult
    public func updateSkillPack(id: String) async throws -> SkillPack { try await send("POST", "packs/\(id)/update") }

    /// Removes a pack and its skills.
    public func removeSkillPack(id: String) async throws { _ = try await send("DELETE", "packs/\(id)") as JSONValue }

    /// Problems bots reported; `status: "open"` for the ones not dealt with.
    public func skillProblems(status: String? = "open") async throws -> [SkillProblem] {
        try await send("GET", "problems", query: ["status": status])
    }

    /// open | reviewed | dismissed ("Done" dismisses).
    public func setSkillProblem(id: String, status: String) async throws {
        _ = try await send("POST", "problems/\(id)", json: ["status": status]) as JSONValue
    }

    public func skillImprove() async throws -> SkillImproveSettings { try await send("GET", "improve") }

    /// Changes the fields set in `patch`; returns the settings as they are now.
    @discardableResult
    public func setSkillImprove(_ patch: SkillImprovePatch) async throws -> SkillImproveSettings {
        try await send("PUT", "improve", json: patch)
    }

    /// A practice session for one team now, if there is anything to learn from.
    public func startSkillPractice(chatId: String) async throws -> SkillPracticeResult {
        try await send("POST", "chats/\(chatId)/practice")
    }
}

extension KeyedDecodingContainer {
    /// A count the server may send as a number, a numeric string, or null (a SQL SUM over nothing).
    func skillCount(_ key: Key) -> Int {
        if let n: Int = soft(key) { return n }
        if let d: Double = soft(key) { return Int(d) }
        if let s: String = soft(key), let n = Int(s) { return n }
        return 0
    }
}
