import SwiftUI
import ForgeCore

/// A team's memory (the web app's Memory.tsx): what the team shares, what each bot keeps for itself, and what every
/// bot knows about you. The same files the bots read at the start of a reply and write with their memory tool.
struct MemoryScreen: View {
    let chatId: String
    @Environment(AppModel.self) private var app
    @State private var overview = Remote<MemoryOverview>()
    @State private var open: MemoryOpenFile?

    var body: some View {
        List {
            Section {
                Text(lead)
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
                NavigationLink(value: Route.learning) {
                    Label("Learning", systemImage: "brain")
                }
            }
            scopes
        }
        .navigationTitle("Memory")
        .task(id: app.stamp(.memory)) { await load() }
        .refreshable { await load() }
        .sheet(item: $open) { file in
            MemoryFileSheet(chatId: chatId, open: file)
        }
    }

    private var lead: String {
        let who = overview.value?.isTeam == true ? "this team" : "this bot"
        return "What \(who) keeps between conversations. The bots read these files at the start of every reply and write to them as they work. You can read, correct or remove any of them; every change can be undone in Learning."
    }

    @ViewBuilder
    private var scopes: some View {
        if let value = overview.value {
            ForEach(value.scopes) { scope in
                MemoryScopeSection(scope: scope) { path in
                    open = MemoryOpenFile(scope: scope, path: path)
                }
            }
        } else if let error = overview.error {
            Section {
                Label(error, systemImage: "exclamationmark.triangle").foregroundStyle(Color.bad)
            }
        } else {
            Section {
                ProgressView().frame(maxWidth: .infinity)
            }
        }
    }

    private func load() async {
        await overview.load(app) { try await app.api.memory(chatId: chatId) }
    }
}

/// Which file is open: a scope (and bot) and a path; no path is a new file.
private struct MemoryOpenFile: Identifiable {
    let scope: MemoryScope
    let path: String?
    var id: String { scope.id + "|" + (path ?? "") }
}

/// One scope: its title, what it is, its files and "Add a file".
private struct MemoryScopeSection: View {
    let scope: MemoryScope
    /// A file's path, or nil for a new file.
    let onOpen: (String?) -> Void
    @Environment(AppModel.self) private var app

    var body: some View {
        Section {
            Text(scope.about)
                .font(.footnote)
                .foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)
            if scope.files.isEmpty {
                Text(scope.emptyText)
                    .font(.footnote)
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            } else {
                ForEach(scope.files) { file in
                    Button {
                        onOpen(file.path)
                    } label: {
                        MemoryFileRow(file: file, workingAgreement: scope.isWorkingAgreement(file))
                    }
                    .buttonStyle(.plain)
                }
            }
            Button {
                onOpen(nil)
            } label: {
                Label("Add a file", systemImage: "plus")
            }
        } header: {
            HStack(spacing: 6) {
                icon
                Text(scope.title)
            }
            .textCase(nil)
        }
    }

    @ViewBuilder
    private var icon: some View {
        if scope.isShared {
            Image(systemName: "person.3")
        } else if scope.isUser {
            Image(systemName: "person")
        } else if let bot = app.bot(scope.botId) {
            Avatar(bot: bot, size: .xs)
        } else {
            Image(systemName: "person.crop.square")
        }
    }
}

private struct MemoryFileRow: View {
    let file: MemoryFileInfo
    let workingAgreement: Bool

    var body: some View {
        HStack(spacing: 10) {
            Image(systemName: file.isCharter ? "scroll" : "doc.text")
                .foregroundStyle(.secondary)
                .frame(width: 22)
            Text(file.name)
                .font(.subheadline.monospaced())
                .lineLimit(1)
                .truncationMode(.middle)
            if workingAgreement {
                Pill("Working agreement", tone: .ember)
            }
            Spacer(minLength: 8)
            Text(file.sizeLabel)
                .font(.footnote)
                .foregroundStyle(.secondary)
        }
        .contentShape(Rectangle())
    }
}

/// A memory file: read it, remove it, or edit it; a new file starts in editing.
private struct MemoryFileSheet: View {
    let chatId: String
    let open: MemoryOpenFile
    @Environment(AppModel.self) private var app
    @Environment(\.dismiss) private var dismiss
    @State private var file = Remote<MemoryFileContent>()
    @State private var editing: Bool
    @State private var name = ""
    /// What you typed; nil until you change the contents.
    @State private var text: String?

    init(chatId: String, open: MemoryOpenFile) {
        self.chatId = chatId
        self.open = open
        _editing = State(initialValue: open.path == nil)
    }

    var body: some View {
        NavigationStack {
            content
                .navigationBarTitleDisplayMode(.inline)
                .toolbar { sheetToolbar }
        }
        // what you typed isn't lost to a stray swipe
        .interactiveDismissDisabled(text != nil || !name.isEmpty)
        .task {
            guard let path = open.path else { return }
            await file.load(app) { try await app.api.memoryFile(chatId: chatId, scope: open.scope, path: path) }
        }
    }

    private var title: String {
        if let path = open.path { return open.scope.folder + MemoryFileInfo.name(path) }
        return "New file in “\(open.scope.title)”"
    }

    @ViewBuilder
    private var content: some View {
        if open.path == nil {
            editor
        } else {
            RemoteContent(file) { loaded in
                if editing {
                    editor
                } else {
                    reader(loaded.content)
                }
            }
        }
    }

    @ToolbarContentBuilder
    private var sheetToolbar: some ToolbarContent {
        ToolbarItem(placement: .principal) {
            Text(title)
                .font(open.path == nil ? Font.headline : Font.headline.monospaced())
                .lineLimit(1)
                .truncationMode(.middle)
        }
        ToolbarItem(placement: .cancellationAction) {
            if editing {
                Button("Cancel") { cancel() }
            } else {
                Button("Close") { dismiss() }
            }
        }
        ToolbarItem(placement: .confirmationAction) {
            if editing {
                ActButton(action: save) { Text("Save").bold() }
            }
        }
    }

    // MARK: reading

    private func reader(_ markdown: String) -> some View {
        ScrollView {
            MarkdownText(text: markdown)
                .padding()
        }
        .safeAreaInset(edge: .bottom) {
            HStack {
                ActButton(role: .destructive, confirm: "Remove \(MemoryFileInfo.name(open.path ?? ""))?\n\nYou can bring it back from Learning.", confirmLabel: "Remove", action: remove) {
                    Label("Remove", systemImage: "trash")
                }
                Spacer()
                Button {
                    editing = true
                } label: {
                    Label("Edit", systemImage: "pencil")
                }
                .emberProminent()
            }
            .buttonStyle(.bordered)
            .padding(.horizontal)
            .padding(.vertical, 10)
            .background(.bar)
        }
    }

    // MARK: editing

    private var contents: Binding<String> {
        Binding(
            get: { text ?? file.value?.content ?? "" },
            set: { text = $0 }
        )
    }

    private var editor: some View {
        Form {
            if open.path == nil {
                Section {
                    TextField("plan.md", text: $name)
                        .font(.body.monospaced())
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .onChange(of: name) { _, value in
                            if value.count > 80 { name = String(value.prefix(80)) }
                        }
                } header: {
                    Text("File name")
                } footer: {
                    Text("A short name ending in .md, like plan.md or decisions.md.")
                }
            }
            Section {
                TextEditor(text: contents)
                    .font(.callout.monospaced())
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                    .frame(minHeight: 320)
            } header: {
                Text("Contents")
            } footer: {
                Text("Plain text or Markdown. The bots read this as written.")
            }
        }
    }

    private func cancel() {
        if open.path == nil {
            dismiss()
        } else {
            editing = false
            text = nil
        }
    }

    private func save() async throws {
        let path = open.path ?? MemoryEdit.newPath(name)
        let body = contents.wrappedValue
        try MemoryEdit.check(path: path, content: body)
        try await app.api.saveMemoryFile(chatId: chatId, scope: open.scope, path: path, content: body)
        app.touch(.memory)
        app.show("Saved", kind: .success)
        dismiss()
    }

    private func remove() async throws {
        guard let path = open.path else { return }
        try await app.api.deleteMemoryFile(chatId: chatId, scope: open.scope, path: path)
        app.touch(.memory)
        dismiss()
    }
}
