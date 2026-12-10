import SwiftUI
import ForgeCore

/// Step 1: what the team should get done (or, for a redesign, what should change).
struct BuilderBrief: View {
    let key: String
    let chatId: String?
    let onStart: () -> Void

    @FocusState private var focused: Bool
    private var store: ArchitectStore { ArchitectStore.shared }
    private var redesign: Bool { chatId != nil }

    var body: some View {
        let s = store.session(key)
        Form {
            Section { heading }
            Section {
                needField(s)
                if !redesign { goalField(s) }
            }
            Section {
                startButton(s)
            } footer: {
                footer(s)
            }
            if !s.error.isEmpty {
                Section { Text(s.error).foregroundStyle(Color.bad) }
            }
            if s.thinking {
                waiting
            } else if !redesign {
                examples
            }
        }
        .onAppear {
            if s.need.isEmpty && !s.thinking { focused = true }
        }
    }

    private var heading: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(redesign ? "What should change?" : "What should your team get done?")
                .font(.title2.bold())
            Text(redesign
                 ? "Say what isn't working, or leave it empty. The architect reads how this team has actually been working (who did the work, what you corrected, what the bots reported) and redesigns the layout from that."
                 : "Describe the work in your own words. The architect designs the layout first: how the work is split, where it gets checked, what the team writes down and what runs without you. The bots follow from that.")
                .foregroundStyle(.secondary)
        }
        .padding(.vertical, 4)
    }

    private func needField(_ s: ArchitectSession) -> some View {
        TextField(redesign
                  ? "e.g. The researcher repeats work that's already done, and I want numbers checked before I see them."
                  : "e.g. I sell handmade ceramics online. I need help writing product pages, answering customer emails and planning a holiday sale.",
                  text: store.binding(key, \.need).architectMax(4000), axis: .vertical)
            .lineLimit(4...12)
            .focused($focused)
            .disabled(s.thinking)
            .accessibilityLabel(redesign ? "What should change" : "What you need")
    }

    private func goalField(_ s: ArchitectSession) -> some View {
        Label {
            TextField("Goal, if you have one: how you'll know it worked", text: store.binding(key, \.goal).architectMax(2000), axis: .vertical)
                .disabled(s.thinking)
                .accessibilityLabel("Goal")
        } icon: {
            Image(systemName: "target").foregroundStyle(Color.ember)
        }
    }

    private func ready(_ s: ArchitectSession) -> Bool {
        redesign || s.need.trimmed.utf16.count >= 8
    }

    @ViewBuilder private func startButton(_ s: ArchitectSession) -> some View {
        if s.thinking {
            Button("Cancel") { store.cancel(key) }
                .frame(maxWidth: .infinity)
        } else {
            Button(action: onStart) {
                Label(redesign ? "Redesign it" : "Design my team", systemImage: "wand.and.stars")
                    .fontWeight(.semibold)
                    .frame(maxWidth: .infinity)
            }
            .disabled(!ready(s))
            .keyboardShortcut(.return, modifiers: .command)
        }
    }

    @ViewBuilder private func footer(_ s: ArchitectSession) -> some View {
        if s.thinking {
            BuilderThinking(since: s.since)
        } else {
            Label(redesign ? "Nothing changes until you apply it." : "Nothing is created until you say so.", systemImage: "sparkles")
        }
    }

    private var waiting: some View {
        Section {
            ForEach(0..<3, id: \.self) { _ in BuilderSkeletonRow() }
        } header: {
            Text("A careful design takes a minute or two. You can look at something else in Forge meanwhile; it will be here when you come back.")
                .textCase(nil)
        }
    }

    private var examples: some View {
        Section {
            ForEach(BuilderCopy.examples, id: \.label) { x in
                Button(x.label) {
                    store.patch(key) { s in
                        s.need = x.need
                        s.goal = x.goal
                    }
                }
            }
        } header: {
            Text("Or start from an example").textCase(nil)
        }
    }
}

/// What the architect is doing while you wait, and for how long it has been at it: a new line every 9 seconds.
struct BuilderThinking: View {
    let since: Date?

    var body: some View {
        TimelineView(.periodic(from: .now, by: 1)) { context in
            let secs = since.map { max(0, Int(context.date.timeIntervalSince($0).rounded())) } ?? 0
            HStack(spacing: 8) {
                ProgressView().controlSize(.small)
                Text("\(ArchitectText.thinkingLine(seconds: secs))…")
                Text(ArchitectText.clock(seconds: secs)).foregroundStyle(.secondary).monospacedDigit()
            }
            .font(.footnote)
            .accessibilityElement(children: .combine)
        }
    }
}

/// A grey member card while the design is being made.
private struct BuilderSkeletonRow: View {
    var body: some View {
        HStack(alignment: .top, spacing: 12) {
            RoundedRectangle(cornerRadius: 14, style: .continuous)
                .fill(Color.secondary.opacity(0.15))
                .frame(width: 46, height: 46)
            VStack(alignment: .leading, spacing: 8) {
                Capsule().fill(Color.secondary.opacity(0.18)).frame(width: 110, height: 10)
                Capsule().fill(Color.secondary.opacity(0.12)).frame(maxWidth: .infinity).frame(height: 8)
                Capsule().fill(Color.secondary.opacity(0.12)).frame(width: 150, height: 8)
            }
        }
        .padding(.vertical, 6)
        .accessibilityHidden(true)
    }
}
