import SwiftUI
import ForgeCore

// Settings → Connections (the web app's Connections.tsx): MCP servers the bots can use, at a URL or on a team's
// machine. Each connection is its own group: status, tools (each Allow / Ask / Off), where bots can use it, and
// sign in / restart / refresh, turn off and remove.

struct ConnectionsSection: View {
    @Environment(\.openURL) private var openURL
    let data: SettingsData

    var body: some View {
        Section {
            Text(verbatim: "MCP servers your bots can use, in chat and in background runs: a service at a URL, or a server that runs on a team's machine. Keys and sign-ins stay on your server; each call is logged. Tools that only read run on their own; the rest ask you first until you say otherwise.")
                .font(.footnote)
                .foregroundStyle(.secondary)
            if let signIn = data.signIn {
                signInBanner(signIn)
            }
            if let list = data.connections.value {
                if list.isEmpty {
                    Text(verbatim: "Nothing connected yet. Add a server by its URL (for example https://mcp.example.com/mcp).")
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                }
            } else {
                SettingsLoadingRow(error: data.connections.error)
            }
        } header: {
            HStack {
                Label("Connections", systemImage: "powerplug")
                Spacer()
                Button {
                    data.sheet = .addConnection
                } label: {
                    Label("Add", systemImage: "plus")
                }
            }
        }
        ForEach(data.connections.value ?? []) { c in
            ConnectionCard(connection: c, data: data)
        }
    }

    /// Shown after adding or refreshing a connection that needs you to sign in; it goes away after the tap.
    private func signInBanner(_ s: ConnectionSignIn) -> some View {
        HStack(spacing: 10) {
            Text(verbatim: "Sign in to \(s.name) to finish connecting.")
                .font(.subheadline)
            Spacer(minLength: 6)
            Button {
                openURL(s.url)
                Task {
                    try? await Task.sleep(for: .seconds(1))
                    if data.signIn == s { data.signIn = nil }
                }
            } label: {
                Label("Sign in", systemImage: "arrow.up.right.square")
            }
            .buttonStyle(.borderedProminent)
            .controlSize(.small)
        }
        .listRowBackground(Color.ember.opacity(0.1))
    }
}

/// One connection, as its own group of rows.
struct ConnectionCard: View {
    @Environment(AppModel.self) private var app
    let connection: Connection
    let data: SettingsData
    @State private var open = false

    private var c: Connection { connection }

    var body: some View {
        Section {
            summaryRow
            if let error = c.errorLine {
                Text(verbatim: error)
                    .font(.footnote)
                    .foregroundStyle(Color.bad)
            }
            if c.needsReview > 0 {
                reviewRow
            }
            if open {
                ForEach(c.tools) { tool in
                    ConnectionToolRow(connection: c, tool: tool, data: data)
                }
                ConnectionScopePicker(connection: c, data: data)
            }
            actionsRow
        }
    }

    private var summaryRow: some View {
        Button {
            withAnimation { open.toggle() }
        } label: {
            HStack(alignment: .top, spacing: 10) {
                Image(systemName: open ? "chevron.down" : "chevron.right")
                    .font(.footnote.weight(.semibold))
                    .foregroundStyle(.secondary)
                    .frame(width: 14)
                    .padding(.top, 4)
                ConnectionHeadline(connection: c, chatTitle: app.chat(c.chatId)?.title)
                Spacer(minLength: 0)
            }
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityHint(Text(verbatim: open ? "Hide tools" : "Show tools"))
    }

    private var reviewRow: some View {
        HStack(alignment: .center, spacing: 10) {
            Text(verbatim: c.reviewText).font(.footnote)
            Spacer(minLength: 6)
            ActButton("Approve") {
                try await app.api.approveConnectionTools(id: c.id)
                await data.loadConnections(app)
            }
            .buttonStyle(.borderless)
        }
        .listRowBackground(Color.warn.opacity(0.12))
    }

    private var actionsRow: some View {
        HStack(spacing: 18) {
            ActButton {
                try await reconnect()
            } label: {
                Label(c.refreshLabel, systemImage: "arrow.clockwise")
            }
            ActButton(c.toggleLabel) {
                try await app.api.setConnection(id: c.id, enabled: !c.enabled)
                await data.loadConnections(app)
            }
            Spacer()
            ActButton("Remove", role: .destructive, confirm: c.removeQuestion, confirmLabel: "Remove") {
                try await app.api.removeConnection(id: c.id)
                await data.loadConnections(app)
            }
        }
        .font(.subheadline)
        .buttonStyle(.borderless)
    }

    private func reconnect() async throws {
        let r = try await app.api.refreshConnection(id: c.id)
        if let u = r.authorizeUrl, let url = URL(string: u) {
            data.signIn = ConnectionSignIn(name: c.name, url: url)
        } else {
            app.show(r.toast)
        }
        await data.loadConnections(app)
    }
}

/// Name, status, where it runs, and "3 tools · every chat · signed in".
struct ConnectionHeadline: View {
    let connection: Connection
    let chatTitle: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 3) {
            HStack(spacing: 6) {
                Text(verbatim: connection.name).bold()
                Pill(connection.statusLabel, tint: Color.tone(connection.statusTone))
                if connection.fromSkill {
                    Pill("from a skill")
                }
            }
            Text(verbatim: connection.location)
                .font(.caption.monospaced())
                .foregroundStyle(.secondary)
                .lineLimit(2)
            Text(verbatim: connection.summary(chatTitle: chatTitle))
                .font(.caption)
                .foregroundStyle(.secondary)
        }
    }
}

/// One tool: its name, what it does, and Allow / Ask / Off.
struct ConnectionToolRow: View {
    @Environment(AppModel.self) private var app
    let connection: Connection
    let tool: ConnectionTool
    let data: SettingsData
    /// The mode just picked, shown until the list reloads.
    @State private var picked: ConnectionToolMode?

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 6) {
                Text(verbatim: tool.name).font(.footnote.monospaced())
                if !tool.approved {
                    Pill("not approved", tint: Color.warn)
                }
            }
            Text(verbatim: tool.description.isEmpty ? "No description." : tool.description)
                .font(.caption)
                .foregroundStyle(.secondary)
            Picker("Mode", selection: mode) {
                ForEach(ConnectionToolMode.allCases) { m in
                    Text(m.label).tag(m)
                }
            }
            .pickerStyle(.segmented)
            .labelsHidden()
        }
        .padding(.vertical, 2)
    }

    private var mode: Binding<ConnectionToolMode> {
        Binding(
            get: { picked ?? tool.mode },
            set: { m in change(m) }
        )
    }

    private func change(_ m: ConnectionToolMode) {
        picked = m
        Task {
            await app.perform {
                try await app.api.setConnectionTool(id: connection.id, tool: tool.name, mode: m)
            }
            await data.loadConnections(app)
            picked = nil
        }
    }
}

/// "Where bots can use it": every chat, or only one.
struct ConnectionScopePicker: View {
    @Environment(AppModel.self) private var app
    let connection: Connection
    let data: SettingsData

    var body: some View {
        Picker("Where bots can use it", selection: scope) {
            Text("Every chat").tag(String?.none)
            ForEach(app.chats) { chat in
                Text(verbatim: "Only " + chat.title).tag(Optional(chat.id))
            }
            if let id = connection.chatId, app.chat(id) == nil {
                Text("Only one chat").tag(Optional(id))
            }
        }
    }

    private var scope: Binding<String?> {
        Binding(
            get: { connection.chatId },
            set: { id in change(id) }
        )
    }

    private func change(_ id: String?) {
        Task {
            await app.perform {
                try await app.api.setConnection(id: connection.id, chatId: id)
            }
            await data.loadConnections(app)
        }
    }
}

// MARK: - Connect an MCP server

struct AddConnectionForm: View {
    @Environment(AppModel.self) private var app
    @Environment(\.dismiss) private var dismiss
    let data: SettingsData
    @State private var place: ConnectionPlace = .remote
    @State private var name = ""
    @State private var command = ""
    @State private var team: String?
    @State private var url = ""
    @State private var auth: ConnectionAuth = .oauth
    @State private var token = ""

    /// The team whose machine starts a command: the one picked, or the first chat.
    private var teamId: String? { team ?? app.chats.first?.id }

    private var canConnect: Bool {
        if name.isEmpty { return false }
        switch place {
        case .remote: return !url.trimmed.isEmpty && (auth != .bearer || !token.trimmed.isEmpty)
        case .stdio: return !command.trimmed.isEmpty && teamId != nil
        }
    }

    var body: some View {
        NavigationStack {
            Form {
                nameSection
                Section("Where it runs") {
                    Picker("Where it runs", selection: $place) {
                        ForEach(ConnectionPlace.allCases) { p in
                            Text(p.label).tag(p)
                        }
                    }
                    .pickerStyle(.segmented)
                    .labelsHidden()
                }
                if place == .stdio {
                    machineSections
                } else {
                    remoteSections
                }
            }
            .navigationTitle("Connect an MCP server")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Cancel") { dismiss() }
                }
                ToolbarItem(placement: .confirmationAction) {
                    ActButton("Connect") { try await connect() }
                        .disabled(!canConnect)
                }
            }
        }
    }

    private var nameSection: some View {
        Section {
            TextField("github", text: $name)
                .font(.body.monospaced())
                .textInputAutocapitalization(.never)
                .autocorrectionDisabled()
                .onChange(of: name) { _, v in
                    let clean = Connection.cleanName(v)
                    if clean != v { name = clean }
                }
        } header: {
            Text("Name")
        } footer: {
            Text(verbatim: "Short, like github or linear. Its tools show up as mcp__name__tool.")
        }
    }

    @ViewBuilder
    private var machineSections: some View {
        Section {
            TextField("npx -y @modelcontextprotocol/server-memory", text: $command)
                .font(.body.monospaced())
                .textInputAutocapitalization(.never)
                .autocorrectionDisabled()
        } header: {
            Text("Command")
        } footer: {
            Text(verbatim: "Starts inside the team's machine and talks over stdin/stdout. It gets no keys: connect a service that needs one by its URL.")
        }
        Section {
            Picker("Team", selection: teamBinding) {
                ForEach(app.chats) { chat in
                    Text(verbatim: chat.title).tag(Optional(chat.id))
                }
            }
        } footer: {
            Text(verbatim: "Its machine starts the server. You can open it to every chat afterwards.")
        }
    }

    @ViewBuilder
    private var remoteSections: some View {
        Section("Server URL") {
            TextField("https://mcp.example.com/mcp", text: $url)
                .font(.body.monospaced())
                .keyboardType(.URL)
                .textInputAutocapitalization(.never)
                .autocorrectionDisabled()
        }
        Section("How it signs in") {
            Picker("How it signs in", selection: $auth) {
                ForEach(ConnectionAuth.allCases) { a in
                    Text(a.label).tag(a)
                }
            }
            .pickerStyle(.segmented)
            .labelsHidden()
        }
        if auth == .bearer {
            Section {
                SecureField("Key", text: $token)
                    .font(.body.monospaced())
            } header: {
                Text("Key")
            } footer: {
                Text(verbatim: "Stored encrypted on your server. Bots never see it.")
            }
        }
    }

    private var teamBinding: Binding<String?> {
        Binding(get: { teamId }, set: { team = $0 })
    }

    private func connect() async throws {
        let added: ConnectionAdded
        switch place {
        case .stdio:
            guard let teamId else { return }
            added = try await app.api.addConnection(name: name, command: command, chatId: teamId)
        case .remote:
            added = try await app.api.addConnection(name: name, url: url, auth: auth, token: token)
        }
        if let toast = added.toast { app.show(toast) }
        if let u = added.authorizeUrl, let link = URL(string: u) {
            data.signIn = ConnectionSignIn(name: added.connection.name, url: link)
        }
        dismiss()
        await data.loadConnections(app)
    }
}
