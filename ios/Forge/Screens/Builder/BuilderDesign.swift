import SwiftUI
import ForgeCore

/// Step 3: the design, layout first, then who is on it, the working agreement, what runs without you, the first
/// message, and asking for a change. Every edit goes into the session's draft, which is what gets created.
struct BuilderDesignForm: View {
    let key: String
    let chatId: String?
    let design: ArchitectDesign

    @State private var editing: String?
    @State private var charterEditing = false
    private var store: ArchitectStore { ArchitectStore.shared }

    var body: some View {
        let s = store.session(key)
        Form {
            BuilderDesignHeader(key: key, design: design, note: s.step?.note ?? "")
            BuilderLayoutSections(key: key, chatId: chatId, layout: design.layout, design: design, thinking: s.thinking)
            BuilderLineup(key: key, design: design, editing: $editing)
            BuilderCharterSection(key: key, charter: design.charter, editing: $charterEditing)
            if design.hasExtras {
                BuilderExtrasSection(key: key, design: design)
            }
            BuilderKickoffSection(key: key, kickoff: s.kickoff)
            BuilderReviseSection(key: key, chatId: chatId, thinking: s.thinking, since: s.since)
        }
        .scrollDismissesKeyboard(.interactively)
        // a revised design lands, or a member comes or goes: the rows move into place (never on typing)
        .motion(Motion.smooth, value: s.thinking)
        .motion(Motion.smooth, value: design.members.map(\.key))
        .sheet(item: editingMember) { ref in
            BuilderMemberEditor(key: key, memberKey: ref.key)
        }
    }

    /// The member being edited, while it is still on the team.
    private var editingMember: Binding<BuilderMemberRef?> {
        Binding(get: {
            guard let k = editing, design.members.contains(where: { $0.key == k }) else { return nil }
            return BuilderMemberRef(key: k)
        }, set: { editing = $0?.key })
    }
}

/// Which member's editor is open.
struct BuilderMemberRef: Identifiable, Hashable {
    let key: String
    var id: String { key }
}

/// A section title in sentence case (no icon, no buttons: the one header style).
struct BuilderHeader: View {
    let title: String

    init(_ title: String) { self.title = title }

    var body: some View {
        Text(title).textCase(nil)
    }
}

// MARK: - Name, summary, goal and the architect's note

private struct BuilderDesignHeader: View {
    let key: String
    let design: ArchitectDesign
    let note: String
    private var store: ArchitectStore { ArchitectStore.shared }

    var body: some View {
        Section {
            BuilderSummaryCard(design: design)
            TextField("Team name", text: store.design(key, \.title, "").architectMax(60))
                .font(.title2.bold())
                .accessibilityLabel("Team name")
            if !design.summary.isEmpty {
                Text(design.summary).foregroundStyle(.secondary)
            }
            Label {
                TextField("Team goal (every bot sees it)", text: store.design(key, \.goal, "").architectMax(1000), axis: .vertical)
                    .accessibilityLabel("Team goal")
            } icon: {
                Image(systemName: "target").foregroundStyle(Color.ember)
            }
        }
        if !note.isEmpty {
            Section {
                Label {
                    Text(note)
                } icon: {
                    Image(systemName: "sparkles").foregroundStyle(Color.ember)
                }
            }
        }
    }
}

/// The design at a glance, at the top: who's on it, the shape and what it costs to run. It settles into place the
/// first time the design shows.
private struct BuilderSummaryCard: View {
    let design: ArchitectDesign
    @Environment(\.accessibilityReduceMotion) private var reduce
    @Environment(\.dynamicTypeSize) private var type
    @State private var shown = false

    private var layout: TeamLayout { design.layout }

    private var costTone: Tone {
        switch layout.cost {
        case "light": .ok
        case "heavy": .warn
        default: .neutral
        }
    }

    var body: some View {
        let stack = type.isAccessibilitySize ? AnyLayout(VStackLayout(alignment: .leading, spacing: Space.s))
                                             : AnyLayout(HStackLayout(alignment: .center, spacing: Space.m))
        stack {
            BuilderMemberStack(members: design.members)
                .scaleEffect(shown || reduce ? 1 : 0.85)
            VStack(alignment: .leading, spacing: Space.xxs) {
                Text(layout.shapeName.isEmpty ? "Your team" : layout.shapeName)
                    .font(.headline)
                    .fixedSize(horizontal: false, vertical: true)
                Text(lineup)
                    .font(.footnote)
                    .foregroundStyle(.secondary)
                    .contentTransition(.numericText(value: Double(design.members.count)))
            }
            if !type.isAccessibilitySize { Spacer(minLength: 0) }
            if !ArchitectText.cost(layout.cost).isEmpty {
                Pill(ArchitectText.cost(layout.cost), tone: costTone)
            }
        }
        .opacity(shown ? 1 : 0)
        .offset(y: shown || reduce ? 0 : 6)
        .padding(.vertical, Space.xs)
        .accessibilityElement(children: .combine)
        .onAppear { withMotion(Motion.lively) { shown = true } }
    }

    private var lineup: String {
        let n = design.members.count
        let yours = design.reused
        return "\(n) bot\(n == 1 ? "" : "s") · \(yours) yours, \(n - yours) new"
    }
}

/// The members' avatars, overlapping (the design's members are not bots yet, so not `AvatarStack`).
private struct BuilderMemberStack: View {
    let members: [ArchitectMember]
    @ScaledMetric(relativeTo: .body) private var scale: CGFloat = 1

    var body: some View {
        let side = Avatar.Size.md.side * min(scale, 1.35)
        HStack(spacing: -side * 0.35) {
            ForEach(members.prefix(4)) { m in
                Avatar(id: m.avatarId, emoji: m.emoji, size: .md)
                    .padding(1.5)
                    .background(.background, in: RoundedRectangle.forge(side * 0.3 + 1.5))
                    .transition(.scale.combined(with: .opacity))
            }
        }
        .accessibilityHidden(true)
    }
}

// MARK: - The layout

private struct BuilderLayoutSections: View {
    let key: String
    let chatId: String?
    let layout: TeamLayout
    let design: ArchitectDesign
    let thinking: Bool

    @Environment(AppModel.self) private var app
    private var store: ArchitectStore { ArchitectStore.shared }

    var body: some View {
        Section {
            overview
        } header: {
            BuilderHeader("The layout")
        }
        if !layout.flow.isEmpty { flow }
        checks
        state
        if !layout.risks.isEmpty { risks }
        if !layout.alternatives.isEmpty { alternatives }
    }

    private var overview: some View {
        VStack(alignment: .leading, spacing: Space.s) {
            if !layout.why.isEmpty {
                Text(layout.why)
            }
            if !layout.costWhy.isEmpty {
                Text("Cost: \(layout.costWhy)").font(.footnote).foregroundStyle(.secondary)
            }
            if layout.why.isEmpty && layout.costWhy.isEmpty {
                Text(layout.shapeName).font(.subheadline.weight(.semibold))
            }
        }
        .padding(.vertical, Space.xs)
    }

    private var flow: some View {
        Section {
            ForEach(Array(layout.flow.enumerated()), id: \.offset) { i, step in
                BuilderFlowRow(n: i + 1, step: step, member: design.member(named: step.who))
            }
        } header: {
            BuilderHeader("How one piece of work moves")
        }
    }

    private var checks: some View {
        Section {
            if layout.checks.isEmpty {
                Text("No separate checker: nothing here is costly enough to get wrong to pay for a second pass.")
                    .font(.footnote).foregroundStyle(.secondary)
            } else {
                ForEach(Array(layout.checks.enumerated()), id: \.offset) { _, c in
                    BuilderFact(title: c.what, detail: checkDetail(c))
                }
            }
        } header: {
            BuilderHeader("Where it's checked")
        }
    }

    private func checkDetail(_ c: TeamLayout.Check) -> String {
        (c.by.isEmpty ? "" : "by \(c.by)") + (!c.by.isEmpty && !c.when.isEmpty ? ", " : "") + c.when
    }

    private var state: some View {
        Section {
            if layout.state.isEmpty {
                Text("Nothing beyond the working agreement.").font(.footnote).foregroundStyle(.secondary)
            } else {
                ForEach(Array(layout.state.enumerated()), id: \.offset) { _, f in
                    BuilderFact(title: f.path, detail: f.purpose, extra: (f.owner ?? "").isEmpty ? "" : "Kept by \(f.owner ?? "")", mono: true)
                }
            }
        } header: {
            BuilderHeader("What the team writes down")
        }
    }

    private var risks: some View {
        Section {
            DisclosureGroup {
                ForEach(Array(layout.risks.enumerated()), id: \.offset) { _, r in
                    BuilderFact(title: r.risk, detail: r.guard_)
                }
            } label: {
                Text("What could go wrong (\(layout.risks.count))")
            }
        }
    }

    private var alternatives: some View {
        Section {
            DisclosureGroup {
                ForEach(Array(layout.alternatives.enumerated()), id: \.offset) { _, a in
                    VStack(alignment: .leading, spacing: Space.s) {
                        BuilderFact(title: a.option, detail: a.tradeoff)
                        Button {
                            withMotion(Motion.smooth) {
                                store.ask(key, app: app, chatId: chatId, said: .message("Use this layout instead: \(a.option)"))
                            }
                        } label: {
                            Label("Try this instead", systemImage: "shuffle")
                        }
                        .chipButton()
                        .disabled(thinking)
                    }
                    .padding(.vertical, Space.xxs)
                }
            } label: {
                Text("Other layouts I weighed (\(layout.alternatives.count))")
            }
        }
    }
}

/// One step of how a piece of work moves: who (with its avatar when it is a member), what it does, what it hands on.
private struct BuilderFlowRow: View {
    let n: Int
    let step: TeamLayout.Step
    let member: ArchitectMember?

    var body: some View {
        HStack(alignment: .top, spacing: 12) {
            Text("\(n)")
                .font(.caption.bold())
                .foregroundStyle(Color.emberText)
                .frame(width: 24, height: 24)
                .background(Color.emberSoft, in: Circle())
            VStack(alignment: .leading, spacing: 3) {
                HStack(spacing: 6) {
                    if let member {
                        Avatar(id: member.avatarId, emoji: member.emoji, size: .xs)
                    }
                    Text(step.who.isEmpty ? "The team" : step.who).font(.subheadline.weight(.semibold))
                }
                Text(step.does)
                if !step.then.isEmpty {
                    Text("→ \(step.then)").font(.footnote).foregroundStyle(.secondary)
                }
            }
        }
        .padding(.vertical, 2)
    }
}

/// A fact of the layout: a bold line, then what it means.
private struct BuilderFact: View {
    let title: String
    var detail: String = ""
    var extra: String = ""
    var mono = false

    var body: some View {
        VStack(alignment: .leading, spacing: 3) {
            Text(title).font(mono ? .subheadline.monospaced().weight(.semibold) : .subheadline.weight(.semibold))
            if !detail.isEmpty {
                Text(detail).font(.subheadline).foregroundStyle(.secondary)
            }
            if !extra.isEmpty {
                Text(extra).font(.caption).foregroundStyle(.secondary)
            }
        }
        .padding(.vertical, 2)
    }
}

// MARK: - Who's on it

private struct BuilderLineup: View {
    let key: String
    let design: ArchitectDesign
    @Binding var editing: String?

    @Environment(AppModel.self) private var app
    private var store: ArchitectStore { ArchitectStore.shared }

    var body: some View {
        Section {
            ForEach(design.members) { m in
                Button {
                    editing = m.key
                } label: {
                    BuilderMemberRow(member: m)
                }
                .swipeActions(edge: .leading, allowsFullSwipe: true) {
                    if !m.lead && design.members.count > 1 {
                        Button { makeLead(m.key) } label: { Label("Make lead", systemImage: "crown.fill") }
                            .tint(Color.emberFill)
                    }
                }
                .swipeActions(edge: .trailing, allowsFullSwipe: true) {
                    Button(role: .destructive) { remove(m.key) } label: { Label("Remove", systemImage: "xmark") }
                }
                .contextMenu {
                    Button { editing = m.key } label: { Label("Edit", systemImage: "pencil") }
                    if !m.lead && design.members.count > 1 {
                        Button { makeLead(m.key) } label: { Label("Make lead", systemImage: "crown") }
                    }
                    Button(role: .destructive) { remove(m.key) } label: { Label("Remove \(m.name.isEmpty ? "this bot" : m.name)", systemImage: "xmark") }
                }
            }
            if design.members.isEmpty {
                Text("The team is empty. Add a bot, or ask for a change below.").foregroundStyle(.secondary)
            }
            if design.canAddMember {
                addMenu
            }
        } header: {
            BuilderHeader("Who's on it")
        }
    }

    private var addMenu: some View {
        let available = design.available(from: app.bots)
        return Menu {
            Button {
                addNew()
            } label: {
                Label("A new bot", systemImage: "plus")
            }
            if !available.isEmpty {
                Divider()
                ForEach(available) { b in
                    Button {
                        withMotion(Motion.smooth) { store.patch(key) { s in s.design?.addExisting(b) } }
                    } label: {
                        Text(verbatim: "\(b.emoji) \(b.name)")
                    }
                }
            }
        } label: {
            Label("Add a bot", systemImage: "person.badge.plus")
        }
    }

    private func addNew() {
        var added: String?
        withMotion(Motion.smooth) { store.patch(key) { s in added = s.design?.addNewMember() } }
        editing = added
    }

    private func makeLead(_ memberKey: String) {
        withMotion(Motion.snappy) { store.patch(key) { s in s.design?.makeLead(memberKey) } }
    }

    private func remove(_ memberKey: String) {
        withMotion(Motion.smooth) { store.patch(key) { s in s.design?.removeMember(memberKey) } }
        if editing == memberKey { editing = nil }
    }
}

/// A member's card: avatar, name, Lead / Yours or New / Changed, role, what it holds and why it is there.
private struct BuilderMemberRow: View {
    let member: ArchitectMember

    var body: some View {
        HStack(alignment: .top, spacing: 12) {
            Avatar(id: member.avatarId, emoji: member.emoji, size: .lg)
            VStack(alignment: .leading, spacing: 5) {
                Text(member.name.isEmpty ? "Unnamed bot" : member.name).font(.headline)
                tags
                if member.role.isEmpty {
                    Text("Add a role").font(.subheadline).foregroundStyle(.secondary)
                } else {
                    Text(member.role).font(.subheadline)
                }
                if !member.owns.isEmpty {
                    (Text("Holds ").bold() + Text(member.owns)).font(.footnote)
                }
                if !member.why.isEmpty {
                    Text(member.why).font(.footnote).foregroundStyle(.secondary)
                }
            }
            Spacer(minLength: 0)
        }
        .foregroundStyle(.primary)
        .padding(.vertical, 4)
        .contentShape(Rectangle())
        .accessibilityElement(children: .combine)
        .accessibilityHint("Edit")
    }

    private var tags: some View {
        HStack(spacing: 4) {
            if member.lead {
                Pill("Lead", icon: "crown.fill", tone: .ember)
            }
            if member.isExisting {
                Pill("Yours")
            } else {
                Pill("New", tone: .ok)
            }
            if member.isChanged {
                Pill("Changed", tone: .warn)
            }
        }
    }
}

// MARK: - The working agreement

private struct BuilderCharterSection: View {
    let key: String
    let charter: String
    @Binding var editing: Bool
    private var store: ArchitectStore { ArchitectStore.shared }

    var body: some View {
        Section {
            explanation
            if editing {
                TextField("Working agreement", text: store.design(key, \.charter, "").architectMax(3000), axis: .vertical)
                    .lineLimit(8...40)
                    .accessibilityLabel("Working agreement")
            } else if !charter.trimmed.isEmpty {
                MarkdownText(text: charter)
            } else {
                Text("None yet.").font(.footnote).foregroundStyle(.secondary)
            }
            Button {
                withMotion(Motion.smooth) { editing.toggle() }
            } label: {
                Label(editing ? "Done editing" : "Edit the agreement", systemImage: editing ? "checkmark.circle" : "pencil")
            }
            .tint(Color.emberText)
        } header: {
            BuilderHeader("The working agreement")
        }
    }

    private var explanation: some View {
        (Text("Every bot on the team reads this at the start of every reply. It is saved as ")
            + Text("charter.md").font(.footnote.monospaced())
            + Text(" in the team's shared memory, where you and the team can change it later."))
            .font(.footnote)
            .foregroundStyle(.secondary)
    }
}

// MARK: - Runs without you

private struct BuilderExtrasSection: View {
    let key: String
    let design: ArchitectDesign
    private var store: ArchitectStore { ArchitectStore.shared }

    var body: some View {
        Section {
            if let metric = design.metric {
                Toggle(isOn: store.binding(key, \.enable.metric)) {
                    BuilderExtraLabel(icon: "target", title: "Track a goal: \(metric.name)", detail: ArchitectText.metricDetail(metric))
                }
            }
            ForEach(Array(design.layout.schedules.enumerated()), id: \.offset) { i, schedule in
                Toggle(isOn: scheduleOn(i)) {
                    BuilderExtraLabel(icon: "calendar.badge.clock", title: schedule.title,
                                      suffix: " · \(ArchitectText.cronInWords(schedule.cron))", detail: schedule.task)
                }
            }
            if design.layout.heartbeat != "off" {
                Toggle(isOn: store.binding(key, \.enable.heartbeat)) {
                    BuilderExtraLabel(icon: "waveform.path.ecg", title: "Check in \(ArchitectText.heartbeat(design.layout.heartbeat))",
                                      detail: design.layout.heartbeatWhy.isEmpty ? "The Lead looks at its checklist and acts only if something needs doing." : design.layout.heartbeatWhy)
                }
            }
        } header: {
            BuilderHeader("Runs without you")
        } footer: {
            Text("Each one spends from your model budget every time it runs, so they stay off until you turn them on. Change them later in the team's Goals and Automations.")
        }
    }

    private func scheduleOn(_ i: Int) -> Binding<Bool> {
        Binding(get: { store.session(key).enable.has(schedule: i) },
                set: { on in
                    store.patch(key) { s in
                        if s.enable.has(schedule: i) != on { s.enable.toggle(schedule: i) }
                    }
                })
    }
}

private struct BuilderExtraLabel: View {
    let icon: String
    let title: String
    var suffix: String = ""
    let detail: String

    var body: some View {
        Label {
            VStack(alignment: .leading, spacing: 2) {
                Text(title).fontWeight(.semibold) + Text(suffix).foregroundStyle(.secondary)
                Text(detail).font(.footnote).foregroundStyle(.secondary)
            }
        } icon: {
            Image(systemName: icon).foregroundStyle(Color.ember)
        }
    }
}

// MARK: - The first message

private struct BuilderKickoffSection: View {
    let key: String
    let kickoff: Bool
    private var store: ArchitectStore { ArchitectStore.shared }

    var body: some View {
        Section {
            Toggle("Send a first message to get them started", isOn: store.binding(key, \.kickoff).animation(Motion.smooth))
                .fontWeight(.medium)
                .tint(Color.ember)
            if kickoff {
                TextField("First message", text: store.design(key, \.kickoff, ""), axis: .vertical)
                    .lineLimit(3...10)
                    .accessibilityLabel("First message")
            }
        }
    }
}
