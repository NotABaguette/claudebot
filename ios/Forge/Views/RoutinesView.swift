import SwiftUI
import ForgeCore

/// Automations: schedules (yours and the ones bots made for themselves), each chat's heartbeat, and webhook triggers.
/// The team keeps working while your phone is in your pocket.
struct RoutinesView: View {
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    @State private var routines: [RoutineRow] = []
    @State private var triggers: [TriggerRow] = []
    @State private var heartbeats: [String: Heartbeat] = [:]
    @State private var loading = true
    @State private var creating = false
    @State private var creatingTrigger = false

    private var schedules: [RoutineRow] { routines.filter { $0.createdBy != "heartbeat" } }

    var body: some View {
        List {
            Section {
                ForEach(schedules) { r in
                    VStack(alignment: .leading, spacing: 6) {
                        HStack {
                            Text(r.name).font(.headline)
                            if r.madeByBot { Text("by a bot").font(.caption2).padding(.horizontal, 6).padding(.vertical, 2).background(.tint.opacity(0.15), in: Capsule()) }
                            Spacer()
                            if r.runAt == nil {
                                Toggle("", isOn: Binding(get: { !r.isPaused }, set: { on in Task { await setPaused(r, !on) } })).labelsHidden()
                            }
                        }
                        Text("\(model.chat(r.chatId)?.info.title ?? "Chat") · \(when(r))")
                            .font(.caption).foregroundStyle(.secondary)
                        Text(r.prompt).font(.callout).lineLimit(3)
                        Button("Run now") { Task { await runNow(r) } }.controlSize(.small).buttonStyle(.bordered)
                    }
                    .padding(.vertical, 4)
                }
                .onDelete { idx in
                    let targets = idx.map { schedules[$0] }
                    Task { for r in targets { await delete(r) } }
                }
                Button { creating = true } label: { Label("New schedule", systemImage: "plus") }.disabled(model.chats.isEmpty)
            } header: {
                Text("Schedules")
            } footer: {
                Text("Bots can schedule their own follow-ups (\"check the deploy in an hour\"). Those continue the same conversation.")
            }

            Section {
                ForEach(model.sortedChats) { c in
                    NavigationLink {
                        HeartbeatView(chatId: c.id) { heartbeats[c.id] = $0 }
                    } label: {
                        LabeledContent(c.info.title, value: heartbeats[c.id]?.summary ?? "Off")
                    }
                }
            } header: {
                Text("Heartbeat")
            } footer: {
                Text("On a heartbeat, the chat's bots check in: they work through a checklist (HEARTBEAT.md), follow up on what's open, and stay quiet when nothing needs doing.")
            }

            Section {
                ForEach(triggers) { t in
                    NavigationLink {
                        TriggerDetailView(trigger: t) { Task { await load() } }
                    } label: {
                        VStack(alignment: .leading, spacing: 4) {
                            HStack {
                                Image(systemName: t.isGitHub ? "chevron.left.forwardslash.chevron.right" : "bolt.horizontal")
                                Text(t.name).font(.headline)
                                if !t.isEnabled { Text("paused").font(.caption).foregroundStyle(.secondary) }
                            }
                            Text("\(model.chat(t.chatId)?.info.title ?? "Chat") · \(t.fired) fired\((t.recent ?? 0) > 0 ? ", \(t.recent ?? 0) today" : "")")
                                .font(.caption).foregroundStyle(.secondary)
                        }
                    }
                }
                Button { creatingTrigger = true } label: { Label("New trigger", systemImage: "plus") }.disabled(model.chats.isEmpty)
            } header: {
                Text("Triggers")
            } footer: {
                Text("A trigger is a webhook URL: when another service calls it (GitHub, monitoring, a form), the chat's bots start working on the event.")
            }
        }
        .overlay { if loading && routines.isEmpty && triggers.isEmpty { ProgressView() } }
        .navigationTitle("Automations")
        .toolbar {
            ToolbarItem(placement: .confirmationAction) { Button("Done") { dismiss() } }
        }
        .task { await load() }
        .refreshable { await load() }
        .sheet(isPresented: $creating, onDismiss: { Task { await load() } }) {
            NavigationStack { NewRoutineView() }
        }
        .sheet(isPresented: $creatingTrigger, onDismiss: { Task { await load() } }) {
            NavigationStack { NewTriggerView() }
        }
    }

    private func when(_ r: RoutineRow) -> String {
        if let at = r.runAt { return "Once, \(Self.time(at))" }
        let next = r.upcoming?.first.map { ", next \(Self.time($0))" } ?? ""
        return "\(RoutineSchedule.describe(r.cron)) (\(r.timezone))\(next)"
    }

    static func time(_ iso: String) -> String {
        let f = ISO8601DateFormatter()
        f.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        guard let d = f.date(from: iso) ?? ISO8601DateFormatter().date(from: iso) else { return iso }
        return d.formatted(date: Calendar.current.isDateInToday(d) ? .omitted : .abbreviated, time: .shortened)
    }

    private func load() async {
        guard let client = model.client else { return }
        do {
            routines = try await client.routines()
            triggers = try await client.triggers()
            for r in routines where r.createdBy == "heartbeat" {
                heartbeats[r.chatId] = try? await client.heartbeat(chatId: r.chatId)
            }
        } catch { model.show(error) }
        loading = false
    }
    private func setPaused(_ r: RoutineRow, _ paused: Bool) async {
        do { try await model.client?.setRoutine(id: r.id, paused: paused); await load() } catch { model.show(error) }
    }
    private func runNow(_ r: RoutineRow) async {
        do { try await model.client?.runRoutine(id: r.id); model.banner = "Started \(r.name). Results arrive in the chat." } catch { model.show(error) }
    }
    private func delete(_ r: RoutineRow) async {
        do { try await model.client?.deleteRoutine(id: r.id); await load() } catch { model.show(error) }
    }
}

/// One chat's heartbeat: how often, when, and the checklist the bots work through.
struct HeartbeatView: View {
    let chatId: String
    var onSave: (Heartbeat) -> Void = { _ in }
    @Environment(AppModel.self) private var model
    @State private var every = HeartbeatEvery.off
    @State private var limitHours = true
    @State private var start = 8
    @State private var end = 22
    @State private var checklist = ""
    @State private var lastLine: String?
    @State private var saving = false

    var body: some View {
        Form {
            Section {
                Picker("Check in", selection: $every) {
                    ForEach(HeartbeatEvery.allCases) { e in Text(e.label).tag(e) }
                }
                if every != .off {
                    Toggle("Only during set hours", isOn: $limitHours)
                    if limitHours {
                        Picker("From", selection: $start) { ForEach(0..<24, id: \.self) { Text(String(format: "%02d:00", $0)).tag($0) } }
                        Picker("Until", selection: $end) { ForEach(0..<24, id: \.self) { Text(String(format: "%02d:00", $0)).tag($0) } }
                    }
                }
                Button("Save") { Task { await save() } }.disabled(saving)
            } footer: {
                Text(lastLine ?? "Each beat has a $0.50 budget and counts toward your spend caps. Quiet beats cost little and post nothing.")
            }
            Section {
                TextEditor(text: $checklist).frame(minHeight: 200).font(.callout.monospaced())
                Button("Save checklist") { Task { await saveChecklist() } }.disabled(saving)
            } header: {
                Text("Checklist (HEARTBEAT.md)")
            } footer: {
                Text("What the bots look at on every beat. They may update it too.")
            }
        }
        .navigationTitle(model.chat(chatId)?.info.title ?? "Heartbeat")
        .navigationBarTitleDisplayMode(.inline)
        .task { await load() }
    }

    private func load() async {
        guard let client = model.client else { return }
        do {
            let h = try await client.heartbeat(chatId: chatId)
            every = h.every
            if let a = h.activeStart, let b = h.activeEnd { start = a; end = b; limitHours = true } else if h.every != .off { limitHours = false }
            lastLine = h.lastLine
            checklist = try await client.heartbeatChecklist(chatId: chatId)
        } catch { model.show(error) }
    }
    private func save() async {
        guard let client = model.client, let chat = model.chat(chatId) else { return }
        saving = true
        defer { saving = false }
        let h = Heartbeat(every: every, activeStart: limitHours ? start : nil, activeEnd: limitHours ? end : nil, botId: chat.info.isGroup ? nil : chat.info.botIds.first)
        do {
            let saved = try await client.setHeartbeat(chatId: chatId, h)
            onSave(saved)
            Haptics.success()
            model.banner = every == .off ? "Heartbeat off" : "Heartbeat on: \(saved.summary)"
        } catch { model.show(error) }
    }
    private func saveChecklist() async {
        saving = true
        defer { saving = false }
        do { try await model.client?.setHeartbeatChecklist(chatId: chatId, content: checklist); Haptics.success() } catch { model.show(error) }
    }
}

/// Create a webhook trigger. The secret is shown once.
struct NewTriggerView: View {
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    @State private var chatId = ""
    @State private var name = ""
    @State private var github = false
    @State private var prompt = ""
    @State private var events = ""
    @State private var created: TriggerCreated?
    @State private var saving = false

    var body: some View {
        Form {
            if let created {
                TriggerSecretSection(trigger: created.trigger, secret: created.secret)
            } else {
                Section("Team") {
                    Picker("Chat", selection: $chatId) { ForEach(model.sortedChats) { c in Text(c.info.title).tag(c.id) } }
                }
                Section {
                    TextField("Name, e.g. Production alerts", text: $name)
                    TextField("What to do with each event", text: $prompt, axis: .vertical).lineLimit(3...8)
                }
                Section {
                    Toggle("From GitHub", isOn: $github)
                    if github {
                        TextField("Events, e.g. pull_request.closed, workflow_run", text: $events)
                            .textInputAutocapitalization(.never).autocorrectionDisabled()
                    }
                } footer: {
                    Text(github ? "Leave events empty to accept all. GitHub signs each delivery with the secret." : "Callers send the secret in an X-Forge-Key header (or ?key= if they can't set headers).")
                }
            }
        }
        .navigationTitle(created == nil ? "New trigger" : "Trigger ready")
        .navigationBarTitleDisplayMode(.inline)
        .onAppear { if chatId.isEmpty { chatId = model.sortedChats.first?.id ?? "" } }
        .toolbar {
            if created == nil {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Create") { Task { await create() } }.disabled(saving || chatId.isEmpty || name.isEmpty || prompt.isEmpty)
                }
            } else {
                ToolbarItem(placement: .confirmationAction) { Button("Done") { dismiss() } }
            }
        }
    }

    private func create() async {
        guard let client = model.client, let chat = model.chat(chatId) else { return }
        saving = true
        defer { saving = false }
        let t = NewTrigger(chatId: chatId, botId: chat.info.isGroup ? nil : chat.info.botIds.first, name: name, kind: github ? "github" : "generic", prompt: prompt, events: github ? NewTrigger.parseEvents(events) : nil)
        do { created = try await client.createTrigger(t); Haptics.success() } catch { model.show(error) }
    }
}

/// The URL and secret, with how to use them. Shown once, after creating or rotating.
struct TriggerSecretSection: View {
    let trigger: TriggerRow
    let secret: String

    var body: some View {
        Section {
            copyRow("URL", trigger.url)
            copyRow("Secret", secret)
        } header: {
            Text("Copy these now")
        } footer: {
            if trigger.isGitHub {
                Text("In the repository: Settings → Webhooks → Add webhook. Payload URL: the URL above; Content type: application/json; Secret: the secret above. The secret isn't shown again.")
            } else {
                Text("Send a POST with a JSON body to the URL, with the header X-Forge-Key: <secret>. The secret isn't shown again.")
            }
        }
    }

    private func copyRow(_ label: String, _ value: String) -> some View {
        Button {
            UIPasteboard.general.string = value
            Haptics.success()
        } label: {
            VStack(alignment: .leading, spacing: 2) {
                Text(label).font(.caption).foregroundStyle(.secondary)
                HStack {
                    Text(value).font(.callout.monospaced()).lineLimit(2).truncationMode(.middle).foregroundStyle(.primary)
                    Spacer()
                    Image(systemName: "doc.on.doc")
                }
            }
        }
    }
}

struct TriggerDetailView: View {
    @State var trigger: TriggerRow
    var onChange: () -> Void = {}
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    @State private var events: [TriggerEventRow] = []
    @State private var newSecret: String?
    @State private var confirmDelete = false

    var body: some View {
        Form {
            if let newSecret { TriggerSecretSection(trigger: trigger, secret: newSecret) }
            Section {
                Toggle("Enabled", isOn: Binding(get: { trigger.isEnabled }, set: { on in Task { await setEnabled(on) } }))
                LabeledContent("Chat", value: model.chat(trigger.chatId)?.info.title ?? "Chat")
                LabeledContent("Kind", value: trigger.isGitHub ? "GitHub" : "Webhook")
                if let ev = trigger.events, !ev.isEmpty { LabeledContent("Events", value: ev.joined(separator: ", ")) }
                Text(trigger.prompt).font(.callout)
                Button { UIPasteboard.general.string = trigger.url; Haptics.success() } label: { Label("Copy URL", systemImage: "link") }
            }
            Section {
                Button { Task { await test() } } label: { Label("Send test event", systemImage: "paperplane") }
                Button { Task { await rotate() } } label: { Label("New secret", systemImage: "key") }
                Button("Delete trigger", role: .destructive) { confirmDelete = true }
            }
            Section("Recent events") {
                if events.isEmpty { Text("None yet").foregroundStyle(.secondary) }
                ForEach(events) { e in
                    VStack(alignment: .leading, spacing: 2) {
                        HStack {
                            Text(e.event ?? "event").font(.callout.weight(.medium))
                            Spacer()
                            Text(e.status).font(.caption).foregroundStyle(e.status == "started" ? Color.green : .secondary)
                        }
                        Text(RoutinesView.time(e.at)).font(.caption2).foregroundStyle(.secondary)
                        if let s = e.summary, !s.isEmpty { Text(s).font(.caption).lineLimit(3) }
                    }
                }
            }
        }
        .navigationTitle(trigger.name)
        .navigationBarTitleDisplayMode(.inline)
        .task { await loadEvents() }
        .refreshable { await loadEvents() }
        .confirmationDialog("Delete \(trigger.name)? Calls to its URL will stop working.", isPresented: $confirmDelete, titleVisibility: .visible) {
            Button("Delete", role: .destructive) { Task { await delete() } }
        }
    }

    private func loadEvents() async {
        do { events = try await model.client?.triggerEvents(id: trigger.id) ?? [] } catch { model.show(error) }
    }
    private func setEnabled(_ on: Bool) async {
        do { if let t = try await model.client?.setTrigger(id: trigger.id, enabled: on) { trigger = t; onChange() } } catch { model.show(error) }
    }
    private func test() async {
        do {
            _ = try await model.client?.testTrigger(id: trigger.id)
            model.banner = "Test event sent. The run's results arrive in the chat."
            await loadEvents()
        } catch { model.show(error) }
    }
    private func rotate() async {
        do { newSecret = try await model.client?.rotateTrigger(id: trigger.id) } catch { model.show(error) }
    }
    private func delete() async {
        do { try await model.client?.deleteTrigger(id: trigger.id); onChange(); dismiss() } catch { model.show(error) }
    }
}

enum RoutineSchedule: String, CaseIterable, Identifiable {
    case weekdayMorning, everyMorning, mondayMorning, hourly, custom
    var id: String { rawValue }

    var label: String {
        switch self {
        case .weekdayMorning: return "Weekdays at 9:00"
        case .everyMorning: return "Every day at 9:00"
        case .mondayMorning: return "Mondays at 9:00"
        case .hourly: return "Every hour"
        case .custom: return "Custom (cron)"
        }
    }

    var cron: String {
        switch self {
        case .weekdayMorning: return "0 9 * * 1-5"
        case .everyMorning: return "0 9 * * *"
        case .mondayMorning: return "0 9 * * 1"
        case .hourly: return "0 * * * *"
        case .custom: return ""
        }
    }

    static func describe(_ cron: String) -> String {
        allCases.first { $0.cron == cron }?.label ?? cron
    }
}

struct NewRoutineView: View {
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    @State private var chatId = ""
    @State private var name = ""
    @State private var schedule = RoutineSchedule.weekdayMorning
    @State private var customCron = "0 9 * * *"
    @State private var prompt = ""
    @State private var saving = false

    var body: some View {
        Form {
            Section("Team") {
                Picker("Chat", selection: $chatId) {
                    ForEach(model.sortedChats) { c in Text(c.info.title).tag(c.id) }
                }
            }
            Section("What") {
                TextField("Name, e.g. Morning standup", text: $name)
                TextField("Instructions for each run", text: $prompt, axis: .vertical).lineLimit(3...8)
            }
            Section {
                Picker("When", selection: $schedule) {
                    ForEach(RoutineSchedule.allCases) { s in Text(s.label).tag(s) }
                }
                if schedule == .custom {
                    TextField("minute hour day month weekday", text: $customCron)
                        .font(.body.monospaced()).textInputAutocapitalization(.never).autocorrectionDisabled()
                }
            } footer: {
                Text("Runs in your time zone (\(TimeZone.current.identifier)). Each run has a spending cap set on your backend.")
            }
        }
        .navigationTitle("New schedule")
        .navigationBarTitleDisplayMode(.inline)
        .onAppear { if chatId.isEmpty { chatId = model.sortedChats.first?.id ?? "" } }
        .toolbar {
            ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
            ToolbarItem(placement: .confirmationAction) {
                Button("Create") { Task { await create() } }
                    .disabled(saving || chatId.isEmpty || name.isEmpty || prompt.isEmpty)
            }
        }
    }

    private func create() async {
        guard let client = model.client, let chat = model.chat(chatId) else { return }
        saving = true
        defer { saving = false }
        let cron = schedule == .custom ? customCron.trimmingCharacters(in: .whitespaces) : schedule.cron
        do {
            let botId = chat.info.isGroup ? nil : chat.info.botIds.first
            _ = try await client.createRoutine(chatId: chatId, botId: botId, name: name, cron: cron, timezone: TimeZone.current.identifier, prompt: prompt)
            Haptics.success()
            dismiss()
        } catch { model.show(error) }
    }
}
