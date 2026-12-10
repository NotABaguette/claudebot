import SwiftUI
import ForgeCore

/// Step 2: what the architect wants to know before it designs, because the answer would change the layout.
struct BuilderQuestions: View {
    let key: String
    let chatId: String?

    @Environment(AppModel.self) private var app
    private var store: ArchitectStore { ArchitectStore.shared }

    var body: some View {
        let s = store.session(key)
        let questions = s.step?.questions ?? []
        Form {
            Section { header(s, count: questions.count) }
            ForEach(questions) { q in
                BuilderQuestionSection(question: q, answer: answer(q.id), disabled: s.thinking)
            }
            if !s.error.isEmpty {
                Section {
                    Label(s.error, systemImage: "exclamationmark.triangle.fill")
                        .font(.footnote)
                        .foregroundStyle(Color.bad)
                }
            }
        }
        .scrollDismissesKeyboard(.interactively)
        .forgeBar(.bottom) { bar(s) }
    }

    private func header(_ s: ArchitectSession, count: Int) -> some View {
        let title: String = count == 1 ? "One thing would change the layout" : "\(count) things would change the layout"
        return VStack(alignment: .leading, spacing: 10) {
            Pill("Before I design it", icon: "text.bubble", tone: .ember)
            Text(title)
                .font(.title2.bold())
                .accessibilityAddTraits(.isHeader)
            if let note = s.step?.note, !note.isEmpty {
                Text(note).foregroundStyle(.secondary)
            }
        }
        .padding(.vertical, Space.xs)
    }

    private func answer(_ id: String) -> Binding<String> {
        Binding(get: { store.session(key).answers[id] ?? "" },
                set: { value in store.patch(key) { s in s.answers[id] = value } })
    }

    /// "Skip" above the one primary, both at the bottom within thumb reach; while it works, the clock and Cancel.
    private func bar(_ s: ArchitectSession) -> some View {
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
                VStack(spacing: Space.xs) {
                    Button("Skip, decide for me") {
                        withMotion(Motion.smooth) {
                            store.ask(key, app: app, chatId: chatId, said: .answers([:]), designNow: true)
                        }
                    }
                    .buttonStyle(.borderless)
                    .tint(Color.emberText)
                    .frame(minHeight: 44)
                    Button {
                        withMotion(Motion.smooth) {
                            store.ask(key, app: app, chatId: chatId, said: .answers(store.session(key).answers))
                        }
                    } label: {
                        Label("Design it", systemImage: "wand.and.stars")
                    }
                    .buttonStyle(.forge(.primary, fullWidth: true))
                    .disabled(s.answeredCount == 0)
                }
                .transition(.opacity)
            }
        }
        .motion(Motion.smooth, value: s.thinking)
        .barPadding()
    }
}

/// One question: its options to tap (tap the chosen one again to clear it), or your own words.
private struct BuilderQuestionSection: View {
    let question: ArchitectQuestion
    @Binding var answer: String
    let disabled: Bool
    @Environment(\.accessibilityReduceMotion) private var reduce

    var body: some View {
        Section {
            ForEach(question.options, id: \.self) { option in
                optionRow(option)
            }
            TextField("Or say it your way", text: ownAnswer, axis: .vertical)
                .accessibilityLabel("Your own answer to: \(question.question)")
        } header: {
            VStack(alignment: .leading, spacing: Space.xs) {
                Text(question.question).font(.headline).foregroundStyle(.primary)
                if !question.why.isEmpty {
                    Text("It decides: \(question.why)").font(.footnote)
                }
            }
            .textCase(nil)
            .accessibilityElement(children: .combine)
            .accessibilityAddTraits(.isHeader)
        }
        .disabled(disabled)
        .sensoryFeedback(.selection, trigger: answer) { old, new in question.options.contains(new) || question.options.contains(old) }
    }

    private func optionRow(_ option: String) -> some View {
        let chosen = answer == option
        return Button {
            withMotion(Motion.snappy) { answer = chosen ? "" : option }
        } label: {
            HStack {
                Text(option).foregroundStyle(.primary)
                Spacer(minLength: Space.s)
                if chosen {
                    Image(systemName: "checkmark")
                        .font(.body.weight(.semibold))
                        .foregroundStyle(Color.ember)
                        .transition(.pop(reduce: reduce))
                        .accessibilityHidden(true)
                }
            }
            .frame(minHeight: 44)
            .contentShape(Rectangle())
        }
        .accessibilityAddTraits(chosen ? .isSelected : [])
    }

    /// Shows your answer only when it isn't one of the options.
    private var ownAnswer: Binding<String> {
        Binding(get: { !answer.isEmpty && !question.options.contains(answer) ? answer : "" },
                set: { answer = String($0.prefix(600)) })
    }
}
