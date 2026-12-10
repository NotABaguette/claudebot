import SwiftUI
import ForgeCore

/// Every screen you can open, like the web app's paths. Push one with `NavigationLink(value:)` or `app.go(_:)`.
enum Route: Hashable {
    /// /chats/:id
    case chat(String)
    /// /chats/:id/settings
    case teamSettings(String)
    /// /new
    case newChat
    /// /chats/:id/runs
    case chatRuns(String)
    /// /chats/:id/goals
    case goals(String)
    /// /chats/:id/automations
    case automations(String)
    /// /chats/:id/memory
    case memory(String)
    /// /chats/:id/library
    case library(String)
    /// /chats/:id/library/:title
    case libraryPage(chatId: String, title: String)
    /// /chats/:id/machine
    case machine(String)
    /// /runs/:id
    case run(String)
    /// /bots
    case bots
    /// /bots/:id, or /bots/new for nil
    case bot(String?)
    /// /learning
    case learning
    /// /skills
    case skills
    /// /settings
    case settings
    /// /build, or /build?team=<chatId> to redesign a team
    case build(team: String?)
}

/// The screen for a route.
struct RouteView: View {
    let route: Route

    var body: some View {
        switch route {
        case .chat(let id): ChatScreen(chatId: id)
        case .teamSettings(let id): TeamEditorScreen(chatId: id)
        case .newChat: TeamEditorScreen(chatId: nil)
        case .chatRuns(let id): ChatRunsScreen(chatId: id)
        case .goals(let id): GoalsScreen(chatId: id)
        case .automations(let id): AutomationsScreen(chatId: id)
        case .memory(let id): MemoryScreen(chatId: id)
        case .library(let id): LibraryScreen(chatId: id)
        case .libraryPage(let id, let title): LibraryPageScreen(chatId: id, title: title)
        case .machine(let id): MachineScreen(chatId: id)
        case .run(let id): RunScreen(runId: id)
        case .bots: BotsScreen()
        case .bot(let id): BotEditorScreen(botId: id)
        case .learning: LearningScreen()
        case .skills: SkillsScreen()
        case .settings: SettingsScreen()
        case .build(let team): BuilderScreen(teamId: team)
        }
    }
}

extension View {
    /// Every stack opens routes the same way.
    func routes() -> some View {
        navigationDestination(for: Route.self) { RouteView(route: $0) }
    }
}
