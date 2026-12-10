import Foundation
import ForgeCore

/// Where the app's saved server comes from. In Release that is only the Keychain.
///
/// In Debug builds, launch arguments can sign in and open a screen without touching the Keychain, for screenshots
/// and design passes against a demo server (server/scripts/demo-server.sh, ios/scripts/shots.sh):
///
///     -ForgeServer http://127.0.0.1:8899 -ForgeToken demo-token-0123456789abcdef -ForgeRoute chat-team
///     -ForgeTour 1      (instead of a route: walks through a few screens, for a screen recording)
///
/// Route names: login, chats, chat-team, chat-solo, team-settings, runs, run, goals, automations, memory, library,
/// library-page, machine, activity, build, more, bots, bot, learning, skills, settings. Ids are looked up in the
/// server's data after sign-in (the first team, the solo chat, the newest running run…).
@MainActor
enum DebugLaunch {
    static func savedBackend(_ app: AppModel) -> Data? {
        #if DEBUG
        let args = UserDefaults.standard
        if args.string(forKey: "ForgeRoute") == "login" { return nil }
        if let server = args.string(forKey: "ForgeServer"), let url = URL(string: server), let token = args.string(forKey: "ForgeToken") {
            let route = args.string(forKey: "ForgeRoute")
            let tour = args.bool(forKey: "ForgeTour")
            if route != nil || tour {
                Task { await open(app, route: route, tour: tour) }
            }
            return try? JSONEncoder().encode(BackendConfig(baseURL: url, token: token))
        }
        #endif
        return Keychain.load(account: "backend")
    }

    #if DEBUG
    /// Waits until the chats are in, then opens the route (or plays the tour).
    private static func open(_ app: AppModel, route: String?, tour: Bool) async {
        for _ in 0..<150 where !(app.auth == .signedIn && app.chatsLoaded && !app.chats.isEmpty) {
            try? await Task.sleep(for: .milliseconds(100))
        }
        guard app.auth == .signedIn else { return }
        if tour {
            await playTour(app)
        } else if let route {
            await go(app, route)
        }
    }

    private static func teamId(_ app: AppModel) -> String? {
        (app.chats.first { $0.isTeam && $0.leadId != nil } ?? app.chats.first { $0.isTeam } ?? app.chats.first)?.id
    }

    private static func soloId(_ app: AppModel) -> String? {
        (app.chats.first { !$0.isTeam } ?? app.chats.first)?.id
    }

    /// Opens one named screen: its tab, then the path through AppModel.
    private static func go(_ app: AppModel, _ name: String) async {
        let team = teamId(app) ?? ""
        func inTeam(_ r: Route) { app.tab = .chats; app.chatsPath = [.chat(team), r] }
        func inMore(_ path: [Route]) { app.tab = .more; app.morePath = path }
        switch name {
        case "chats": app.tab = .chats; app.chatsPath = []
        case "chat-team": app.openChat(team)
        case "chat-solo": if let solo = soloId(app) { app.openChat(solo) }
        case "team-settings": inTeam(.teamSettings(team))
        case "runs": inTeam(.chatRuns(team))
        case "goals": inTeam(.goals(team))
        case "automations": inTeam(.automations(team))
        case "memory": inTeam(.memory(team))
        case "library": inTeam(.library(team))
        case "machine": inTeam(.machine(team))
        case "library-page":
            let pages = (try? await app.api.libraryPages(chatId: team)) ?? []
            let page = pages.last ?? pages.first
            app.tab = .chats
            app.chatsPath = [.chat(team), .library(team)] + (page.map { [.libraryPage(chatId: team, title: $0.title)] } ?? [])
        case "run":
            let runs = (try? await app.api.runDetails(chatId: team)) ?? []
            if let run = runs.first(where: { $0.status == "running" && $0.kind == "run" }) ?? runs.first {
                inTeam(.run(run.id))
            }
        case "activity": app.tab = .activity; app.activityPath = []
        case "build": app.tab = .build; app.buildPath = []
        case "more": inMore([])
        case "bots": inMore([.bots])
        case "bot":
            await app.refreshBots()
            let bot = app.bots.first { $0.machine != nil && $0.machine != .off } ?? app.bots.first
            inMore([.bots, .bot(bot?.id)])
        case "learning": inMore([.learning])
        case "skills": inMore([.skills])
        case "settings": inMore([.settings])
        default: app.show("Unknown -ForgeRoute \(name)")
        }
    }

    /// A short scripted walk through the app, about 1.5 s per step, for `simctl io recordVideo`.
    private static func playTour(_ app: AppModel) async {
        func pause(_ s: Double = 1.5) async { try? await Task.sleep(for: .seconds(s)) }
        guard let team = teamId(app) else { return }
        app.tab = .chats; app.chatsPath = []
        await pause(2)
        app.chatsPath = [.chat(team)]
        await pause(3)
        app.chatsPath.append(.teamSettings(team))
        await pause()
        app.chatsPath.removeLast()
        await pause()
        app.chatsPath.append(.goals(team))
        await pause()
        app.chatsPath.append(.automations(team))
        await pause()
        app.chatsPath = [.chat(team)]
        await pause()
        app.chatsPath = []
        await pause()
        app.tab = .activity
        await pause(2)
        app.tab = .more
        await pause()
        app.morePath = [.skills]
        await pause()
        app.morePath = [.learning]
        await pause()
        app.morePath = []
        app.tab = .chats
        await pause(2)
    }
    #endif
}
