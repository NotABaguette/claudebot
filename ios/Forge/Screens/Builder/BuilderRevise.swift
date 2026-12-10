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
    @State private var text = ""
    private var store: ArchitectStore { ArchitectStore.shared }

    var body: some View {
        Section {
            Text("Say what to change in your own words. The architect keeps what you've edited, changes what has to change with it, and tells you what it traded.")
                .font(.footnote)
                .foregroundStyle(.secondary)
            if thinking {
                HStack {
                    BuilderThinking(since: since)
                    Spacer(minLength: 8)
                    Button("Cancel") { store.cancel(key) }
                        .buttonStyle(.borderless)
                }
            } else {
                BuilderChips(items: BuilderCopy.nudges) { send($0) }
                TextField("e.g. I don't need a separate writer; have the researcher write it up. And check prices against two sources.",
                          text: $text.architectMax(3000), axis: .vertical)
                    .lineLimit(2...8)
                    .accessibilityLabel("What to change")
                Button {
                    send(text)
                } label: {
                    Label("Revise", systemImage: "wand.and.stars").fontWeight(.semibold)
                }
                .disabled(text.trimmed.isEmpty)
            }
        } header: {
            BuilderHeader("Not quite right?", icon: "arrow.counterclockwise")
        }
    }

    private func send(_ message: String) {
        let m = message.trimmed
        guard !m.isEmpty, !store.session(key).thinking else { return }
        text = ""
        store.ask(key, app: app, chatId: chatId, said: .message(m))
    }
}

/// Short answers to tap, wrapping onto as many lines as they need.
struct BuilderChips: View {
    let items: [String]
    let action: (String) -> Void

    var body: some View {
        FlowLayout(spacing: 8) {
            ForEach(items, id: \.self) { item in
                Button(item) { action(item) }
                    .buttonStyle(.bordered)
                    .controlSize(.small)
            }
        }
        .padding(.vertical, 4)
    }
}
