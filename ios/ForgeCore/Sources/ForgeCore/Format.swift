import Foundation

/// The small formatting rules the web app uses, so both read the same.
public enum Format {
    static let isoFrac: ISO8601DateFormatter = { let f = ISO8601DateFormatter(); f.formatOptions = [.withInternetDateTime, .withFractionalSeconds]; return f }()
    static let isoPlain: ISO8601DateFormatter = { let f = ISO8601DateFormatter(); f.formatOptions = [.withInternetDateTime]; return f }()

    /// A server time: ISO 8601, or SQLite's "YYYY-MM-DD HH:MM:SS" in UTC.
    public static func date(_ s: String?) -> Date? {
        guard let s, !s.isEmpty else { return nil }
        if let d = isoFrac.date(from: s) ?? isoPlain.date(from: s) { return d }
        let sqlite = s.replacingOccurrences(of: " ", with: "T") + (s.contains("Z") ? "" : "Z")
        return isoPlain.date(from: sqlite) ?? isoFrac.date(from: sqlite)
    }

    /// "now", "5m", "3h", "2d", "Dec 4"; "in 5m" for a time ahead.
    public static func ago(_ s: String?, now: Date = Date()) -> String {
        guard let d = date(s) else { return "" }
        let secs = now.timeIntervalSince(d)
        if secs < 0 {
            let ahead = -secs
            if ahead < 3600 { return "in \(max(1, Int(ahead / 60)))m" }
            if ahead < 86_400 { return "in \(Int(ahead / 3600))h" }
            return "in \(Int(ahead / 86_400))d"
        }
        if secs < 45 { return "now" }
        if secs < 3600 { return "\(max(1, Int(secs / 60)))m" }
        if secs < 86_400 { return "\(Int(secs / 3600))h" }
        if secs < 7 * 86_400 { return "\(Int(secs / 86_400))d" }
        let f = DateFormatter()
        f.setLocalizedDateFormatFromTemplate("MMM d")
        return f.string(from: d)
    }

    /// "$0.42", "<$0.01", "—".
    public static func usd(_ n: Double?) -> String {
        guard let n else { return "—" }
        if n > 0 && n < 0.01 { return "<$0.01" }
        return String(format: "$%.2f", n)
    }

    /// The ten bot colours, as hex, picked by the bot's id (the web app's hueOf).
    public static let hues = ["#e0592a", "#2f7d6d", "#4062c9", "#a0469e", "#c48a12", "#2c8fb3", "#c23d5c", "#5f6b3a", "#7a55d6", "#3a7f3f"]
    public static func hueIndex(_ id: String) -> Int {
        var h: UInt32 = 0
        for unit in id.utf16 { h = h &* 31 &+ UInt32(unit) }
        return Int(h % UInt32(hues.count))
    }

    /// A step's label without its leading emoji ("📄 Read a file" -> "Read a file").
    public static func stripLeadingEmoji(_ s: String) -> String {
        var rest = Substring(s)
        while let c = rest.first, c.unicodeScalars.contains(where: { ($0.properties.isEmoji && $0.value > 0x238C) || $0.properties.isEmojiPresentation || $0.value == 0xFE0F || $0.value == 0x200D }) || c == " " {
            let after = rest.dropFirst()
            if after.allSatisfy({ $0 == " " }) { break }
            rest = after
        }
        return String(rest)
    }

    public enum Tone: String, Sendable { case ok, bad, ember, warn, neutral }
    /// The colour of a status pill.
    public static func tone(_ status: String) -> Tone {
        switch status {
        case "done", "met", "applied", "allowed", "active": .ok
        case "failed", "denied", "budget", "rejected": .bad
        case "running": .ember
        case "waiting", "queued", "pending", "limit": .warn
        default: .neutral
        }
    }

    /// A new id like the web app's: `prefix_` and 16 hex characters.
    public static func newId(_ prefix: String) -> String {
        var g = SystemRandomNumberGenerator()
        return "\(prefix)_" + (0..<8).map { _ in String(format: "%02x", UInt8.random(in: 0...255, using: &g)) }.joined()
    }

    /// A message's client id (`m-<hex>`), which the server dedupes on.
    public static func clientId() -> String { newId("m").replacingOccurrences(of: "_", with: "-") }
}
