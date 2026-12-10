import SwiftUI
import ForgeCore

/// Step 4: asking for a change in your own words. The architect keeps what you've edited, changes what has to change
/// with it, and says in its note what changed and what it traded.
struct BuilderReviseSection: View {
    let key: String
    let chatId: String?
    let thinking: Bool
    let since: Date?

    @Environment(AppModel.self) private var app
    @Environment(\.accessibilityReduceMotion) private var reduce
    @State private var text = ""
    @State private var sent = 0
    @FocusState private var focused: Bool
    private var store: ArchitectStore { ArchitectStore.shared }

    private var canSend: Bool { !text.trimmed.isEmpty }

    var body: some View {
        Section {
            if thinking {
                HStack(spacing: Space.m) {
                    BuilderThinking(since: since)
                    Spacer(minLength: Space.s)
                    Button("Cancel") { withMotion(Motion.smooth) { store.cancel(key) } }
                        .buttonStyle(.borderless)
                        .tint(Color.emberText)
                        .frame(minHeight: 44)
                }
            } else {
                BuilderChips(items: BuilderCopy.nudges) { send($0) }
                field
            }
        } header: {
            BuilderHeader("Not quite right?")
        } footer: {
            Text("Say what to change in your own words. The architect keeps what you've edited and tells you what it traded.")
        }
        .sensoryFeedback(.selection, trigger: sent)
    }

    /// The composer idiom: what to change, with a send button inside the field's trailing edge.
    private var field: some View {
        HStack(alignment: .bottom, spacing: Space.s) {
            TextField("e.g. I don't need a separate writer; have the researcher write it up. And check prices against two sources.",
                      text: $text.architectMax(3000), axis: .vertical)
                .lineLimit(2...8)
                .focused($focused)
                .accessibilityLabel("What to change")
            Button {
                send(text)
            } label: {
                Image(systemName: "arrow.up.circle.fill")
                    .font(.title2)
                    .foregroundStyle(canSend ? Color.ember : Color(.tertiaryLabel))
                    .hitTarget()
            }
            .buttonStyle(.borderless)
            .disabled(!canSend)
            .scaleEffect(canSend || reduce ? 1 : 0.9)
            .motion(Motion.snappy, value: canSend)
            .accessibilityLabel("Ask for this change")
        }
    }

    private func send(_ message: String) {
        let m = message.trimmed
        guard !m.isEmpty, !store.session(key).thinking else { return }
        text = ""
        focused = false
        sent += 1
        withMotion(Motion.smooth) {
            store.ask(key, app: app, chatId: chatId, said: .message(m))
        }
    }
}

/// Short answers to tap, wrapping onto as many lines as they need.
struct BuilderChips: View {
    let items: [String]
    let action: (String) -> Void

    var body: some View {
        FlowLayout(spacing: Space.s) {
            ForEach(items, id: \.self) { item in
                Button(item) { action(item) }
                    .chipButton()
            }
        }
        .padding(.vertical, Space.xs)
    }
}
