import SwiftUI
import ForgeCore

// Settings → Connections (the web app's Connections.tsx): MCP servers the bots can use, at a URL or on a team's
// machine. The page lists them (swipe to turn off or remove); each pushes its own page with its status, tools (each
// Allow / Ask / Off), where bots can use it, and sign in / restart / refresh, turn off and remove.

struct ConnectionsPage: View {
    @Environment(AppModel.self) private var app
    @Environment(\.openURL) private var openURL
    let data: SettingsData
    @State private var removing: Connection?

    var body: some View {
        List {
            if let signIn = data.signIn {
                Section {
                    signInBanner(signIn)
                }
                .transition(.opacity)
            }
            Section {
                if let list = data.connections.value {
                    if list.isEmpty {
                        Button { data.sheet = .addConnection } label: {
                            Label("Connect your first server", systemImage: "plus.circle.fill")
                        }
                        .tint(Color.emberText)
                    }
                    ForEach(list) { c in
                        row(c)
                    }
                } else {
                    ConnectionHeadline(connection: nil, chatTitle: nil).skeleton()
                    SettingsPending(remote: data.connections, sample: "github")
                }
            } footer: {
                Text("MCP servers your bots can use, in chat and in background runs. Keys and sign-ins stay on your server; tools that only read run on their own, the rest ask you first.")
            }
        }
        .navigationTitle("Connections")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .primaryAction) {
                Button { data.sheet = .addConnection } label: { Label("Connect a server", systemImage: "plus") }
            }
        }
        .refreshable { await data.loadConnections(app) }
        .motion(Motion.smooth, value: data.signIn)
        .settingsSheets(data)
        .confirmDestructive(item: $removing, title: { "Remove \($0.name)?" }, actionLabel: "Remove",
                            message: { _ in "Its key or sign-in is deleted, and bots can't use its tools any more." }) { c in
            Task { await ConnectionActions.remove(c, data: data, app: app) }
        }
    }

    private func row(_ c: Connection) -> some View {
        NavigationLink {
            ConnectionDetailPage(id: c.id, data: data)
        } label: {
            ConnectionHeadline(connection: c, chatTitle: app.chat(c.chatId)?.title)
        }
        .swipeActions(edge: .trailing) {
            Button(role: .destructive) { removing = c } label: { Label("Remove", systemImage: "trash") }
        }
        .swipeActions(edge: .leading) {
            Button {
                Task { await ConnectionActions.toggle(c, data: data, app: app) }
            } label: {
                Label(c.toggleLabel, systemImage: c.enabled ? "pause.circle" : "play.circle")
            }
            .tint(c.enabled ? .gray : Color.ok)
        }
        .contextMenu {
            Button {
                Task { await ConnectionActions.toggle(c, data: data, app: app) }
            } label: {
                Label(c.toggleLabel, systemImage: c.enabled ? "pause.circle" : "play.circle")
            }
            Button(role: .destructive) { removing = c } label: { Label("Remove", systemImage: "trash") }
        }
    }

    /// Shown after adding or refreshing a connection that needs you to sign in; it goes away after the tap.
    private func signInBanner(_ s: ConnectionSignIn) -> some View {
        VStack(alignment: .leading, spacing: Space.m) {
            Label {
                Text(verbatim: "Sign in to \(s.name) to finish connecting.")
            } icon: {
                Image(systemName: "person.badge.key.fill").foregroundStyle(Color.emberText)
            }
            .font(.subheadline.weight(.semibold))
            Button {
                openURL(s.url)
                Task {
                    try? await Task.sleep(for: .seconds(1))
                    if data.signIn == s { data.signIn = nil }
                }
            } label: {
                Label("Sign in", systemImage: "arrow.up.right.square").frame(maxWidth: .infinity)
            }
            .emberProminent()
            .controlSize(.large)
        }
        .padding(.vertical, Space.xs)
        .listRowBackground(Color.emberSoft)
    }
}

/// What a connection's swipes, context menu and page share.
@MainActor
enum ConnectionActions {
    static func toggle(_ c: Connection, data: SettingsData, app: AppModel) async {
        let ok = await app.perform {
            try await app.api.setConnection(id: c.id, enabled: !c.enabled)
        }
        if ok { app.show(c.enabled ? "Turned off" : "Turned on", kind: .success) }
        await data.loadConnections(app)
    }

    static func remove(_ c: Connection, data: SettingsData, app: AppModel) async {
        let ok = await app.perform {
            try await app.api.removeConnection(id: c.id)
        }
        if ok {
            withMotion(Motion.smooth) { data.connections.value?.removeAll { $0.id == c.id } }
            app.show("Removed \(c.name)", kind: .success)
        }
        await data.loadConnections(app)
    }
}

/// One connection's page: what it is, what needs your attention, its tools, where bots can use it, and actions.
struct ConnectionDetailPage: View {
    @Environment(AppModel.self) private var app
    @Environment(\.dismiss) private var dismiss
    let id: String
    let data: SettingsData
    @State private var removing = false
    @State private var removed = 0

    private var connection: Connection? { data.connections.value?.first { $0.id == id } }

    var body: some View {
        Group {
            if let c = connection {
                form(c)
            } else if data.connections.value != nil {
                ContentUnavailableView("This connection is gone", systemImage: "powerplug",
                                       description: Text("It was removed."))
            } else {
                ProgressView()
            }
        }
        .navigationTitle(connection?.name ?? "Connection")
        .navigationBarTitleDisplayMode(.inline)
        .refreshable { await data.loadConnections(app) }
        .sensoryFeedback(.destructive, trigger: removed)
    }

    private func form(_ c: Connection) -> some View {
        Form {
            Section {
                ConnectionHeadline(connection: c, chatTitle: app.chat(c.chatId)?.title)
                if let error = c.errorLine {
                    Label(error, systemImage: "exclamationmark.triangle.fill")
                        .font(.footnote)
                        .foregroundStyle(Color.bad)
                }
            }
            if c.needsReview > 0 {
                Section {
                    Text(verbatim: c.reviewText).font(.subheadline)
                    ActButton {
                        try await app.api.approveConnectionTools(id: c.id)
                        app.show("Approved", kind: .success)
                        await data.loadConnections(app)
                    } label: {
                        Label("Approve the new tools", systemImage: "checkmark.seal.fill").frame(maxWidth: .infinity)
                    }
                    .emberProminent()
                    .controlSize(.large)
                }
                .listRowBackground(Color.warnSoft)
                .transition(.opacity)
            }
            if !c.tools.isEmpty {
                Section {
                    ForEach(c.tools) { tool in
                        ConnectionToolRow(connection: c, tool: tool, data: data)
                    }
                } header: {
                    Text(Connection.toolCount(c.tools.count))
                } footer: {
                    Text("Allow runs it on its own; Ask waits for your tap; Off hides it from the bots.")
                }
            }
            Section {
                ConnectionScopePicker(connection: c, data: data)
            }
            Section {
                ActButton {
                    try await reconnect(c)
                } label: {
                    Label(c.refreshLabel, systemImage: c.status == "needs_auth" ? "person.badge.key" : "arrow.clockwise")
                }
                .tint(Color.emberText)
                ActButton {
                    try await app.api.setConnection(id: c.id, enabled: !c.enabled)
                    app.show(c.enabled ? "Turned off" : "Turned on", kind: .success)
                    await data.loadConnections(app)
                } label: {
                    Label(c.toggleLabel, systemImage: c.enabled ? "pause.circle" : "play.circle")
                }
                .tint(Color.emberText)
            }
            Section {
                Button(role: .destructive) { removing = true } label: {
                    Label("Remove connection", systemImage: "trash")
                }
            }
        }
        .motion(Motion.smooth, value: c.needsReview)
        .confirmDestructive("Remove \(c.name)?", isPresented: $removing, actionLabel: "Remove",
                            message: "Its key or sign-in is deleted, and bots can't use its tools any more.") {
            Task {
                await ConnectionActions.remove(c, data: data, app: app)
                removed += 1
                dismiss()
            }
        }
    }

    private func reconnect(_ c: Connection) async throws {
        let r = try await app.api.refreshConnection(id: c.id)
        if let u = r.authorizeUrl, let url = URL(string: u) {
            data.signIn = ConnectionSignIn(name: c.name, url: url)
            dismiss()
        } else {
            app.show(r.toast, kind: .success)
        }
        await data.loadConnections(app)
    }
}

/// Name, status, where it runs, and "3 tools · every chat · signed in". A nil connection is the loading skeleton.
struct ConnectionHeadline: View {
    let connection: Connection?
    let chatTitle: String?

    var body: some View {
        VStack(alignment: .leading, spacing: Space.xs) {
            FlowLayout(spacing: Space.s, lineSpacing: Space.xs) {
                Text(verbatim: connection?.name ?? "github").font(.body.weight(.semibold))
                Pill(connection?.statusLabel ?? "Connected", tone: connection.map { Tone($0.statusTone) } ?? .ok)
                    .contentTransition(.opacity)
                if connection?.fromSkill == true {
                    Pill("From a skill")
                }
            }
            Text(verbatim: connection?.location ?? "https://mcp.example.com/mcp")
                .font(.footnote.monospaced())
                .foregroundStyle(.secondary)
                .lineLimit(2)
                .truncationMode(.middle)
            Text(verbatim: connection?.summary(chatTitle: chatTitle) ?? "3 tools · every chat")
                .font(.footnote)
                .foregroundStyle(.secondary)
        }
        .padding(.vertical, Space.xxs)
        .accessibilityElement(children: .combine)
    }
}

/// One tool: its name, what it does, and Allow / Ask / Off.
struct ConnectionToolRow: View {
    @Environment(AppModel.self) private var app
    @Environment(\.dynamicTypeSize) private var typeSize
    let connection: Connection
    let tool: ConnectionTool
    let data: SettingsData
    /// The mode just picked, shown until the list reloads.
    @State private var picked: ConnectionToolMode?

    var body: some View {
        VStack(alignment: .leading, spacing: Space.s) {
            HStack(spacing: Space.s) {
                Text(verbatim: tool.name).font(.footnote.monospaced().weight(.medium))
                if !tool.approved {
                    Pill("Not approved", tone: .warn)
                }
            }
            if !tool.description.isEmpty {
                Text(verbatim: tool.description)
                    .font(.footnote)
                    .foregroundStyle(.secondary)
                    .lineLimit(4)
            }
            if typeSize.isAccessibilitySize {
                picker.pickerStyle(.menu)
            } else {
                picker.pickerStyle(.segmented)
            }
        }
        .padding(.vertical, Space.xs)
        .sensoryFeedback(.selection, trigger: picked) { _, new in new != nil }
    }

    /// Segmented, or a menu at accessibility sizes where three labels don't fit.
    private var picker: some View {
        Picker("Mode for \(tool.name)", selection: mode) {
            ForEach(ConnectionToolMode.allCases) { m in
                Text(m.label).tag(m)
            }
        }
        .labelsHidden()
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
    @State private var discarding = false
    @FocusState private var focus: Field?

    private enum Field: Hashable { case name, command, url, token }

    /// The team whose machine starts a command: the one picked, or the first chat.
    private var teamId: String? { team ?? app.chats.first?.id }

    private var canConnect: Bool {
        if name.isEmpty { return false }
        switch place {
        case .remote: return !url.trimmed.isEmpty && (auth != .bearer || !token.trimmed.isEmpty)
        case .stdio: return !command.trimmed.isEmpty && teamId != nil
        }
    }

    private var dirty: Bool { !name.isEmpty || !command.isEmpty || !url.isEmpty || !token.isEmpty }

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    Picker("Where it runs", selection: $place) {
                        ForEach(ConnectionPlace.allCases) { p in
                            Text(p.label).tag(p)
                        }
                    }
                    .pickerStyle(.segmented)
                    .labelsHidden()
                    .listRowBackground(Color.clear)
                    .listRowInsets(EdgeInsets())
                }
                nameSection
                if place == .stdio {
                    machineSections
                } else {
                    remoteSections
                }
            }
            .navigationTitle("Connect a server")
            .navigationBarTitleDisplayMode(.inline)
            .scrollDismissesKeyboard(.interactively)
            .motion(Motion.snappy, value: place)
            .motion(Motion.snappy, value: auth)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Cancel") { if dirty { discarding = true } else { dismiss() } }
                }
                ToolbarItem(placement: .confirmationAction) {
                    ActButton { try await connect() } label: { Text("Connect").bold() }
                        .disabled(!canConnect)
                }
            }
            .confirmDestructive("Discard this connection?", isPresented: $discarding, actionLabel: "Discard") { dismiss() }
        }
        .interactiveDismissDisabled(dirty)
        .onAppear { focus = .name }
    }

    private var nameSection: some View {
        Section {
            TextField("github", text: $name)
                .font(.body.monospaced())
                .textInputAutocapitalization(.never)
                .autocorrectionDisabled()
                .focused($focus, equals: .name)
                .submitLabel(.next)
                .onSubmit { focus = place == .stdio ? .command : .url }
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
            TextField("npx -y @modelcontextprotocol/server-memory", text: $command, axis: .vertical)
                .font(.body.monospaced())
                .textInputAutocapitalization(.never)
                .autocorrectionDisabled()
                .focused($focus, equals: .command)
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
                .focused($focus, equals: .url)
                .submitLabel(auth == .bearer ? .next : .done)
                .onSubmit { if auth == .bearer { focus = .token } }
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
                    .focused($focus, equals: .token)
                    .submitLabel(.done)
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
        app.show(added.toast ?? "Connected \(added.connection.name)", kind: .success)
        if let u = added.authorizeUrl, let link = URL(string: u) {
            data.signIn = ConnectionSignIn(name: added.connection.name, url: link)
        }
        dismiss()
        await data.loadConnections(app)
    }
}
