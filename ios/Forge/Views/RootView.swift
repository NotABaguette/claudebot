import SwiftUI
import UIKit
import ForgeCore

enum AppSheet: String, Identifiable {
    case newChat, bots, learning, routines, settings
    var id: String { rawValue }
}

struct RootView: View {
    @Environment(AppModel.self) private var model

    var body: some View {
        Group {
            if model.config == nil {
                PairView()
            } else {
                ChatListView()
            }
        }
        .overlay(alignment: .top) { BannerView() }
    }
}

struct ChatListView: View {
    @Environment(AppModel.self) private var model
    @State private var path: [String] = []
    @State private var sheet: AppSheet?

    var body: some View {
        NavigationStack(path: $path) {
            List {
                if !model.approvals.isEmpty {
                    Section("Waiting for you") {
                        ForEach(model.approvals) { a in ApprovalItem(approval: a) }
                    }
                }
                Section {
                    ForEach(model.sortedChats) { chat in
                        NavigationLink(value: chat.id) { ChatRow(chat: chat) }
                    }
                    .onDelete { idx in
                        let ids = idx.map { model.sortedChats[$0].id }
                        ids.forEach(model.deleteChat)
                    }
                }
            }
            .listStyle(.plain)
            .overlay {
                if model.chats.isEmpty {
                    ContentUnavailableView {
                        Label("No teams yet", systemImage: "person.3.sequence")
                    } description: {
                        Text("Start a team of focused bots. Give them one goal and watch them build.")
                    } actions: {
                        Button("Start a team") { sheet = .newChat }.buttonStyle(.borderedProminent)
                    }
                }
            }
            .navigationTitle("Forge")
            .navigationDestination(for: String.self) { ChatView(chatId: $0) }
            .toolbar {
                ToolbarItem(placement: .topBarLeading) {
                    Menu {
                        Button { sheet = .bots } label: { Label("Bots", systemImage: "person.2") }
                        Button { sheet = .learning } label: {
                            Label(model.pendingLearning > 0 ? "Learning (\(model.pendingLearning))" : "Learning", systemImage: "brain")
                        }
                        Button { sheet = .routines } label: { Label("Automations", systemImage: "clock.arrow.circlepath") }
                        Button { sheet = .settings } label: { Label("Settings", systemImage: "gear") }
                    } label: {
                        Image(systemName: model.pendingLearning > 0 ? "brain.filled.head.profile" : "line.3.horizontal")
                    }
                }
                ToolbarItem(placement: .topBarTrailing) {
                    Button { sheet = .newChat } label: { Image(systemName: "square.and.pencil") }
                }
            }
            .refreshable { await model.syncFeed() }
            .sheet(item: $sheet) { s in
                switch s {
                case .newChat: NewChatView { id in path = [id] }
                case .bots: NavigationStack { BotsView() }
                case .learning: NavigationStack { LearningView() }
                case .routines: NavigationStack { RoutinesView() }
                case .settings: NavigationStack { SettingsView() }
                }
            }
            .onChange(of: model.openChatId) { _, id in
                guard let id, model.chat(id) != nil else { return }
                sheet = nil
                path = [id]
                model.openChatId = nil
            }
        }
    }
}

struct ChatRow: View {
    @Environment(AppModel.self) private var model
    let chat: ChatMeta

    var body: some View {
        HStack(spacing: 12) {
            AvatarStack(bots: chat.info.botIds.compactMap { model.bot($0) })
            VStack(alignment: .leading, spacing: 3) {
                HStack {
                    Text(chat.info.title).font(.headline).lineLimit(1)
                    Spacer()
                    if model.isBusy(chat.id) {
                        ProgressView().controlSize(.mini)
                    } else {
                        Text(chat.updatedAt, style: .relative).font(.caption2).foregroundStyle(.tertiary)
                    }
                }
                if let goal = chat.info.goal {
                    Text("🎯 \(goal)").font(.caption).foregroundStyle(.secondary).lineLimit(1)
                }
                Text(chat.preview.isEmpty ? "No messages yet" : chat.preview)
                    .font(.subheadline).foregroundStyle(.secondary).lineLimit(2)
            }
        }
        .padding(.vertical, 4)
    }
}

struct AvatarStack: View {
    let bots: [Bot]
    var body: some View {
        ZStack {
            ForEach(Array(bots.prefix(3).enumerated()), id: \.offset) { i, b in
                Text(b.emoji)
                    .font(.system(size: bots.count > 1 ? 18 : 26))
                    .frame(width: bots.count > 1 ? 30 : 44, height: bots.count > 1 ? 30 : 44)
                    .background(Circle().fill(.thinMaterial))
                    .offset(x: bots.count > 1 ? CGFloat(i) * 9 - 9 : 0, y: bots.count > 1 ? CGFloat(i % 2) * 10 - 5 : 0)
            }
        }
        .frame(width: 48, height: 48)
    }
}

struct ApprovalItem: View {
    @Environment(AppModel.self) private var model
    let approval: PendingApproval

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text([model.chat(approval.chatId)?.info.title, approval.bot, approval.runId == nil ? nil : "background run"].compactMap { $0 }.joined(separator: " · "))
                .font(.caption).foregroundStyle(.secondary)
            Text(approval.command).font(.callout.monospaced()).lineLimit(4)
            if !approval.reason.isEmpty {
                Label(approval.reason, systemImage: "exclamationmark.shield").font(.caption).foregroundStyle(.orange)
            }
            HStack {
                Button("Allow") { model.answer(approval, allow: true) }.buttonStyle(.borderedProminent)
                Button("Deny", role: .destructive) { model.answer(approval, allow: false) }.buttonStyle(.bordered)
            }
        }
        .padding(.vertical, 4)
    }
}

struct BannerView: View {
    @Environment(AppModel.self) private var model

    var body: some View {
        if let text = model.banner {
            Text(text)
                .font(.callout)
                .padding(.horizontal, 14).padding(.vertical, 10)
                .background(.regularMaterial, in: Capsule())
                .shadow(radius: 6, y: 2)
                .padding(.top, 6)
                .padding(.horizontal)
                .onTapGesture { model.banner = nil }
                .task(id: text) {
                    try? await Task.sleep(for: .seconds(4))
                    if model.banner == text { withAnimation { model.banner = nil } }
                }
                .transition(.move(edge: .top).combined(with: .opacity))
        }
    }
}

/// First launch: connect the app to your own backend.
struct PairView: View {
    @Environment(AppModel.self) private var model
    @State private var link = ""
    @State private var url = ""
    @State private var token = ""
    @State private var busy = false
    @State private var error: String?

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    VStack(alignment: .leading, spacing: 8) {
                        Text("⚒️ Forge").font(.largeTitle.bold())
                        Text("Teams of focused Claude bots that build toward one goal, with a real machine to work on. Connect the Forge server you installed on your own VPS or Mac (see docs/SETUP.md); your API key stays there, never on this phone.")
                            .foregroundStyle(.secondary)
                    }
                    .padding(.vertical, 6)
                }
                Section("Pairing link") {
                    TextField("forge://pair?url=…&token=…", text: $link, axis: .vertical)
                        .textInputAutocapitalization(.never).autocorrectionDisabled()
                    Button("Paste") { link = UIPasteboard.general.string ?? "" }
                }
                Section("Or enter it yourself") {
                    TextField("https://forge.example.com", text: $url)
                        .keyboardType(.URL).textInputAutocapitalization(.never).autocorrectionDisabled()
                    SecureField("App token", text: $token)
                }
                if let error { Section { Text(error).foregroundStyle(.red) } }
                Section {
                    Button {
                        connect()
                    } label: {
                        HStack { Text("Connect"); Spacer(); if busy { ProgressView() } }
                    }
                    .disabled(busy || (link.isEmpty && (url.isEmpty || token.isEmpty)))
                }
            }
            .navigationTitle("Connect")
        }
    }

    private func connect() {
        error = nil
        let cfg: BackendConfig?
        if !link.isEmpty {
            cfg = BackendConfig.fromPairing(link)
        } else if let u = URL(string: url.trimmingCharacters(in: .whitespaces)), u.scheme == "https", token.count >= 24 {
            cfg = BackendConfig(baseURL: u, token: token.trimmingCharacters(in: .whitespaces))
        } else {
            cfg = nil
        }
        guard let cfg else { error = "That link or URL/token doesn't look right. The URL must be https and the token at least 24 characters."; return }
        busy = true
        Task {
            do { try await model.pair(cfg) } catch {
                self.error = (error as? LocalizedError)?.errorDescription ?? error.localizedDescription
            }
            busy = false
        }
    }
}
