import SwiftUI
import ForgeCore

/// A chat's library (the web app's More.tsx Library): plans, notes and drafts the bots saved, newest first.
struct LibraryScreen: View {
    let chatId: String
    @Environment(AppModel.self) private var app
    @State private var pages = Remote<[LibraryPageInfo]>()

    var body: some View {
        RemoteContent(pages, placeholder: { LibraryList(chatId: chatId, pages: LibraryList.samples) }) { list in
            if list.isEmpty {
                EmptyState(icon: "books.vertical", title: "The library is empty", text: "Plans, notes and drafts the bots save for this chat show up here.")
            } else {
                LibraryList(chatId: chatId, pages: list)
            }
        }
        .navigationTitle("Library")
        .task(id: app.stamp(.memory)) { await load() }
        .refreshable { await load() }
    }

    private func load() async {
        await pages.load(app) { try await app.api.libraryPages(chatId: chatId) }
    }
}

private struct LibraryList: View {
    let chatId: String
    let pages: [LibraryPageInfo]
    @State private var query = ""

    static let samples = (1...6).map { LibraryPageInfo(title: "A page the bots saved \($0)", updatedAt: "") }

    private var shown: [LibraryPageInfo] {
        let q = query.trimmed
        return q.isEmpty ? pages : pages.filter { $0.title.localizedCaseInsensitiveContains(q) }
    }

    var body: some View {
        List(shown) { page in
            NavigationLink(value: Route.libraryPage(chatId: chatId, title: page.title)) {
                LibraryRow(page: page)
            }
        }
        .overlay {
            if !query.trimmed.isEmpty && shown.isEmpty {
                ContentUnavailableView.search(text: query)
            }
        }
        .modifier(SearchableWhen(enabled: pages.count > 10, query: $query, prompt: "Search the library"))
        .motion(Motion.smooth, value: shown.map(\.id))
    }
}

/// A page: its title, and when it changed as a subtitle (long titles wrap instead of truncating).
private struct LibraryRow: View {
    let page: LibraryPageInfo

    var body: some View {
        Label {
            VStack(alignment: .leading, spacing: Space.xxs) {
                Text(page.title)
                    .lineLimit(3)
                if let updated = Format.date(page.updatedAt) {
                    Text("Updated \(updated, format: .relative(presentation: .named))")
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                }
            }
        } icon: {
            Image(systemName: "doc.text")
                .foregroundStyle(Color.emberText)
        }
        .padding(.vertical, Space.xxs)
    }
}

/// `.searchable`, only once a list is long enough to need it.
struct SearchableWhen: ViewModifier {
    let enabled: Bool
    @Binding var query: String
    let prompt: String

    func body(content: Content) -> some View {
        if enabled {
            content.searchable(text: $query, prompt: Text(prompt))
        } else {
            content
        }
    }
}

/// One page of the library, as selectable Markdown, with Share and Copy.
struct LibraryPageScreen: View {
    let chatId: String, title: String
    @Environment(AppModel.self) private var app
    @State private var page = Remote<LibraryPage>()
    @State private var copied = false

    var body: some View {
        RemoteContent(page, placeholder: { reader(Self.sample) }) { loaded in
            reader(loaded.markdown)
        }
        .navigationTitle(title)
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            if let loaded = page.value {
                ToolbarItemGroup(placement: .primaryAction) {
                    ShareLink(item: loaded.markdown, subject: Text(title), preview: SharePreview(title)) {
                        Label("Share", systemImage: "square.and.arrow.up")
                    }
                    Button {
                        Clipboard.copy(loaded.markdown, app)
                        copied = true
                        Task {
                            try? await Task.sleep(for: .seconds(1.5))
                            copied = false
                        }
                    } label: {
                        Label(copied ? "Copied" : "Copy", systemImage: copied ? "checkmark" : "doc.on.doc")
                            .contentTransition(.symbolEffect(.replace))
                    }
                }
            }
        }
        .task(id: app.stamp(.memory)) { await load() }
        .refreshable { await load() }
    }

    private func reader(_ markdown: String) -> some View {
        ScrollView {
            MarkdownText(text: markdown)
                .textSelection(.enabled)
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(.horizontal, Space.l)
                .padding(.vertical, Space.m)
        }
    }

    private static let sample = """
        # A saved page

        The first paragraph of what the bots wrote, a few lines long so the placeholder looks like the page.

        - One point
        - Another point
        - A third point
        """

    private func load() async {
        await page.load(app) { try await app.api.libraryPage(chatId: chatId, title: title) }
    }
}
