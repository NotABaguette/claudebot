import SwiftUI
import ForgeCore

/// Pages the bots wrote for this chat: plans, specs, checklists, reports.
struct LibraryView: View {
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    let chatId: String

    var body: some View {
        let pages = model.pages.filter { $0.chatId == chatId }.sorted { $0.updatedAt > $1.updatedAt }
        List(pages) { p in
            NavigationLink {
                PageView(page: p)
            } label: {
                VStack(alignment: .leading, spacing: 3) {
                    Text(p.title).font(.headline)
                    HStack(spacing: 4) {
                        Text("\(model.bot(p.updatedBy)?.emoji ?? "") \(model.bot(p.updatedBy)?.name ?? "Bot")")
                        Text("·")
                        Text(p.updatedAt, style: .relative)
                    }
                    .font(.caption).foregroundStyle(.secondary)
                }
            }
        }
        .overlay {
            if pages.isEmpty {
                ContentUnavailableView("No pages yet", systemImage: "books.vertical", description: Text("Bots save plans, specs and reports here. Ask the Lead for a plan to get started."))
            }
        }
        .navigationTitle("Library")
        .toolbar { ToolbarItem(placement: .confirmationAction) { Button("Done") { dismiss() } } }
    }
}

struct PageView: View {
    let page: Page

    var body: some View {
        ScrollView {
            MarkdownText(text: page.markdown)
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding()
        }
        .navigationTitle(page.title)
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .topBarTrailing) {
                ShareLink(item: "# \(page.title)\n\n\(page.markdown)")
            }
        }
    }
}
