import SwiftUI
import ForgeCore

/// A team's memory (the web app's Memory.tsx): what the team shares, what each bot keeps for itself, and what every
/// bot knows about you. The same files the bots read at the start of a reply and write with their memory tool.
struct MemoryScreen: View {
    let chatId: String
    @Environment(AppModel.self) private var app
    @State private var overview = Remote<MemoryOverview>()
    @State private var open: MemoryOpenFile?
    @State private var removing: MemoryOpenFile?
    @State private var query = ""

    private var fileCount: Int { overview.value?.scopes.reduce(0) { $0 + $1.files.count } ?? 0 }

    var body: some View {
        List {
            Section {
                NavigationLink(value: Route.learning) {
                    Label("Learning", systemImage: "brain")
                }
            } footer: {
                Text(lead)
            }
            scopes
        }
        .navigationTitle("Memory")
        .modifier(SearchableWhen(enabled: fileCount > 10, query: $query, prompt: "Search memory files"))
        .task(id: app.stamp(.memory)) { await load() }
        .refreshable { await load() }
        .sheet(item: $open) { file in
            MemoryFileSheet(chatId: chatId, open: file)
                .presentationDetents([.large])
                .presentationDragIndicator(.visible)
        }
        .confirmDestructive(item: $removing, title: { "Remove \(MemoryFileInfo.name($0.path ?? ""))?" },
                            actionLabel: "Remove", message: { _ in "You can bring it back from Learning." }) { file in
            remove(file)
        }
    }

    private var lead: String {
        let who = overview.value?.isTeam == false ? "this bot" : "this team"
        return "What \(who) keeps between conversations. The bots read these files at the start of every reply and write to them as they work; every change can be undone in Learning."
    }

    @ViewBuilder
    private var scopes: some View {
        if let value = overview.value {
            ForEach(value.scopes) { scope in
                MemoryScopeSection(scope: scope, query: query) { path in
                    open = MemoryOpenFile(scope: scope, path: path)
                } onRemove: { path in
                    removing = MemoryOpenFile(scope: scope, path: path)
                }
            }
        } else if let error = overview.error {
            Section {
                InlineErrorRow(message: error) { await overview.retry() }
            }
        } else {
            MemoryScopeSection(scope: MemoryScreen.sample, query: "", onOpen: { _ in }, onRemove: { _ in })
                .skeleton()
        }
    }

    private static let sample = MemoryScope(scope: "shared", title: "Shared by the team", about: "",
                                            files: [MemoryFileInfo(path: "/charter.md", bytes: 1200),
                                                    MemoryFileInfo(path: "/decisions.md", bytes: 3400),
                                                    MemoryFileInfo(path: "/plan.md", bytes: 800)])

    private func load() async {
        await overview.load(app) { try await app.api.memory(chatId: chatId) }
    }

    private func remove(_ file: MemoryOpenFile) {
        guard let path = file.path else { return }
        Task {
            let ok = await app.perform {
                try await app.api.deleteMemoryFile(chatId: chatId, scope: file.scope, path: path)
            }
            if ok { app.show("Removed", kind: .success) }
            app.touch(.memory)
        }
    }
}

/// Which file is open: a scope (and bot) and a path; no path is a new file.
private struct MemoryOpenFile: Identifiable {
    let scope: MemoryScope
    let path: String?
    var id: String { scope.id + "|" + (path ?? "") }
}

/// One scope: its files (tap to read, swipe to remove), "Add a file", and what it is in the footer.
private struct MemoryScopeSection: View {
    let scope: MemoryScope
    let query: String
    /// A file's path, or nil for a new file.
    let onOpen: (String?) -> Void
    let onRemove: (String) -> Void
    @Environment(AppModel.self) private var app

    private var files: [MemoryFileInfo] {
        let q = query.trimmed
        return q.isEmpty ? scope.files : scope.files.filter { $0.name.localizedCaseInsensitiveContains(q) }
    }

    var body: some View {
        if query.trimmed.isEmpty || !files.isEmpty {
            Section {
                if scope.files.isEmpty {
                    Text(scope.emptyText)
                        .font(.subheadline)
                        .foregroundStyle(.secondary)
                }
                ForEach(files) { file in
                    Button {
                        onOpen(file.path)
                    } label: {
                        MemoryFileRow(file: file, workingAgreement: scope.isWorkingAgreement(file))
                    }
                    .tint(.primary)
                    .swipeActions(edge: .trailing) {
                        Button(role: .destructive) { onRemove(file.path) } label: {
                            Label("Remove", systemImage: "trash")
                        }
                    }
                    .contextMenu {
                        Button { onOpen(file.path) } label: { Label("Open", systemImage: "doc.text") }
                        Button(role: .destructive) { onRemove(file.path) } label: {
                            Label("Remove", systemImage: "trash")
                        }
                    }
                }
                if query.trimmed.isEmpty {
                    Button {
                        onOpen(nil)
                    } label: {
                        Label("Add a file", systemImage: "plus")
                    }
                    .tint(Color.emberText)
                }
            } header: {
                Text(scope.title)
            } footer: {
                if !scope.about.isEmpty {
                    Text(scope.about)
                }
            }
        }
    }
}

private struct MemoryFileRow: View {
    let file: MemoryFileInfo
    let workingAgreement: Bool

    var body: some View {
        HStack(spacing: Space.m) {
            Image(systemName: file.isCharter ? "scroll" : "doc.text")
                .foregroundStyle(.secondary)
                .frame(width: 22)
                .accessibilityHidden(true)
            VStack(alignment: .leading, spacing: Space.xxs) {
                Text(file.name)
                    .font(.subheadline.monospaced())
                    .lineLimit(2)
                    .truncationMode(.middle)
                HStack(spacing: Space.s) {
                    Text(file.sizeLabel)
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                    if workingAgreement {
                        Pill("Working agreement", tone: .ember)
                    }
                }
            }
            Spacer(minLength: Space.s)
            Image(systemName: "chevron.right")
                .font(.footnote.weight(.semibold))
                .foregroundStyle(.tertiary)
                .accessibilityHidden(true)
        }
        .padding(.vertical, Space.xxs)
        .contentShape(Rectangle())
        .accessibilityElement(children: .combine)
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
    @State private var removing = false
    @State private var discarding = false
    @State private var removed = 0
    @FocusState private var focus: Field?

    private enum Field: Hashable { case name, contents }

    init(chatId: String, open: MemoryOpenFile) {
        self.chatId = chatId
        self.open = open
        _editing = State(initialValue: open.path == nil)
    }

    private var dirty: Bool { text != nil || !name.isEmpty }

    var body: some View {
        NavigationStack {
            content
                .navigationBarTitleDisplayMode(.inline)
                .toolbar { sheetToolbar }
                .motion(Motion.smooth, value: editing)
                .confirmDestructive("Discard your changes?", isPresented: $discarding, actionLabel: "Discard changes") {
                    discard()
                }
        }
        // what you typed isn't lost to a stray swipe
        .interactiveDismissDisabled(dirty)
        .sensoryFeedback(.destructive, trigger: removed)
        .task {
            guard let path = open.path else {
                focus = .name
                return
            }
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
            RemoteContent(file, placeholder: { reader("# A memory file\n\nWhat the bots keep, a few lines long.\n\n- One thing\n- Another") }) { _ in
                if editing {
                    editor.transition(.opacity)
                } else {
                    reader(file.value?.content ?? "").transition(.opacity)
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
                Button("Cancel") { if dirty { discarding = true } else { discard() } }
            } else {
                Button("Close") { dismiss() }
            }
        }
        ToolbarItem(placement: .confirmationAction) {
            if editing {
                ActButton(action: save) { Text("Save").bold() }
                    .disabled(open.path == nil ? name.trimmed.isEmpty : text == nil)
            }
        }
    }

    // MARK: reading

    private func reader(_ markdown: String) -> some View {
        ScrollView {
            MarkdownText(text: markdown)
                .textSelection(.enabled)
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(.horizontal, Space.l)
                .padding(.vertical, Space.m)
        }
        .forgeBar(.bottom) {
            HStack(spacing: Space.m) {
                Button(role: .destructive) { removing = true } label: {
                    Label("Remove", systemImage: "trash")
                }
                .buttonStyle(.forgeDestructive)
                Spacer(minLength: Space.s)
                Button {
                    editing = true
                    Task {
                        // once the editor is on screen
                        try? await Task.sleep(for: .milliseconds(350))
                        focus = .contents
                    }
                } label: {
                    Label("Edit", systemImage: "pencil")
                }
                .buttonStyle(.forgePrimary)
            }
            .barPadding()
            .disabled(file.value == nil)
        }
        .confirmDestructive("Remove \(MemoryFileInfo.name(open.path ?? ""))?", isPresented: $removing,
                            actionLabel: "Remove", message: "You can bring it back from Learning.") {
            Task { _ = await app.perform { try await remove() } }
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
                        .focused($focus, equals: .name)
                        .submitLabel(.next)
                        .onSubmit { focus = .contents }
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
                    .focused($focus, equals: .contents)
                    .frame(minHeight: 320)
            } header: {
                Text("Contents")
            } footer: {
                Text("Plain text or Markdown. The bots read this as written.")
            }
        }
        .scrollDismissesKeyboard(.interactively)
    }

    private func discard() {
        if open.path == nil {
            dismiss()
        } else {
            focus = nil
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
        removed += 1
        app.touch(.memory)
        app.show("Removed", kind: .success)
        dismiss()
    }
}
