import SwiftUI
import ForgeCore

/// The team machine (the web app's More.tsx Machine): a terminal, its files, a preview of a dev server, and Restart.
/// Terminal / Files is a segmented control in the navigation bar; preview and restart are in its ⋯ menu, so the
/// terminal gets the whole screen.
struct MachineScreen: View {
    let chatId: String
    @Environment(AppModel.self) private var app
    @Environment(\.openURL) private var openURL
    @State private var pane: MachinePane = .terminal
    @State private var port = "3000"
    @State private var preview: PreviewLink?
    @State private var askingPort = false
    @State private var askingRestart = false
    /// Bumped after a restart, so the terminal connects again.
    @State private var restarts = 0

    var body: some View {
        Group {
            switch pane {
            case .terminal: MachineTerminalPane(chatId: chatId, restarts: restarts)
            case .files: MachineFilesPane(chatId: chatId)
            }
        }
        .navigationTitle("Team machine")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .principal) {
                Picker("View", selection: $pane) {
                    Text("Terminal").tag(MachinePane.terminal)
                    Text("Files").tag(MachinePane.files)
                }
                .pickerStyle(.segmented)
                .fixedSize()
            }
            ToolbarItem(placement: .primaryAction) {
                Menu {
                    Button { askingPort = true } label: {
                        Label("Preview a port…", systemImage: "safari")
                    }
                    Button(role: .destructive) { askingRestart = true } label: {
                        Label("Restart machine…", systemImage: "arrow.clockwise")
                    }
                } label: {
                    Label("Machine", systemImage: Self.moreGlyph)
                }
            }
        }
        .alert("Preview a dev server", isPresented: $askingPort) {
            TextField("3000", text: $port)
                .keyboardType(.numberPad)
            Button("Cancel", role: .cancel) {}
            Button("Open") { Task { _ = await app.perform { try await openPreview() } } }
        } message: {
            Text("The port a server listens on inside the team machine.")
        }
        .confirmDestructive("Restart the machine?", isPresented: $askingRestart, actionLabel: "Restart",
                            message: "Running programs stop; files in /workspace stay.") {
            Task { _ = await app.perform { try await restart() } }
        }
        .sheet(item: $preview) { link in
            SafariView(url: link.url).ignoresSafeArea()
        }
    }

    /// iOS 26 draws the glass circle around toolbar buttons itself.
    private static var moreGlyph: String {
        if #available(iOS 26, *) { return "ellipsis" }
        return "ellipsis.circle"
    }

    private func openPreview() async throws {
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
        restarts += 1
    }
}

private enum MachinePane: Hashable {
    case terminal, files
}

// MARK: - Terminal

/// A shell on the team machine; it connects while it's on screen (tmux keeps what runs when it disconnects). Always
/// dark, edge to edge under the home indicator; the connection's state floats over it in a capsule.
private struct MachineTerminalPane: View {
    let chatId: String
    let restarts: Int
    @Environment(AppModel.self) private var app
    @Environment(\.accessibilityReduceMotion) private var reduce
    @State private var connection = TerminalConnection()
    /// The status as shown: "Connecting" only after a short wait, so a quick connect doesn't flash it.
    @State private var shown = ""

    var body: some View {
        TerminalHost(connection: connection)
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .background(Color(rgb: TerminalTheme.background).ignoresSafeArea(.container, edges: .bottom))
            .overlay(alignment: .top) {
                if !shown.isEmpty {
                    statusCapsule
                        .padding(.top, Space.s)
                        .padding(.horizontal, Space.l)
                        .transition(.drop(reduce: reduce))
                }
            }
            .motion(Motion.lively, value: shown)
            .environment(\.colorScheme, .dark)
            .onAppear { connection.start(client: app.api, chatId: chatId) }
            .onDisappear { connection.stop() }
            .onChange(of: restarts) {
                Task {
                    // give the machine a moment to come back
                    try? await Task.sleep(for: .seconds(1.5))
                    connection.reconnect()
                }
            }
            .task(id: connection.status) {
                let status = connection.status
                if status == MachineTerminal.connecting {
                    try? await Task.sleep(for: .milliseconds(600))
                    if Task.isCancelled { return }
                }
                shown = status
            }
    }

    private var connecting: Bool { connection.status == MachineTerminal.connecting }

    private var statusCapsule: some View {
        HStack(spacing: Space.s) {
            if connecting {
                ProgressView().controlSize(.small).tint(.white)
            } else {
                Image(systemName: connection.closed ? "bolt.horizontal.circle" : "exclamationmark.triangle.fill")
                    .foregroundStyle(connection.closed ? Color.secondary : Color.warn)
            }
            Text(shown)
                .font(.footnote.weight(.semibold))
                .foregroundStyle(.white)
                .lineLimit(2)
                .contentTransition(.opacity)
            if connection.closed {
                Button("Reconnect") { connection.reconnect() }
                    .font(.footnote.weight(.semibold))
                    .emberProminent()
                    .buttonBorderShape(.capsule)
            }
        }
        .padding(.leading, Space.l)
        .padding(.trailing, connection.closed ? Space.xs : Space.l)
        .padding(.vertical, Space.xs)
        .frame(minHeight: 44)
        .floatingGlass(in: Capsule())
        .accessibilityElement(children: .combine)
    }
}

// MARK: - Files

/// The machine's folders, from /workspace: folders open in place, files in a sheet.
private struct MachineFilesPane: View {
    let chatId: String
    @Environment(AppModel.self) private var app
    @State private var path = MachinePath.workspace
    @State private var entries = Remote<[MachineEntry]>()
    /// The folder `entries` holds; while it differs from `path` the old listing shows dimmed.
    @State private var loadedPath = MachinePath.workspace
    @State private var file: MachineOpenFile?
    @State private var opening: String?

    var body: some View {
        List {
            Section {
                if path != MachinePath.workspace {
                    Button {
                        withMotion(Motion.snappy) { path = MachinePath.up(path) }
                    } label: {
                        Label("Back to \(MachinePath.fileName(MachinePath.up(path)))", systemImage: "arrow.turn.left.up")
                    }
                    .tint(Color.emberText)
                }
                listing
            } header: {
                Text(path)
                    .font(.footnote.monospaced())
                    .textCase(nil)
                    .lineLimit(1)
                    .truncationMode(.head)
                    .contentTransition(.opacity)
            }
        }
        .listStyle(.plain)
        .task(id: path) { await load() }
        .refreshable { await load() }
        .sheet(item: $file) { f in
            MachineFileSheet(file: f)
                .presentationDetents([.medium, .large])
                .presentationDragIndicator(.visible)
        }
    }

    @ViewBuilder
    private var listing: some View {
        if let list = entries.value {
            Group {
                if list.isEmpty {
                    Text("This folder is empty.")
                        .foregroundStyle(.secondary)
                } else {
                    ForEach(list) { entry in
                        Button {
                            tap(entry)
                        } label: {
                            MachineEntryRow(entry: entry, opening: opening == entry.name)
                        }
                        .tint(.primary)
                    }
                }
            }
            .opacity(loadedPath == path ? 1 : 0.4)
            .motion(Motion.fade, value: loadedPath == path)
        } else if let error = entries.error {
            InlineErrorRow(message: error) { await load() }
        } else {
            ForEach(MachineFilesPane.samples) { entry in
                MachineEntryRow(entry: entry, opening: false)
            }
            .skeleton()
        }
    }

    private static let samples = [
        MachineEntry(name: "src", type: "dir"), MachineEntry(name: "docs", type: "dir"),
        MachineEntry(name: "README.md", type: "file", size: 2048), MachineEntry(name: "package.json", type: "file", size: 812),
    ]

    private func load() async {
        let folder = path
        await entries.load(app) { try await app.api.machineList(chatId: chatId, path: folder) }
        if entries.error == nil { loadedPath = folder }
    }

    private func tap(_ entry: MachineEntry) {
        let target = MachinePath.child(path, entry.name)
        if entry.isDir {
            withMotion(Motion.snappy) { path = target }
            return
        }
        opening = entry.name
        Task {
            await app.perform {
                let r = try await app.api.machineRead(chatId: chatId, path: target, limit: 2000)
                file = MachineOpenFile(path: target, content: r.display)
            }
            opening = nil
        }
    }
}

private struct MachineEntryRow: View {
    let entry: MachineEntry
    let opening: Bool

    var body: some View {
        HStack(spacing: Space.m) {
            Image(systemName: entry.isDir ? "folder.fill" : "doc")
                .foregroundStyle(entry.isDir ? Color.ember : Color.secondary)
                .frame(width: 22)
                .accessibilityHidden(true)
            Text(entry.name)
                .font(.subheadline.monospaced())
                .lineLimit(1)
                .truncationMode(.middle)
            Spacer(minLength: Space.s)
            if opening {
                ProgressView().controlSize(.small)
            } else if entry.isDir {
                Image(systemName: "chevron.right")
                    .font(.footnote.weight(.semibold))
                    .foregroundStyle(.tertiary)
                    .accessibilityHidden(true)
            } else if let size = entry.sizeLabel {
                Text(size)
                    .font(.footnote)
                    .foregroundStyle(.secondary)
                    .monospacedDigit()
            }
        }
        .frame(minHeight: 32)
        .contentShape(Rectangle())
        .accessibilityElement(children: .combine)
        .accessibilityHint(entry.isDir ? "Opens the folder" : "Opens the file")
    }
}

private struct MachineOpenFile: Identifiable {
    let path: String
    let content: String
    var id: String { path }
}

/// A file's first 2000 lines, monospaced, with Share.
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
                ToolbarItem(placement: .topBarLeading) {
                    ShareLink(item: file.content, preview: SharePreview(MachinePath.fileName(file.path))) {
                        Label("Share", systemImage: "square.and.arrow.up")
                    }
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Done") { dismiss() }
                }
            }
        }
    }
}
