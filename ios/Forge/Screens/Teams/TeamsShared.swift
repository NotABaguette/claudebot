import SwiftUI
import ForgeCore

// What the team editor and the bot editor share: a labelled field (the web app's Field) and "go to this screen".

/// A label, its control and an optional hint under it.
struct TeamField<Content: View>: View {
    let label: String
    var hint: String?
    @ViewBuilder var content: () -> Content

    init(_ label: String, hint: String? = nil, @ViewBuilder content: @escaping () -> Content) {
        self.label = label; self.hint = hint; self.content = content
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(label).font(.subheadline.weight(.medium))
            content()
            if let hint {
                Text(hint).font(.footnote).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            }
        }
        .padding(.vertical, 2)
    }
}

extension AppModel {
    /// Shows `route` in place of the screen on top, like the web app's nav(path): when it is the screen just below,
    /// that is simply going back.
    func teamsShow(_ route: Route) {
        func replaceTop(_ path: inout [Route]) {
            if !path.isEmpty { path.removeLast() }
            if path.last != route { path.append(route) }
        }
        switch tab {
        case .chats: replaceTop(&chatsPath)
        case .build: replaceTop(&buildPath)
        case .activity: replaceTop(&activityPath)
        case .more: replaceTop(&morePath)
        }
    }
}
