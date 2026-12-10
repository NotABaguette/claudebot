import SwiftUI
import UIKit
import ForgeCore

/// Background work, newest first, at most 50 (the web app's RunRows): every chat's in Activity, one chat's on its
/// runs screen. Reloaded every 10 seconds and whenever runs change. Only a change in which runs are listed
/// animates; a status that changes cross-fades in its pill.
struct RunList: View {
    @Environment(AppModel.self) private var app
    /// nil: every chat's runs, each row naming its chat.
    let chatId: String?
    @State private var runs = Remote<[RunDetail]>()
    @State private var stopping: RunDetail?
    @State private var stopped = 0

    var body: some View {
        RemoteContent(runs, placeholder: { placeholder }) { list in
            if list.isEmpty {
                EmptyState(icon: "cloud", title: "No background work yet",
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
        .confirmDestructive(item: $stopping, title: { "Stop \"\($0.name)\"?" }, actionLabel: "Stop",
                            message: { _ in "The team stops where it is. What it did so far stays." }) { run in
            stop(run)
        }
        .sensoryFeedback(.destructive, trigger: stopped)
    }

    private func rows(_ list: [RunDetail]) -> some View {
        List(list) { run in
            NavigationLink(value: Route.run(run.id)) {
                RunRowView(run: run, chatTitle: chatTitle(run))
            }
            .swipeActions(edge: .trailing) {
                if run.isActive {
                    Button { stopping = run } label: { Label("Stop", systemImage: "stop.fill") }
                        .tint(.red)
                }
            }
            .contextMenu {
                if chatId == nil {
                    Button { app.openChat(run.chatId) } label: {
                        Label("Open chat", systemImage: "bubble.left.and.bubble.right")
                    }
                }
                if run.isActive {
                    Button(role: .destructive) { stopping = run } label: {
                        Label("Stop", systemImage: "stop.circle")
                    }
                }
            }
        }
        .listStyle(.plain)
        .refreshable { await load() }
    }

    /// The first load: six rows, redacted.
    private var placeholder: some View {
        List(0..<6, id: \.self) { i in
            RunRowView(run: RunDetail(id: "p\(i)", chatId: "", kind: i == 1 ? "loop" : "run", status: "done",
                                      title: "Background work title", createdAt: ""),
                       chatTitle: chatId == nil ? "A chat" : nil)
        }
        .listStyle(.plain)
        .scrollDisabled(true)
    }

    /// Only across chats: the run's chat.
    private func chatTitle(_ run: RunDetail) -> String? {
        guard chatId == nil else { return nil }
        return app.chat(run.chatId)?.title ?? ""
    }

    /// The first load through `Remote`; polls replace the list without animation unless the runs listed changed.
    private func load() async {
        guard let shown = runs.value else {
            await runs.load(app) { try await app.api.runDetails(chatId: chatId) }
            return
        }
        do {
            let new = try await app.api.runDetails(chatId: chatId)
            if new.map(\.id) == shown.map(\.id) {
                var t = Transaction()
                t.disablesAnimations = true
                withTransaction(t) { runs.value = new }
            } else {
                withMotion(Motion.smooth) { runs.value = new }
            }
            runs.error = nil
        } catch {
            app.fail(error, quiet: true)
        }
    }

    private func stop(_ run: RunDetail) {
        Task {
            let ok = await app.perform { try await app.api.stop(runId: run.id) }
            if ok { stopped += 1 }
            app.touch(.runs)
        }
    }
}

/// One run: a loop or cloud glyph, its title, (its chat,) when and what it cost, and its status. At accessibility
/// sizes the status goes under the title.
struct RunRowView: View {
    let run: RunDetail
    let chatTitle: String?
    @Environment(\.dynamicTypeSize) private var typeSize
    @ScaledMetric(relativeTo: .body) private var tile: CGFloat = 32

    var body: some View {
        let ax = typeSize.isAccessibilitySize
        HStack(spacing: Space.m) {
            Image(systemName: run.kind == "loop" ? "repeat" : "cloud.fill")
                .symbolRenderingMode(.hierarchical)
                .font(.body.weight(.medium))
                .foregroundStyle(.secondary)
                .frame(width: min(tile, 48), height: min(tile, 48))
                .background(Color(.tertiarySystemFill), in: .forge(9))
                .accessibilityHidden(true)
            let layout = ax ? AnyLayout(VStackLayout(alignment: .leading, spacing: Space.xs))
                            : AnyLayout(HStackLayout(spacing: Space.s))
            layout {
                VStack(alignment: .leading, spacing: Space.xxs) {
                    Text(run.name)
                        .lineLimit(ax ? 3 : 1)
                    Text(RunFormat.rowSubline(run, chatTitle: chatTitle))
                        .font(.footnote)
                        .monospacedDigit()
                        .foregroundStyle(.secondary)
                        .lineLimit(ax ? 3 : 1)
                }
                if !ax { Spacer(minLength: Space.s) }
                StatusPill(status: run.status)
            }
        }
        .padding(.vertical, Space.xxs)
        .accessibilityElement(children: .combine)
    }
}
