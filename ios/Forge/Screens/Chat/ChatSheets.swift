import SwiftUI
import QuickLook
import ForgeCore

/// "Edit your message": the replies after it are taken out and the bots answer the new version.
struct EditMessageSheet: View {
    @Environment(\.dismiss) private var dismiss
    let entry: Entry
    let after: Int
    let lane: ChatController
    @State private var text: String

    init(entry: Entry, after: Int, lane: ChatController) {
        self.entry = entry; self.after = after; self.lane = lane
        _text = State(initialValue: entry.text)
    }

    private var explanation: String {
        var s = after > 0
            ? "The \(after == 1 ? "reply" : "\(after) messages") after it will be taken out of the conversation and the bots will answer again. Changes they already made (files, memory, pages) stay."
            : "The bots will answer the new version."
        if !(entry.attachments ?? []).isEmpty { s += " Attachments are kept." }
        return s
    }

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    TextEditor(text: $text).frame(minHeight: 180)
                } footer: {
                    Text(explanation)
                }
            }
            .navigationTitle("Edit your message")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) {
                    ActButton {
                        try await lane.redo(entry.id, text: text.trimmed)
                        dismiss()
                    } label: { Text("Send").bold() }
                    .disabled(text.trimmed.isEmpty || text.trimmed == entry.text.trimmed)
                }
            }
        }
    }
}

/// "Edit to teach": rewrite a reply the way you wanted it; the Coach turns the difference into a preference.
struct TeachSheet: View {
    @Environment(AppModel.self) private var app
    @Environment(\.dismiss) private var dismiss
    let entry: Entry
    let chatId: String
    @State private var text: String

    init(entry: Entry, chatId: String) {
        self.entry = entry; self.chatId = chatId
        _text = State(initialValue: entry.text)
    }

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    TextEditor(text: $text).frame(minHeight: 260)
                } footer: {
                    Text("Rewrite the reply the way you wanted it. The Coach turns the difference into a preference this bot keeps.")
                }
            }
            .navigationTitle("Edit to teach")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) {
                    ActButton {
                        try await app.api.editFeedback(chatId: chatId, botId: entry.botId ?? "", before: entry.text, after: text)
                        app.show("Thanks. The bot will learn from this.", kind: .success)
                        dismiss()
                    } label: { Text("Teach").bold() }
                    .disabled(text.trimmed.isEmpty || text.trimmed == entry.text.trimmed)
                }
            }
        }
    }
}

/// An attachment of your message, downloaded with your token and shown with Quick Look.
struct AttachmentRef: Identifiable, Hashable {
    let entry: Entry
    let index: Int
    var id: String { "\(entry.id)#\(index)" }
}

struct AttachmentViewer: View {
    @Environment(AppModel.self) private var app
    @Environment(\.dismiss) private var dismiss
    let chatId: String
    let ref: AttachmentRef
    @State private var file: URL?
    @State private var error: String?

    var body: some View {
        NavigationStack {
            Group {
                if let file {
                    QuickLookView(url: file)
                } else if let error {
                    ContentUnavailableView("Couldn't open it", systemImage: "exclamationmark.triangle", description: Text(error))
                } else {
                    ProgressView()
                }
            }
            .navigationTitle(name)
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Done") { dismiss() } }
                if let file {
                    ToolbarItem(placement: .primaryAction) { ShareLink(item: file) }
                }
            }
        }
        .task { await load() }
    }

    private var name: String {
        let list = ref.entry.attachments ?? []
        return ref.index < list.count ? list[ref.index].name : "Attachment"
    }

    private func load() async {
        do {
            let (data, _) = try await app.api.attachment(chatId: chatId, entryId: ref.entry.id, index: ref.index)
            let dir = FileManager.default.temporaryDirectory.appendingPathComponent("attachments", isDirectory: true)
            try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
            let safe = name.replacingOccurrences(of: "/", with: "_")
            let url = dir.appendingPathComponent(safe.isEmpty ? "attachment" : safe)
            try data.write(to: url, options: .atomic)
            file = url
        } catch {
            self.error = app.message(error)
        }
    }
}

struct QuickLookView: UIViewControllerRepresentable {
    let url: URL

    func makeCoordinator() -> Coordinator { Coordinator(url: url) }

    func makeUIViewController(context: Context) -> QLPreviewController {
        let c = QLPreviewController()
        c.dataSource = context.coordinator
        return c
    }

    func updateUIViewController(_ c: QLPreviewController, context: Context) {}

    final class Coordinator: NSObject, QLPreviewControllerDataSource {
        let url: URL
        init(url: URL) { self.url = url }
        func numberOfPreviewItems(in controller: QLPreviewController) -> Int { 1 }
        func previewController(_ controller: QLPreviewController, previewItemAt index: Int) -> QLPreviewItem { url as NSURL }
    }
}
