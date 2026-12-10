import Foundation
@testable import ForgeCore

extension BackendClient {
    /// Puts a bot and a chat on the server, as the app's editors do.
    func putBot(_ bot: Bot) async throws { try await call("PUT", "bots/\(bot.id)", json: bot) }
    func putChat(_ chat: ChatInfo) async throws { try await call("PUT", "chats/\(chat.id)", json: chat) }
}
