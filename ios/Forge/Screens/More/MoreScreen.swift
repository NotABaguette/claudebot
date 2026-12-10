import SwiftUI
import ForgeCore

/// The More tab (the web app's /more): bots, what they learned, their skills, settings, and each chat's automations.
struct MoreScreen: View {
    @Environment(AppModel.self) private var app
    /// Each chat's active schedules, once read.
    @State private var active: [String: Int] = [:]

    var body: some View {
        List {
            Section {
                MoreLinkRow(route: .bots, icon: "person.2.fill", tile: .ember, title: "Bots", subtitle: "Everyone on your teams")
                MoreLinkRow(route: .learning, icon: "brain", tile: Color(rgb: 0x7A55D6), title: "Learning", subtitle: "What they picked up")
                MoreLinkRow(route: .skills, icon: "sparkles", tile: Color(rgb: 0x2C8FB3), title: "Skills", subtitle: "What they can do")
                MoreLinkRow(route: .settings, icon: "gearshape.fill", tile: Color(.systemGray), title: "Settings", subtitle: "Model, limits, sign-in")
            }
            if !app.chats.isEmpty {
                automations
            }
        }
        .navigationTitle("More")
        .refreshable {
            await app.refreshChats()
            await loadCounts()
        }
        .task(id: CountsKey(chats: app.chats.map(\.id), stamp: app.stamp(.automations))) { await loadCounts() }
    }

    private var automations: some View {
        Section {
            ForEach(app.chats) { (chat: Chat) in
                NavigationLink(value: Route.automations(chat.id)) {
                    LabeledContent {
                        if let n = active[chat.id] {
                            Text(n == 0 ? "None" : "\(n)")
                                .monospacedDigit()
                                .contentTransition(.numericText(value: Double(n)))
                        }
                    } label: {
                        Text(chat.title).lineLimit(1)
                    }
                    .accessibilityElement(children: .combine)
                    .accessibilityValue(active[chat.id].map { $0 == 1 ? "1 active schedule" : "\($0) active schedules" } ?? "")
                }
            }
        } header: {
            Text("Automations")
        } footer: {
            Text("Each chat's active schedules.")
        }
        .motion(Motion.snappy, value: active)
    }

    /// Reads every chat's schedules at once and counts the ones not paused. A chat that fails to load shows no count.
    private func loadCounts() async {
        let api = app.api
        let ids = app.chats.map(\.id)
        let counts = await withTaskGroup(of: (String, Int?).self) { group in
            for id in ids {
                group.addTask {
                    let rows = try? await api.schedules(chatId: id)
                    return (id, rows.map { $0.filter { !$0.isPaused }.count })
                }
            }
            var out: [String: Int] = [:]
            for await (id, n) in group { if let n { out[id] = n } }
            return out
        }
        if !Task.isCancelled { active = counts }
    }
}

private struct CountsKey: Equatable {
    let chats: [String]
    let stamp: Int
}

/// One link of the More list: a white glyph on a coloured 29 pt tile (the Settings app's look), a title and a short
/// line about what is behind it.
private struct MoreLinkRow: View {
    let route: Route
    let icon: String
    let tile: Color
    let title: String
    let subtitle: String
    @ScaledMetric(relativeTo: .body) private var side: CGFloat = 29

    var body: some View {
        NavigationLink(value: route) {
            Label {
                VStack(alignment: .leading, spacing: Space.xxs) {
                    Text(title)
                    Text(subtitle).font(.footnote).foregroundStyle(.secondary)
                }
            } icon: {
                Image(systemName: icon)
                    .font(.subheadline.weight(.semibold))
                    .foregroundStyle(.white)
                    .frame(width: min(side, 44), height: min(side, 44))
                    .background(tile, in: .forge(7))
                    .accessibilityHidden(true)
            }
            .padding(.vertical, Space.xxs)
        }
    }
}
