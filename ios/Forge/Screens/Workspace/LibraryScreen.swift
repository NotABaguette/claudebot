import SwiftUI
import ForgeCore

/// A chat's library (the web app's More.tsx Library): plans, notes and drafts the bots saved, newest first.
struct LibraryScreen: View {
    let chatId: String
    @Environment(AppModel.self) private var app
    @State private var pages = Remote<[LibraryPageInfo]>()

    var body: some View {
        RemoteContent(pages) { list in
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

    var body: some View {
        List(pages) { page in
            NavigationLink(value: Route.libraryPage(chatId: chatId, title: page.title)) {
                HStack(spacing: 10) {
                    Label(page.title, systemImage: "doc.text")
                    Spacer(minLength: 8)
                    Text(Format.ago(page.updatedAt))
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                }
            }
        }
    }
}

/// One page of the library, as Markdown, with Copy.
struct LibraryPageScreen: View {
    let chatId: String, title: String
    @Environment(AppModel.self) private var app
    @State private var page = Remote<LibraryPage>()

    var body: some View {
        RemoteContent(page) { loaded in
            ScrollView {
                MarkdownText(text: loaded.markdown)
                    .padding()
            }
        }
        .navigationTitle(title)
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .primaryAction) {
                if let loaded = page.value {
                    Button {
                        Clipboard.copy(loaded.markdown, app)
                    } label: {
                        Label("Copy", systemImage: "doc.on.doc")
                    }
                }
            }
        }
        .task(id: app.stamp(.memory)) { await load() }
        .refreshable { await load() }
    }

    private func load() async {
        await page.load(app) { try await app.api.libraryPage(chatId: chatId, title: title) }
    }
}
