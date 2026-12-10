import SwiftUI
import ForgeCore

/// Editing one member of the design: make it lead, take it off, and for a new bot everything about it. One of your
/// bots joins as it is, or with the settings the architect would change, which you can keep or drop.
struct BuilderMemberEditor: View {
    let key: String
    let memberKey: String

    @Environment(AppModel.self) private var app
    @Environment(\.dismiss) private var dismiss
    @FocusState private var nameFocused: Bool
    private var store: ArchitectStore { ArchitectStore.shared }

    private var design: ArchitectDesign? { store.session(key).design }
    private var member: ArchitectMember? { design?.members.first { $0.key == memberKey } }

    var body: some View {
        NavigationStack {
            Group {
                if let m = member {
                    form(m)
                } else {
                    Color.clear
                }
            }
            .navigationTitle(title)
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("Done") { dismiss() }
                }
            }
        }
        .presentationDetents([.large])
        .presentationDragIndicator(.visible)
    }

    private var title: String {
        guard let m = member else { return "" }
        if m.isExisting { return m.name }
        return m.name.isEmpty ? "New bot" : m.name
    }

    private func form(_ m: ArchitectMember) -> some View {
        Form {
            header(m)
            if m.isExisting && !m.isChanged {
                asIs(m)
            } else if m.isExisting {
                retuned(m)
            } else {
                newBot(m)
            }
        }
        .scrollDismissesKeyboard(.interactively)
        .onAppear {
            if !m.isExisting && m.name.isEmpty { nameFocused = true }
        }
    }

    // MARK: lead and remove

    private func header(_ m: ArchitectMember) -> some View {
        let solo = (design?.members.count ?? 0) == 1
        return Section {
            HStack(spacing: 10) {
                Avatar(id: m.avatarId, emoji: m.emoji, size: .sm)
                Text(title.isEmpty ? "New bot" : title).font(.headline).accessibilityAddTraits(.isHeader)
                Spacer(minLength: 8)
                if m.lead {
                    Pill("Lead", icon: "crown.fill", tone: .ember)
                }
            }
            if !solo && !m.lead {
                Button {
                    withMotion(Motion.snappy) { store.patch(key) { s in s.design?.makeLead(memberKey) } }
                } label: {
                    Label("Make lead", systemImage: "crown")
                }
            }
            Button(role: .destructive) {
                store.patch(key) { s in s.design?.removeMember(memberKey) }
                dismiss()
            } label: {
                Label("Remove", systemImage: "trash")
            }
        }
    }

    // MARK: one of your bots, as it is

    private func asIs(_ m: ArchitectMember) -> some View {
        Section {
            Text("This is one of your bots, so it joins as it is, with its memory and skills. To change how it works, edit it in Bots.")
                .font(.footnote)
                .foregroundStyle(.secondary)
            Button {
                let id = m.existingId
                dismiss()
                app.go(.bot(id))
            } label: {
                Label("Edit it in Bots", systemImage: "arrow.up.forward.square")
            }
        }
    }

    // MARK: one of your bots, retuned by the architect

    @ViewBuilder private func retuned(_ m: ArchitectMember) -> some View {
        Section {
            Text("This is one of your bots. The architect would change its \(m.changeNames); it keeps its memory and skills.")
                .font(.footnote)
                .foregroundStyle(.secondary)
        }
        if (m.changes ?? []).contains("instructions") {
            Section {
                TextField("New instructions", text: store.member(key, memberKey, \.instructions, ""), axis: .vertical)
                    .lineLimit(6...24)
            } header: {
                Text("New instructions")
            }
        }
        Section {
            Button {
                store.patch(key) { s in
                    s.design?.updateMember(memberKey) { member in member.changes = nil }
                }
            } label: {
                Label("Keep it as it is", systemImage: "arrow.counterclockwise")
            }
        }
    }

    // MARK: a new bot

    @ViewBuilder private func newBot(_ m: ArchitectMember) -> some View {
        Section {
            LabeledContent("Emoji") {
                TextField("🤖", text: store.member(key, memberKey, \.emoji, "").architectMax(8))
                    .multilineTextAlignment(.trailing)
            }
            LabeledContent("Name") {
                TextField("Name", text: store.member(key, memberKey, \.name, "").architectMax(40))
                    .multilineTextAlignment(.trailing)
                    .focused($nameFocused)
                    .submitLabel(.done)
            }
        }
        Section {
            TextField("One line: what this bot does", text: store.member(key, memberKey, \.role, "").architectMax(200), axis: .vertical)
        } header: {
            Text("Role")
        }
        Section {
            TextField("How it works", text: store.member(key, memberKey, \.instructions, ""), axis: .vertical)
                .lineLimit(6...24)
        } header: {
            Text("How it works")
        } footer: {
            Text("Its personality and instructions, in the second person.")
        }
        Section {
            Picker("Thinking", selection: store.member(key, memberKey, \.mode, Mode.build)) {
                Text("Fast").tag(Mode.fast)
                Text("Build").tag(Mode.build)
                Text("Deep").tag(Mode.deep)
            }
            .pickerStyle(.segmented)
        } header: {
            Text("Thinking")
        }
        Section {
            Picker("Team machine", selection: store.member(key, memberKey, \.machine, CommandPolicy.askRisky)) {
                Text("Ask before risky commands").tag(CommandPolicy.askRisky)
                Text("Ask before every command").tag(CommandPolicy.askAlways)
                Text("Run freely").tag(CommandPolicy.free)
                Text("No machine access").tag(CommandPolicy.off)
            }
            Toggle("Web search", isOn: store.member(key, memberKey, \.webSearch, false))
        }
    }
}
