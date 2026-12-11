import SwiftUI
import ForgeCore

/// What a screen reloads on, like the web app's query keys: an event that touches a topic bumps its stamp, and a
/// screen that reads `app.stamp(.runs)` in `.task(id:)` loads again.
enum Topic: Hashable, CaseIterable {
    case bots, chats, approvals, runs, learning, todos, goals, skills, settings, memory, automations
}

enum AppTab: Hashable { case chats, build, activity, more }

/// The whole app's state: who you are signed in as, the bots and chats on the server, what waits for you, and the
/// live event stream of every chat. Everything else is loaded by the screen that shows it.
@MainActor
@Observable
final class AppModel {
    enum Auth: Equatable { case checking, signedOut, signedIn }

    var auth: Auth = .checking
    /// Why you were signed out (a token that stopped working).
    var signedOutReason: String?
    private(set) var client: BackendClient?

    var bots: [Bot] = []
    var chats: [Chat] = []
    var chatsLoaded = false
    var chatsError: String?
    /// Approvals waiting for you (the Activity badge).
    var approvals: [ApprovalRow] = []
    /// Chats with something new since you last looked (kept only while the app runs, as on the web).
    var unread: Set<String> = []
    /// The chat on screen: it isn't marked unread.
    var openChatId: String? {
        didSet { if let openChatId { unread.remove(openChatId) } }
    }
    /// One message at a time: errors stay 5 s, others 2.5 s.
    var toast: Toast?

    // Navigation: one stack per tab.
    var tab: AppTab = .chats
    var chatsPath: [Route] = []
    var buildPath: [Route] = []
    var activityPath: [Route] = []
    var morePath: [Route] = []

    /// What you typed and didn't send yet, per chat; your ratings of replies. Only on this device, as on the web,
    /// and kept across launches: iOS closes apps in the background, and a half-written message should survive that.
    /// Signing out clears both.
    var drafts: [String: String] = AppModel.stored("forge.drafts") {
        didSet { UserDefaults.standard.set(drafts, forKey: "forge.drafts") }
    }
    var ratings: [String: Int] = AppModel.stored("forge.ratings") {
        didSet { UserDefaults.standard.set(ratings, forKey: "forge.ratings") }
    }

    private static func stored<V>(_ key: String) -> [String: V] {
        UserDefaults.standard.dictionary(forKey: key) as? [String: V] ?? [:]
    }

    private var stamps: [Topic: Int] = [:]
    @ObservationIgnored private var eventsTask: Task<Void, Never>?
    @ObservationIgnored private var lastEventId: String?
    @ObservationIgnored private var toastTask: Task<Void, Never>?
    @ObservationIgnored private var deviceToken: String?

    /// The server, for screens that only show once you're signed in.
    var api: BackendClient {
        client ?? BackendClient(config: BackendConfig(baseURL: URL(string: "http://127.0.0.1")!, token: ""))
    }

    init() {
        if let data = DebugLaunch.savedBackend(self), let cfg = try? JSONDecoder().decode(BackendConfig.self, from: data) {
            client = BackendClient(config: cfg)
            Task { await self.check() }
        } else {
            auth = .signedOut
        }
    }

    // MARK: signing in

    /// Checks the saved token with the server (GET /auth/me).
    func check() async {
        guard let client else { auth = .signedOut; return }
        do {
            _ = try await client.me()
            auth = .signedIn
            start()
        } catch let e as BackendError where e.status == 401 {
            signOut(reason: "The app token was changed on the server. Sign in again.")
        } catch {
            // offline or the server is restarting: keep the saved pairing and try again when the app comes back
            auth = .signedIn
            start()
        }
    }

    /// Signs in with a server address and app token, checked before it is saved.
    func signIn(_ cfg: BackendConfig) async throws {
        let c = BackendClient(config: cfg)
        do {
            _ = try await c.me()
        } catch let e as BackendError where e.status == 401 {
            throw BackendError(status: 401, message: "That app token isn't right. It's APP_TOKEN in /etc/forge/forge.env on your server.")
        }
        Keychain.save(try JSONEncoder().encode(cfg), account: "backend")
        stop()
        client = c
        reset()
        signedOutReason = nil
        auth = .signedIn
        start()
        PushRegistration.request()
    }

    func signOut(reason: String? = nil) {
        stop()
        Keychain.delete(account: "backend")
        client = nil
        reset()
        signedOutReason = reason
        auth = .signedOut
    }

    private func reset() {
        bots = []; chats = []; chatsLoaded = false; chatsError = nil; approvals = []; unread = []
        openChatId = nil; drafts = [:]; ratings = [:]; lastEventId = nil
        chatsPath = []; buildPath = []; activityPath = []; morePath = []; tab = .chats
    }

    // MARK: push

    func registerDevice(_ token: String) {
        deviceToken = token
        guard auth == .signedIn, let client else { return }
        Task { try? await client.registerDevice(token: token) }
    }

    // MARK: what every screen shares

    private func start() {
        Task { await refreshBots() }
        Task { await refreshChats() }
        Task { await refreshApprovals() }
        if let deviceToken, let client { Task { try? await client.registerDevice(token: deviceToken) } }
        startEvents()
    }

    private func stop() {
        eventsTask?.cancel()
        eventsTask = nil
    }

    func refreshBots() async {
        guard let client else { return }
        do { bots = try await client.bots() } catch { fail(error, quiet: true) }
    }

    func refreshChats() async {
        guard let client else { return }
        do {
            chats = try await client.chats()
            chatsError = nil
        } catch {
            chatsError = message(error)
            fail(error, quiet: true)
        }
        chatsLoaded = true
    }

    func refreshApprovals() async {
        guard let client else { return }
        do { approvals = try await client.approvals(status: "pending") } catch { fail(error, quiet: true) }
    }

    func bot(_ id: String?) -> Bot? { id.flatMap { id in bots.first { $0.id == id } } }
    func bot(named name: String?) -> Bot? { name.flatMap { n in bots.first { $0.name == n } } }
    func chat(_ id: String?) -> Chat? { id.flatMap { id in chats.first { $0.id == id } } }
    func members(of chat: Chat?) -> [Bot] { (chat?.botIds ?? []).compactMap { bot($0) } }

    // MARK: reloading

    func stamp(_ topic: Topic) -> Int { stamps[topic, default: 0] }

    /// Marks topics changed: screens showing them load again (the web app's invalidateQueries).
    func touch(_ topics: Topic...) {
        for t in topics { stamps[t, default: 0] += 1 }
        if topics.contains(.bots) { Task { await refreshBots() } }
        if topics.contains(.chats) { Task { await refreshChats() } }
        if topics.contains(.approvals) { Task { await refreshApprovals() } }
    }

    /// Everything may have changed (a resync, or the app came back to the foreground).
    func touchAll() {
        for t in Topic.allCases { stamps[t, default: 0] += 1 }
        Task { await refreshBots() }
        Task { await refreshChats() }
        Task { await refreshApprovals() }
    }

    /// The app came back to the foreground: reload, and reconnect the live stream if it dropped.
    func foreground() {
        guard auth == .signedIn else { return }
        touchAll()
        if eventsTask == nil { startEvents() }
    }

    // MARK: the live stream of every chat (GET /events)

    private func startEvents() {
        guard eventsTask == nil, let client else { return }
        eventsTask = Task { [weak self] in
            while !Task.isCancelled {
                do {
                    for try await m in client.allEvents(after: self?.lastEventId) {
                        guard let self else { return }
                        if let id = m.id { self.lastEventId = id }
                        self.handle(m)
                    }
                } catch let e as BackendError where e.status == 401 {
                    self?.signOut(reason: "The app token was changed on the server. Sign in again.")
                    return
                } catch {}
                if Task.isCancelled { return }
                try? await Task.sleep(for: .seconds(5))
            }
        }
    }

    private func handle(_ m: SSEParser.Message) {
        guard let ev = m.hubEvent else { return }
        let chatId = m.chatId
        switch ev {
        case .hello: break
        case .resync: touchAll()
        case .queued, .started, .cleared, .deleted: touch(.chats)
        case .done(_, let added, _, _, let wake):
            touch(.chats)
            if let chatId, chatId != openChatId, !wake || !added.isEmpty { unread.insert(chatId) }
        case .feed(let kind, _):
            switch kind {
            case "box_approval": touch(.approvals)
            case "status", "loop": touch(.runs)
            case "learning": touch(.learning)
            case "todo": touch(.todos)
            case "goal", "notice": touch(.goals)
            case "message":
                if let chatId, chatId != openChatId { unread.insert(chatId) }
            default: break
            }
        default: break
        }
    }

    // MARK: navigation

    /// Opens a screen on top of the current tab.
    func go(_ route: Route) {
        switch tab {
        case .chats: chatsPath.append(route)
        case .build: buildPath.append(route)
        case .activity: activityPath.append(route)
        case .more: morePath.append(route)
        }
    }

    /// Goes back one screen in the current tab.
    func back() {
        switch tab {
        case .chats: if !chatsPath.isEmpty { chatsPath.removeLast() }
        case .build: if !buildPath.isEmpty { buildPath.removeLast() }
        case .activity: if !activityPath.isEmpty { activityPath.removeLast() }
        case .more: if !morePath.isEmpty { morePath.removeLast() }
        }
    }

    /// Opens a chat from anywhere (a notification, a new team): Chats tab, that chat on top.
    func openChat(_ id: String) {
        tab = .chats
        chatsPath = [.chat(id)]
    }

    // MARK: errors and toasts

    /// A toast: `.info` by default, `.success` ("Copied", "Saved") or `.error` (with its haptic).
    func show(_ text: String, kind: Toast.Kind = .info) {
        let t = Toast(text: text, kind: kind)
        toast = t
        toastTask?.cancel()
        toastTask = Task { [weak self] in
            try? await Task.sleep(for: .seconds(kind == .error ? 5 : 2.5))
            if !Task.isCancelled, self?.toast?.id == t.id { self?.toast = nil }
        }
    }

    /// What to tell you about an error.
    func message(_ error: Error) -> String {
        if let e = error as? BackendError { return e.message }
        if let e = error as? URLError {
            switch e.code {
            case .notConnectedToInternet, .networkConnectionLost: return "You're offline."
            case .cannotFindHost, .cannotConnectToHost, .timedOut: return "Can't reach your Forge server."
            default: return e.localizedDescription
            }
        }
        return error.localizedDescription
    }

    /// A failed action: a toast, or back to sign-in when the token no longer works.
    func fail(_ error: Error, quiet: Bool = false) {
        if error is CancellationError || (error as? URLError)?.code == .cancelled { return }
        if let e = error as? BackendError, e.status == 401 {
            signOut(reason: "The app token was changed on the server. Sign in again.")
            return
        }
        if !quiet { show(message(error), kind: .error) }
    }

    /// Runs an action and toasts its error. Returns whether it worked.
    @discardableResult
    func perform(_ action: () async throws -> Void) async -> Bool {
        do {
            try await action()
            return true
        } catch {
            fail(error)
            return false
        }
    }
}
