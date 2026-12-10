import SwiftUI
import ForgeCore

/// Step 1: what the team should get done (or, for a redesign, what should change).
struct BuilderBrief: View {
    let key: String
    let chatId: String?
    let onStart: () -> Void

    @FocusState private var focused: Field?
    @State private var picked = 0
    private var store: ArchitectStore { ArchitectStore.shared }
    private var redesign: Bool { chatId != nil }

    private enum Field: Hashable { case need, goal }

    /// The brief must say this much before the architect can work with it (a redesign may say nothing).
    private static let minimum = 8

    var body: some View {
        let s = store.session(key)
        Form {
            Section { heading }
            Section {
                needField(s)
                if !redesign { goalField(s) }
            } footer: {
                fieldFooter(s)
            }
            if !s.error.isEmpty {
                Section {
                    Label(s.error, systemImage: "exclamationmark.triangle.fill")
                        .font(.footnote)
                        .foregroundStyle(Color.bad)
                }
            }
            if s.thinking {
                waiting
            } else if !redesign {
                examples
            }
        }
        .scrollDismissesKeyboard(.interactively)
        .motion(Motion.smooth, value: s.thinking)
        .forgeBar(.bottom) { bar(s) }
        .sensoryFeedback(.selection, trigger: picked)
        .onAppear {
            if s.need.isEmpty && !s.thinking { focused = .need }
        }
    }

    private var heading: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(redesign ? "What should change?" : "What should your team get done?")
                .font(.title2.bold())
                .accessibilityAddTraits(.isHeader)
            Text(redesign
                 ? "Say what isn't working, or leave it empty. The architect reads how this team has actually been working (who did the work, what you corrected, what the bots reported) and redesigns the layout from that."
                 : "Describe the work in your own words. The architect designs the layout first: how the work is split, where it gets checked, what the team writes down and what runs without you. The bots follow from that.")
                .foregroundStyle(.secondary)
        }
        .padding(.vertical, Space.xs)
    }

    private func needField(_ s: ArchitectSession) -> some View {
        TextField(redesign
                  ? "e.g. The researcher repeats work that's already done, and I want numbers checked before I see them."
                  : "e.g. I sell handmade ceramics online. I need help writing product pages, answering customer emails and planning a holiday sale.",
                  text: store.binding(key, \.need).architectMax(4000), axis: .vertical)
            .lineLimit(4...12)
            .focused($focused, equals: .need)
            .disabled(s.thinking)
            .accessibilityLabel(redesign ? "What should change" : "What you need")
    }

    private func goalField(_ s: ArchitectSession) -> some View {
        Label {
            TextField("Goal, if you have one: how you'll know it worked", text: store.binding(key, \.goal).architectMax(2000), axis: .vertical)
                .focused($focused, equals: .goal)
                .disabled(s.thinking)
                .accessibilityLabel("Goal")
        } icon: {
            Image(systemName: "target").foregroundStyle(Color.ember)
        }
    }

    private func count(_ s: ArchitectSession) -> Int { s.need.trimmed.utf16.count }

    private func ready(_ s: ArchitectSession) -> Bool {
        redesign || count(s) >= Self.minimum
    }

    /// Under the field: a nudge while the brief is still too short to work with, otherwise the reassurance.
    @ViewBuilder private func fieldFooter(_ s: ArchitectSession) -> some View {
        let n = count(s)
        if !redesign && !s.thinking && n > 0 && n < Self.minimum {
            Text("A few more words, so the architect has something to work with.")
                .transition(.opacity)
        } else {
            Text(redesign ? "Nothing changes until you apply it." : "Nothing is created until you say so.")
        }
    }

    /// The bottom bar: the one primary action, or while the architect works, how long it has been at it and Cancel.
    @ViewBuilder private func bar(_ s: ArchitectSession) -> some View {
        Group {
            if s.thinking {
                HStack(spacing: Space.m) {
                    BuilderThinking(since: s.since)
                    Spacer(minLength: Space.s)
                    Button("Cancel") { withMotion(Motion.smooth) { store.cancel(key) } }
                        .buttonStyle(.forgeSecondary)
                }
                .transition(.opacity)
            } else {
                Button(action: start) {
                    Label(redesign ? "Redesign it" : "Design my team", systemImage: "wand.and.stars")
                }
                .buttonStyle(.forge(.primary, fullWidth: true))
                .disabled(!ready(s))
                .keyboardShortcut(.return, modifiers: .command)
                .transition(.opacity)
            }
        }
        .motion(Motion.smooth, value: s.thinking)
        .barPadding()
    }

    private func start() {
        focused = nil
        onStart()
    }

    private var waiting: some View {
        Section {
            ForEach(0..<3, id: \.self) { _ in BuilderSkeletonRow() }
        } header: {
            Text("Designing your team")
        } footer: {
            Text("A careful design takes a minute or two. You can look at something else in Forge meanwhile; it will be here when you come back.")
        }
        .transition(.opacity)
    }

    private var examples: some View {
        Section("Or start from an example") {
            ForEach(BuilderCopy.examples, id: \.label) { x in
                Button {
                    withMotion(Motion.snappy) {
                        store.patch(key) { s in
                            s.need = x.need
                            s.goal = x.goal
                        }
                    }
                    picked += 1
                    focused = .need
                } label: {
                    Label {
                        Text(x.label).foregroundStyle(.primary)
                    } icon: {
                        Image(systemName: "text.quote").foregroundStyle(Color.ember)
                    }
                }
                .accessibilityHint("Fills in the brief with this example")
            }
        }
        .transition(.opacity)
    }
}

/// What the architect is doing while you wait, and for how long it has been at it: a new line every 9 seconds,
/// and a clock whose digits roll.
struct BuilderThinking: View {
    let since: Date?
    @Environment(\.accessibilityReduceMotion) private var reduce

    var body: some View {
        TimelineView(.periodic(from: .now, by: 1)) { context in
            let secs = since.map { max(0, Int(context.date.timeIntervalSince($0).rounded())) } ?? 0
            let line = ArchitectText.thinkingLine(seconds: secs)
            HStack(spacing: Space.s) {
                Image(systemName: "wand.and.stars")
                    .foregroundStyle(Color.ember)
                    .symbolEffect(.pulse, options: .repeating, isActive: !reduce)
                    .accessibilityHidden(true)
                Text("\(line)…")
                    .id(line)
                    .transition(.opacity)
                    .fixedSize(horizontal: false, vertical: true)
                Text(ArchitectText.clock(seconds: secs))
                    .foregroundStyle(.secondary)
                    .monospacedDigit()
                    .contentTransition(.numericText(value: Double(secs)))
            }
            .font(.footnote)
            .motion(Motion.snappy, value: secs)
            .accessibilityElement(children: .combine)
            .accessibilityAddTraits(.updatesFrequently)
        }
    }
}

/// A member card while the design is being made: redacted and shimmering (static under Reduce Motion).
private struct BuilderSkeletonRow: View {
    var body: some View {
        HStack(alignment: .top, spacing: Space.m) {
            RoundedRectangle.forge(14).frame(width: 46, height: 46)
            VStack(alignment: .leading, spacing: Space.xs) {
                Text("Researcher").font(.headline)
                Text("Finds and checks facts with sources, then hands them on").font(.subheadline)
            }
        }
        .padding(.vertical, 6)
        .skeleton()
        .accessibilityHidden(true)
    }
}

/// The brief's shape while the team being redesigned loads.
struct BuilderBriefSkeleton: View {
    var body: some View {
        Form {
            Section {
                VStack(alignment: .leading, spacing: 10) {
                    Text("What should change?").font(.title2.bold())
                    Text("Say what isn't working, or leave it empty. The architect reads how this team has been working.")
                }
                .padding(.vertical, Space.xs)
            }
            Section {
                Text("The researcher repeats work that's already done.")
                    .frame(minHeight: 88, alignment: .topLeading)
            }
        }
    }
}
