import SwiftUI
import UIKit
import ForgeCore

/// What a chat's runs screen can start.
enum RunStartKind: String, Identifiable {
    case run, loop
    var id: String { rawValue }
}

/// A chat's background runs (the web app's /chats/:id/runs), with "Loop until done" and "Start a run".
struct ChatRunsScreen: View {
    @Environment(AppModel.self) private var app
    let chatId: String
    @State private var starting: RunStartKind?
    /// The run just started, opened once its sheet has gone.
    @State private var started: String?

    var body: some View {
        RunList(chatId: chatId)
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .forgeBar(.bottom) { startBar }
            .navigationTitle("Background work")
            .navigationBarTitleDisplayMode(.inline)
            .sheet(item: $starting, onDismiss: { openStarted() }) { kind in
                StartRunSheet(chatId: chatId, loop: kind == .loop) { id in started = id }
                    .presentationDetents([.medium, .large])
                    .presentationDragIndicator(.visible)
            }
    }

    private var startBar: some View {
        HStack(spacing: 12) {
            Button {
                starting = .loop
            } label: {
                Label("Loop until done", systemImage: "repeat")
                    .frame(maxWidth: .infinity)
            }
            .buttonStyle(.bordered)
            Button {
                starting = .run
            } label: {
                Label("Start a run", systemImage: "play.fill")
                    .frame(maxWidth: .infinity)
            }
            .emberProminent()
        }
        .controlSize(.large)
        .barPadding()
    }

    private func openStarted() {
        guard let id = started else { return }
        started = nil
        app.go(.run(id))
    }
}

/// Starting a background run or a loop (the web app's StartRun sheet).
struct StartRunSheet: View {
    @Environment(AppModel.self) private var app
    @Environment(\.dismiss) private var dismiss
    let chatId: String
    let loop: Bool
    /// Called with the new run's id before the sheet closes.
    let onStarted: (String) -> Void

    @State private var prompt = ""
    @State private var budget: String
    @State private var maxLoops = 5
    @FocusState private var focused: Field?

    private enum Field { case prompt, budget }

    init(chatId: String, loop: Bool, onStarted: @escaping (String) -> Void) {
        self.chatId = chatId
        self.loop = loop
        self.onStarted = onStarted
        _budget = State(initialValue: loop ? "5" : "2")
    }

    private var sheetTitle: String { loop ? "Loop until done" : "Start a background run" }
    private var explanation: String {
        loop
            ? "A Master plans, the team works in loops and checks the result against your goal each time."
            : "The team works on the machine in the background; the result comes back to the chat."
    }
    private var fieldTitle: String { loop ? "Goal" : "Task" }

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    TextField(fieldTitle, text: $prompt, axis: .vertical)
                        .lineLimit(5...12)
                        .focused($focused, equals: .prompt)
                } header: {
                    Text(fieldTitle)
                } footer: {
                    Text(explanation)
                }
                Section {
                    budgetRow
                    if loop {
                        Stepper(value: $maxLoops, in: 1...20) {
                            LabeledContent("Max loops", value: "\(maxLoops)")
                        }
                    }
                }
            }
            .scrollDismissesKeyboard(.interactively)
            .navigationTitle(sheetTitle)
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Cancel") { dismiss() }
                }
                ToolbarItem(placement: .confirmationAction) {
                    ActButton("Start") { try await start() }
                        .disabled(prompt.trimmed.isEmpty)
                }
                ToolbarItemGroup(placement: .keyboard) {
                    if focused == .budget {
                        Spacer()
                        Button("Done") { focused = nil }
                    }
                }
            }
            .interactiveDismissDisabled(!prompt.trimmed.isEmpty)
            .onAppear { focused = .prompt }
        }
    }

    private var budgetRow: some View {
        LabeledContent("Budget (USD)") {
            TextField("Budget", text: $budget)
                .keyboardType(.decimalPad)
                .monospacedDigit()
                .focused($focused, equals: .budget)
                .multilineTextAlignment(.trailing)
                .frame(maxWidth: 120)
        }
    }

    /// The budget as the web reads it (`Number(budget) || undefined`): nothing when empty, zero or not a number.
    private var budgetUsd: Double? {
        guard let v = Double(budget.trimmed.replacingOccurrences(of: ",", with: ".")), v.isFinite, v != 0 else { return nil }
        return v
    }

    private func start() async throws {
        let text = prompt.trimmed
        let result: RunStarted
        if loop {
            result = try await app.api.startLoopRun(chatId: chatId, goal: text, maxLoops: maxLoops, budgetUsd: budgetUsd)
        } else {
            result = try await app.api.startBackgroundRun(chatId: chatId, prompt: text, budgetUsd: budgetUsd)
        }
        app.touch(.runs)
        if let id = result.newRunId { onStarted(id) }
        dismiss()
    }
}
