import SwiftUI
import ForgeCore

/// The team machine (the web app's More.tsx Machine): a terminal, its files, a preview of a dev server, and Restart.
struct MachineScreen: View {
    let chatId: String
    @Environment(AppModel.self) private var app
    @Environment(\.openURL) private var openURL
    @State private var pane: MachinePane = .terminal
    @State private var port = "3000"
    @State private var preview: PreviewLink?
    @FocusState private var portFocused: Bool

    var body: some View {
        VStack(spacing: 0) {
            controls
                .padding(.horizontal)
                .padding(.vertical, 10)
            Divider()
            switch pane {
            case .terminal: MachineTerminalPane(chatId: chatId)
            case .files: MachineFilesPane(chatId: chatId)
            }
        }
        .navigationTitle("Team machine")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItemGroup(placement: .keyboard) {
                if portFocused {
                    Spacer()
                    Button("Done") { portFocused = false }
                }
            }
        }
        .sheet(item: $preview) { link in
            SafariView(url: link.url).ignoresSafeArea()
        }
    }

    private var controls: some View {
        VStack(alignment: .leading, spacing: 10) {
            Picker("View", selection: $pane) {
                Text("Terminal").tag(MachinePane.terminal)
                Text("Files").tag(MachinePane.files)
            }
            .pickerStyle(.segmented)
            HStack(spacing: 8) {
                Text("Preview a dev server on port")
                    .font(.footnote)
                    .foregroundStyle(.secondary)
                TextField("Port", text: $port)
                    .keyboardType(.numberPad)
                    .textFieldStyle(.roundedBorder)
                    .font(.footnote.monospacedDigit())
                    .frame(width: 72)
                    .focused($portFocused)
                    .accessibilityLabel("Port")
                Spacer(minLength: 0)
            }
            HStack {
                ActButton(action: openPreview) {
                    Label("Open preview", systemImage: "arrow.up.right.square")
                }
                Spacer()
                ActButton(role: .destructive, confirm: "Restart the machine?\n\nRunning programs stop; files in /workspace stay.", confirmLabel: "Restart", action: restart) {
                    Label("Restart", systemImage: "arrow.clockwise")
                }
            }
            .buttonStyle(.bordered)
            .controlSize(.small)
        }
    }

    private func openPreview() async throws {
        portFocused = false
        // as the web app sends Number(port): anything but a whole number is refused by the server ("port must be 1-65535")
        let url = try await app.api.preview(chatId: chatId, port: Int(port.trimmed) ?? 0)
        if url.scheme == "https" || url.scheme == "http" {
            preview = PreviewLink(url: url)
        } else {
            openURL(url)
        }
    }

    private func restart() async throws {
        try await app.api.resetMachine(chatId: chatId)
        app.show("Restarted", kind: .success)
    }
}

private enum MachinePane: Hashable {
    case terminal, files
}

// MARK: - Terminal

/// A shell on the team machine; it connects while it's on screen (tmux keeps what runs when it disconnects).
private struct MachineTerminalPane: View {
    let chatId: String
    @Environment(AppModel.self) private var app
    @State private var connection = TerminalConnection()

    var body: some View {
        VStack(spacing: 0) {
            if !connection.status.isEmpty {
                statusLine
            }
            TerminalHost(connection: connection)
                .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
        .background(Color(rgb: 0x0E0D0C))
        .onAppear { connection.start(client: app.api, chatId: chatId) }
        .onDisappear { connection.stop() }
    }

    private var statusLine: some View {
        HStack(spacing: 8) {
            Text(connection.status)
                .font(.footnote)
                .foregroundStyle(.secondary)
                .lineLimit(2)
            Spacer(minLength: 8)
            if connection.closed {
                Button("Reconnect") { connection.reconnect() }
                    .font(.footnote)
                    .buttonStyle(.bordered)
                    .controlSize(.small)
            }
        }
        .padding(.horizontal)
        .padding(.vertical, 6)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color(.systemBackground))
    }
}

// MARK: - Files

/// The machine's folders, from /workspace: folders open in place, files in a sheet.
private struct MachineFilesPane: View {
    let chatId: String
    @Environment(AppModel.self) private var app
    @State private var path = MachinePath.workspace
    @State private var entries = Remote<[MachineEntry]>()
    @State private var file: MachineOpenFile?

    var body: some View {
        List {
            Section {
                folderBar
                listing
            }
        }
        .listStyle(.plain)
        .task(id: path) {
            entries = Remote<[MachineEntry]>()
            await load()
        }
        .refreshable { await load() }
        .sheet(item: $file) { f in
            MachineFileSheet(file: f)
        }
    }

    private var folderBar: some View {
        HStack(spacing: 10) {
            if path != MachinePath.workspace {
                Button {
                    path = MachinePath.up(path)
                } label: {
                    Label("Up", systemImage: "chevron.left")
                }
                .buttonStyle(.bordered)
                .controlSize(.small)
            }
            Text(path)
                .font(.footnote.monospaced())
                .lineLimit(1)
                .truncationMode(.head)
        }
    }

    @ViewBuilder
    private var listing: some View {
        if let list = entries.value {
            if list.isEmpty {
                Text("This folder is empty.")
                    .font(.footnote)
                    .foregroundStyle(.secondary)
            } else {
                ForEach(list) { entry in
                    Button {
                        tap(entry)
                    } label: {
                        MachineEntryRow(entry: entry)
                    }
                    .buttonStyle(.plain)
                }
            }
        } else if let error = entries.error {
            Label(error, systemImage: "exclamationmark.triangle")
                .font(.footnote)
                .foregroundStyle(Color.bad)
        } else {
            ProgressView().frame(maxWidth: .infinity)
        }
    }

    private func load() async {
        let folder = path
        await entries.load(app) { try await app.api.machineList(chatId: chatId, path: folder) }
    }

    private func tap(_ entry: MachineEntry) {
        let target = MachinePath.child(path, entry.name)
        if entry.isDir {
            path = target
            return
        }
        Task {
            await app.perform {
                let r = try await app.api.machineRead(chatId: chatId, path: target, limit: 2000)
                file = MachineOpenFile(path: target, content: r.display)
            }
        }
    }
}

private struct MachineEntryRow: View {
    let entry: MachineEntry

    var body: some View {
        HStack(spacing: 10) {
            Image(systemName: entry.isDir ? "folder" : "doc")
                .foregroundStyle(entry.isDir ? Color.ember : Color.secondary)
                .frame(width: 22)
            Text(entry.name)
                .font(.subheadline.monospaced())
                .lineLimit(1)
                .truncationMode(.middle)
            Spacer(minLength: 8)
            if let size = entry.sizeLabel {
                Text(size)
                    .font(.footnote)
                    .foregroundStyle(.secondary)
            }
        }
        .contentShape(Rectangle())
    }
}

private struct MachineOpenFile: Identifiable {
    let path: String
    let content: String
    var id: String { path }
}

/// A file's first 2000 lines, monospaced.
private struct MachineFileSheet: View {
    let file: MachineOpenFile
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationStack {
            ScrollView([.vertical, .horizontal]) {
                Text(file.content)
                    .font(.footnote.monospaced())
                    .textSelection(.enabled)
                    .fixedSize(horizontal: true, vertical: false)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding()
            }
            .navigationTitle(MachinePath.fileName(file.path))
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("Done") { dismiss() }
                }
            }
        }
    }
}
