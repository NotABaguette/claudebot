import SwiftUI
import UIKit
import ForgeCore

// The shared pieces every screen uses (the web app's ui/kit.tsx): pills, buttons that run an action, the
// destructive confirmation, notices and copying.

// Colours, tones, spacing and radii are in Tokens.swift; motion and haptics in Motion.swift; bars and glass
// in Chrome.swift; loading, error and empty states in States.swift; the button styles in Buttons.swift.

// MARK: - Pills

/// A small capsule label in a tone: `Pill("Paused")`, `Pill("Lead", icon: "crown.fill", tone: .ember)`.
/// A pill is never a button; counts on tabs and rows use `.badge()`.
struct Pill: View {
    let text: String
    var icon: String?
    var tone: Tone = .neutral
    @Environment(\.colorSchemeContrast) private var contrast

    init(_ text: String, icon: String? = nil, tone: Tone = .neutral) {
        self.text = text; self.icon = icon; self.tone = tone
    }

    var body: some View {
        Label {
            Text(text).lineLimit(1).minimumScaleFactor(0.85)
        } icon: {
            if let icon { Image(systemName: icon) }
        }
        .labelStyle(PillLabelStyle())
        .font(.caption.weight(.semibold))
        .foregroundStyle(tone.text)
        .padding(.horizontal, Space.s).padding(.vertical, 3)
        .frame(minHeight: 22)
        .background(tone.soft, in: Capsule())
        .overlay {
            if contrast == .increased { Capsule().strokeBorder(tone.text.opacity(0.5), lineWidth: 1) }
        }
    }
}

private struct PillLabelStyle: LabelStyle {
    func makeBody(configuration: Configuration) -> some View {
        HStack(spacing: Space.xs) {
            configuration.icon.imageScale(.small)
            configuration.title
        }
    }
}

/// A status as a pill: green done/met/applied/allowed/active, red failed/denied/budget/rejected, ember running
/// (with a dot, so colour is not the only cue), amber waiting/queued/pending/limit. Status changes cross-fade.
struct StatusPill: View {
    let status: String

    var body: some View {
        let tone = Tone(status: status)
        Pill(status.capitalizedFirst, icon: tone == .ember ? "circle.fill" : nil, tone: tone)
            .contentTransition(.opacity)
            .accessibilityLabel("Status: \(status)")
    }
}

// MARK: - Buttons that run something

/// Runs an async action: a spinner while it runs (the button keeps its size), an optional confirmation first (a
/// `.confirmationDialog` for `role: .destructive`, an alert otherwise), an error haptic and a toast if it fails.
/// Never put one inside a `Menu`: its spinner can't render there and its confirmation can't present.
struct ActButton<Label: View>: View {
    @Environment(AppModel.self) private var app
    var role: ButtonRole?
    /// Asks first. The first paragraph is the question, the rest its explanation.
    var confirm: String?
    var confirmLabel: String
    let action: () async throws -> Void
    @ViewBuilder var label: () -> Label

    @State private var busy = false
    @State private var asking = false
    @State private var failures = 0

    init(role: ButtonRole? = nil, confirm: String? = nil, confirmLabel: String = "Continue",
         action: @escaping () async throws -> Void, @ViewBuilder label: @escaping () -> Label) {
        self.role = role; self.confirm = confirm; self.confirmLabel = confirmLabel; self.action = action; self.label = label
    }

    var body: some View {
        let button = Button(role: role) {
            if confirm != nil { asking = true } else { run() }
        } label: {
            label()
                .opacity(busy ? 0 : 1)
                .overlay { if busy { ProgressView().controlSize(.small) } }
        }
        .disabled(busy)
        .sensoryFeedback(.error, trigger: failures)

        if role == .destructive {
            button.confirmationDialog(question, isPresented: $asking, titleVisibility: .visible) {
                Button(confirmLabel, role: .destructive) { run() }
                Button("Cancel", role: .cancel) {}
            } message: {
                if let detail { Text(detail) }
            }
        } else {
            button.alert(question, isPresented: $asking) {
                Button(confirmLabel, role: role) { run() }
                Button("Cancel", role: .cancel) {}
            } message: {
                if let detail { Text(detail) }
            }
        }
    }

    private var question: String {
        guard let confirm else { return "" }
        return confirm.components(separatedBy: "\n\n").first ?? confirm
    }

    private var detail: String? {
        guard let confirm else { return nil }
        let parts = confirm.components(separatedBy: "\n\n")
        return parts.count > 1 ? parts.dropFirst().joined(separator: "\n\n") : nil
    }

    private func run() {
        busy = true
        Task {
            do { try await action() } catch {
                if !(error is CancellationError) { failures += 1 }
                app.fail(error)
            }
            busy = false
        }
    }
}

extension ActButton where Label == Text {
    init(_ title: String, role: ButtonRole? = nil, confirm: String? = nil, confirmLabel: String = "Continue",
         action: @escaping () async throws -> Void) {
        self.init(role: role, confirm: confirm, confirmLabel: confirmLabel, action: action) { Text(title) }
    }
}

// MARK: - Confirmations

extension View {
    /// The one confirmation pattern for destructive actions: a `.confirmationDialog` with a visible title, the
    /// destructive button and Cancel. (Use `.alert` only for a warning that needs reading, like turning YOLO on.)
    ///
    ///     .confirmDestructive("Delete this chat?", isPresented: $asking, actionLabel: "Delete chat",
    ///                         message: "Its messages and runs are removed.") { delete() }
    func confirmDestructive(_ title: String, isPresented: Binding<Bool>, actionLabel: String, message: String? = nil,
                            action: @escaping () -> Void) -> some View {
        confirmationDialog(title, isPresented: isPresented, titleVisibility: .visible) {
            Button(actionLabel, role: .destructive, action: action)
            Button("Cancel", role: .cancel) {}
        } message: {
            if let message { Text(message) }
        }
    }

    /// The same, for an item: the dialog shows while `item` is non-nil (a row picked by a swipe or context menu).
    ///
    ///     .confirmDestructive(item: $deleting, title: { "Delete \"\($0.title)\"?" }, actionLabel: "Delete") { c in ... }
    func confirmDestructive<Item>(item: Binding<Item?>, title: (Item) -> String, actionLabel: String,
                                  message: ((Item) -> String)? = nil, action: @escaping (Item) -> Void) -> some View {
        let shown = Binding<Bool>(get: { item.wrappedValue != nil }, set: { if !$0 { item.wrappedValue = nil } })
        return confirmationDialog(item.wrappedValue.map(title) ?? "", isPresented: shown, titleVisibility: .visible,
                                  presenting: item.wrappedValue) { value in
            Button(actionLabel, role: .destructive) { action(value) }
            Button("Cancel", role: .cancel) {}
        } message: { value in
            if let message { Text(message(value)) }
        }
    }
}

// MARK: - Notices

/// A muted line with an icon (the web app's notice rows).
struct Notice: View {
    let icon: String
    let text: String
    var tint: Color = .secondary

    var body: some View {
        Label {
            Text(text).fixedSize(horizontal: false, vertical: true)
        } icon: {
            Image(systemName: icon).foregroundStyle(tint)
        }
        .font(.footnote)
        .foregroundStyle(.secondary)
    }
}

/// Explanation too long for a section footer (more than two lines): an `info.circle` button that shows it in a
/// popover. Put it in the row or the toolbar, never in a section header.
struct InfoButton: View {
    let text: String
    var label = "More about this"
    @State private var shown = false

    var body: some View {
        Button { shown = true } label: {
            Image(systemName: "info.circle").hitTarget()
        }
        .buttonStyle(.borderless)
        .accessibilityLabel(label)
        .popover(isPresented: $shown) {
            Text(text)
                .font(.subheadline)
                .fixedSize(horizontal: false, vertical: true)
                .padding()
                .frame(idealWidth: 320)
                .presentationCompactAdaptation(.popover)
        }
    }
}

// MARK: - Copy

/// Copies text and confirms with a success toast (the toast plays the success haptic).
enum Clipboard {
    @MainActor static func copy(_ text: String, _ app: AppModel) {
        UIPasteboard.general.string = text
        app.show("Copied", kind: .success)
    }
}

/// The IANA time zone, for schedules.
func currentTimeZone() -> String { TimeZone.current.identifier }

extension String {
    /// The text with its first letter in capitals.
    var capitalizedFirst: String { prefix(1).uppercased() + dropFirst() }
    var trimmed: String { trimmingCharacters(in: .whitespacesAndNewlines) }
}
