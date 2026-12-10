import SwiftUI
import ForgeCore

/// The More tab (the web app's /more): bots, what they learned, their skills, settings, and each chat's automations.
struct MoreScreen: View {
    @Environment(AppModel.self) private var app

    var body: some View {
        List {
            Section {
                MoreLinkRow(route: .bots, icon: "person.2", title: "Bots", subtitle: "Everyone on your teams")
                MoreLinkRow(route: .learning, icon: "brain", title: "Learning", subtitle: "Memories and skills your bots picked up")
                MoreLinkRow(route: .skills, icon: "sparkles", title: "Skills", subtitle: "What your bots know how to do, and how they get better at it")
                MoreLinkRow(route: .settings, icon: "gearshape", title: "Settings", subtitle: "Model, spending limits, Telegram, sign-in")
            }
            if !app.chats.isEmpty {
                automations
            }
        }
        .navigationTitle("More")
        .refreshable { await app.refreshChats() }
    }

    private var automations: some View {
        Section {
            ForEach(app.chats) { (chat: Chat) in
                NavigationLink(value: Route.automations(chat.id)) {
                    Text(chat.title).lineLimit(1)
                }
            }
        } header: {
            Label("Automations by chat", systemImage: "timer")
        }
    }
}

/// One link of the More list: an icon, a title and what is behind it.
private struct MoreLinkRow: View {
    let route: Route
    let icon: String
    let title: String
    let subtitle: String

    var body: some View {
        NavigationLink(value: route) {
            Label {
                VStack(alignment: .leading, spacing: 2) {
                    Text(title).font(.body.weight(.medium))
                    Text(subtitle).font(.footnote).foregroundStyle(.secondary)
                }
            } icon: {
                Image(systemName: icon).foregroundStyle(Color.ember)
            }
            .padding(.vertical, 2)
        }
    }
}
