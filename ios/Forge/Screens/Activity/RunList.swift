import SwiftUI
import UIKit
import ForgeCore

/// Background runs, newest first, at most 50 (the web app's RunRows): every chat's in Activity, one chat's on its
/// runs screen. Reloaded every 10 seconds and whenever runs change.
struct RunList: View {
    @Environment(AppModel.self) private var app
    /// nil: every chat's runs, each row naming its chat.
    let chatId: String?
    @State private var runs = Remote<[RunDetail]>()

    var body: some View {
        RemoteContent(runs) { list in
            if list.isEmpty {
                EmptyState(icon: "cloud", title: "No background runs yet",
                           text: "Ask a bot to work on something in the background, or start a run from a chat.")
            } else {
                rows(list)
            }
        }
        .task(id: app.stamp(.runs)) {
            while !Task.isCancelled {
                await load()
                try? await Task.sleep(for: .seconds(10))
            }
        }
    }

    private func rows(_ list: [RunDetail]) -> some View {
        List(list) { run in
            NavigationLink(value: Route.run(run.id)) {
                RunRowView(run: run, chatTitle: chatTitle(run))
            }
        }
        .listStyle(.plain)
        .refreshable { await load() }
    }

    /// Only across chats: the run's chat.
    private func chatTitle(_ run: RunDetail) -> String? {
        guard chatId == nil else { return nil }
        return app.chat(run.chatId)?.title ?? ""
    }

    private func load() async {
        await runs.load(app) { try await app.api.runDetails(chatId: chatId) }
    }
}

/// One run: a loop or cloud glyph, its title, (its chat,) when and what it cost, and its status.
struct RunRowView: View {
    let run: RunDetail
    let chatTitle: String?

    var body: some View {
        HStack(spacing: 12) {
            Image(systemName: run.kind == "loop" ? "repeat" : "cloud")
                .font(.system(size: 15, weight: .medium))
                .foregroundStyle(.secondary)
                .frame(width: 32, height: 32)
                .background(Color(.tertiarySystemFill), in: RoundedRectangle(cornerRadius: 9, style: .continuous))
            VStack(alignment: .leading, spacing: 2) {
                Text(run.name)
                    .lineLimit(1)
                Text(RunFormat.rowSubline(run, chatTitle: chatTitle))
                    .font(.footnote)
                    .foregroundStyle(.secondary)
                    .lineLimit(1)
            }
            Spacer(minLength: 8)
            StatusPill(status: run.status)
        }
        .padding(.vertical, 2)
    }
}
