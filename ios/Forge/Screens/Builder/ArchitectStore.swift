import SwiftUI
import ForgeCore

/// The conversations with the team architect (the web app's architect.ts): one for a new team ("new"), one for each
/// team being redesigned (its chat id). They live outside the screen that shows them: a design can take a minute or
/// two, so the request keeps running while you look at something else, and the design is still here when you come
/// back, or after the app was closed (saved in the caches folder, without what is only true while a request runs).
@MainActor
@Observable
final class ArchitectStore {
    static let shared = ArchitectStore()

    private var sessions: [String: ArchitectSession] = [:]
    /// Sessions read back from this device and not changed since (read while a screen draws, so not observed).
    @ObservationIgnored private var restored: [String: ArchitectSession] = [:]
    @ObservationIgnored private var flights: [String: ArchitectFlight] = [:]
    /// Screens showing a session right now, so a design that lands unseen can say so.
    @ObservationIgnored private var watchers: [String: Int] = [:]
    @ObservationIgnored private var saving: [String: Task<Void, Never>] = [:]

    private init() {}

    // MARK: reading and changing a session

    /// The session for a key: in memory, saved on this device, or fresh.
    func session(_ key: String) -> ArchitectSession {
        if let s = sessions[key] { return s }
        if let s = restored[key] { return s }
        let s = ArchitectStore.read(key) ?? ArchitectSession()
        restored[key] = s
        return s
    }

    func patch(_ key: String, _ change: (inout ArchitectSession) -> Void) {
        var s = session(key)
        change(&s)
        set(key, s)
    }

    private func set(_ key: String, _ s: ArchitectSession) {
        sessions[key] = s
        restored[key] = nil
        save(key, s)
    }

    /// Stops any request and starts over, keeping what you described if asked.
    func reset(_ key: String, keepBrief: Bool = false) {
        land(key)
        let old = session(key)
        set(key, keepBrief ? ArchitectSession(need: old.need, goal: old.goal) : ArchitectSession())
    }

    /// Stops the request in flight.
    func cancel(_ key: String) {
        land(key)
        patch(key) { $0.thinking = false }
    }

    private func land(_ key: String) {
        flights[key]?.task.cancel()
        flights[key] = nil
    }

    func watch(_ key: String) { watchers[key, default: 0] += 1 }
    func unwatch(_ key: String) { watchers[key] = max(0, watchers[key, default: 1] - 1) }

    // MARK: talking to the architect

    /// One step of the conversation. `said` is what you answered to the architect's last step (answers to its
    /// questions, or a change you want to the design); with nothing said it is the opening brief.
    func ask(_ key: String, app: AppModel, chatId: String?, said: ArchitectSaid? = nil, designNow: Bool = false) {
        var s = session(key)
        guard !s.thinking else { return }
        let turns = s.turns(after: said)
        let need = s.need.trimmed
        let goal = s.goal.trimmed
        s.begin()
        set(key, s)
        let api = app.api
        let id = UUID()
        let task = Task { [weak self] in
            do {
                let step = try await api.architect(need: need, goal: goal.isEmpty ? nil : goal, chatId: chatId, turns: turns, designNow: designNow ? true : nil)
                guard let self, self.flights[key]?.id == id else { return }
                self.flights[key] = nil
                self.patch(key) { session in session.receive(step, turns: turns, redesign: chatId != nil) }
                if self.watchers[key, default: 0] == 0 {
                    app.show(step.isDesign ? "Your team design is ready" : "The architect has a question for you")
                }
            } catch {
                // a request that was cancelled or replaced says nothing
                guard let self, self.flights[key]?.id == id else { return }
                self.flights[key] = nil
                let message = app.message(error)
                self.patch(key) { session in session.failed(message) }
                app.fail(error, quiet: true)
            }
        }
        flights[key] = ArchitectFlight(id: id, task: task)
    }

    // MARK: bindings for the screen

    /// A field of the session.
    func binding<T>(_ key: String, _ path: WritableKeyPath<ArchitectSession, T>) -> Binding<T> {
        Binding(get: { self.session(key)[keyPath: path] },
                set: { value in self.patch(key) { session in session[keyPath: path] = value } })
    }

    /// A field of the design you're editing.
    func design<T>(_ key: String, _ path: WritableKeyPath<ArchitectDesign, T>, _ fallback: T) -> Binding<T> {
        Binding(get: { self.session(key).design?[keyPath: path] ?? fallback },
                set: { value in
                    self.patch(key) { session in
                        if session.design != nil { session.design![keyPath: path] = value }
                    }
                })
    }

    /// A field of one member of the design.
    func member<T>(_ key: String, _ memberKey: String, _ path: WritableKeyPath<ArchitectMember, T>, _ fallback: T) -> Binding<T> {
        Binding(get: { self.session(key).design?.members.first(where: { $0.key == memberKey })?[keyPath: path] ?? fallback },
                set: { value in
                    self.patch(key) { session in
                        session.design?.updateMember(memberKey) { member in member[keyPath: path] = value }
                    }
                })
    }

    // MARK: kept on this device

    private func save(_ key: String, _ s: ArchitectSession) {
        saving[key]?.cancel()
        saving[key] = Task { [weak self] in
            try? await Task.sleep(for: .milliseconds(400))
            if Task.isCancelled { return }
            ArchitectStore.write(key, s)
            self?.saving[key] = nil
        }
    }

    private static func file(_ key: String) -> URL? {
        let safe = String(key.map { c -> Character in c.isLetter || c.isNumber || c == "-" || c == "_" ? c : "_" })
        return FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask).first?.appendingPathComponent("architect-\(safe).json")
    }

    private static func read(_ key: String) -> ArchitectSession? {
        guard let url = file(key), let data = try? Data(contentsOf: url) else { return nil }
        return try? JSONDecoder().decode(ArchitectSession.self, from: data)
    }

    private static func write(_ key: String, _ s: ArchitectSession) {
        guard let url = file(key), let data = try? JSONEncoder().encode(s) else { return }
        try? data.write(to: url, options: .atomic)
    }
}

/// A request to the architect that is out.
private struct ArchitectFlight {
    let id: UUID
    let task: Task<Void, Never>
}

extension Binding where Value == String {
    /// At most `n` characters (the web app's maxLength).
    func architectMax(_ n: Int) -> Binding<String> {
        Binding(get: { self.wrappedValue }, set: { self.wrappedValue = String($0.prefix(n)) })
    }
}

/// The Builder's fixed wording.
enum BuilderCopy {
    struct Example {
        let label: String
        let need: String
        let goal: String
    }

    static let examples: [Example] = [
        Example(label: "Launch a newsletter",
                need: "I want to start a weekly newsletter about indie game development: find stories, write the issues, and keep a consistent voice.",
                goal: "First three issues drafted and a list of 30 sources"),
        Example(label: "Fix my web app's bugs",
                need: "My Next.js app has a backlog of bugs on GitHub. I need someone to reproduce them, fix them with tests, and review each other's changes.",
                goal: "Close the 10 oldest issues with tested pull requests"),
        Example(label: "Research a market",
                need: "I'm thinking of opening a specialty coffee shop. Research the market in my city, competitors, costs and pricing, and challenge my assumptions.",
                goal: "A go / no-go memo with numbers and sources"),
        Example(label: "Watch prices every week",
                need: "Track the prices of the ten products I sell against three competitors every week, check the numbers, and tell me where I should change my price.",
                goal: "A checked weekly price sheet with what to change"),
    ]

    static let redesignDefault = "Look at how this team has actually been working and redesign it so it works better."

    /// Things people most often want changed, one tap each.
    static let nudges = ["Fewer bots", "Add someone who checks the work", "Make it cheaper to run", "Let it run without me on a schedule"]
}
