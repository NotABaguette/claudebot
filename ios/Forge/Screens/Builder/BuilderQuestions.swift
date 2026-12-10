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
                Section { Text(s.error).foregroundStyle(Color.bad) }
            }
            Section { actions(s) }
        }
    }

    private func header(_ s: ArchitectSession, count: Int) -> some View {
        let title: String = count == 1 ? "One thing would change the layout" : "\(count) things would change the layout"
        return VStack(alignment: .leading, spacing: 10) {
            Pill("Before I design it", icon: "text.bubble", tint: .ember)
            Text(title)
                .font(.title2.bold())
            if let note = s.step?.note, !note.isEmpty {
                Text(note).foregroundStyle(.secondary)
            }
        }
        .padding(.vertical, 4)
    }

    private func answer(_ id: String) -> Binding<String> {
        Binding(get: { store.session(key).answers[id] ?? "" },
                set: { value in store.patch(key) { s in s.answers[id] = value } })
    }

    @ViewBuilder private func actions(_ s: ArchitectSession) -> some View {
        if s.thinking {
            HStack {
                BuilderThinking(since: s.since)
                Spacer(minLength: 8)
                Button("Cancel") { store.cancel(key) }
                    .buttonStyle(.borderless)
            }
        } else {
            Button {
                store.ask(key, app: app, chatId: chatId, said: .answers(store.session(key).answers))
            } label: {
                Label("Design it", systemImage: "wand.and.stars")
                    .fontWeight(.semibold)
                    .frame(maxWidth: .infinity)
            }
            .disabled(s.answeredCount == 0)
            Button {
                store.ask(key, app: app, chatId: chatId, said: .answers([:]), designNow: true)
            } label: {
                Text("Skip, use your judgement").frame(maxWidth: .infinity)
            }
        }
    }
}

/// One question: its options to tap (tap the chosen one again to clear it), or your own words.
private struct BuilderQuestionSection: View {
    let question: ArchitectQuestion
    @Binding var answer: String
    let disabled: Bool

    var body: some View {
        Section {
            ForEach(question.options, id: \.self) { option in
                optionRow(option)
            }
            TextField("Or say it your way", text: ownAnswer, axis: .vertical)
                .accessibilityLabel("Your own answer to: \(question.question)")
        } header: {
            VStack(alignment: .leading, spacing: 4) {
                Text(question.question).font(.headline).foregroundStyle(.primary)
                if !question.why.isEmpty {
                    Text("It decides: \(question.why)").font(.footnote)
                }
            }
            .textCase(nil)
        }
        .disabled(disabled)
    }

    private func optionRow(_ option: String) -> some View {
        let chosen = answer == option
        return Button {
            answer = chosen ? "" : option
        } label: {
            HStack {
                Text(option).foregroundStyle(.primary)
                Spacer(minLength: 8)
                if chosen {
                    Image(systemName: "checkmark").foregroundStyle(Color.ember)
                }
            }
        }
        .accessibilityAddTraits(chosen ? .isSelected : [])
    }

    /// Shows your answer only when it isn't one of the options.
    private var ownAnswer: Binding<String> {
        Binding(get: { !answer.isEmpty && !question.options.contains(answer) ? answer : "" },
                set: { answer = String($0.prefix(600)) })
    }
}
