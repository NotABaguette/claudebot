import SwiftUI
import UIKit
import ForgeCore

// The shared pieces every screen uses (the web app's ui/kit.tsx): colours, pills, buttons that run an action,
// loading and empty states.

// MARK: - Colours

extension Color {
    /// The accent: ember.
    static let ember = Color(light: 0xEA4C16, dark: 0xFF6A33)
    static let ok = Color(light: 0x18864B, dark: 0x4CCF87)
    static let bad = Color(light: 0xC8321F, dark: 0xFF7A66)
    static let warn = Color(light: 0x9A6400, dark: 0xF2BD4B)

    init(rgb: UInt32) {
        self.init(red: Double((rgb >> 16) & 0xFF) / 255, green: Double((rgb >> 8) & 0xFF) / 255, blue: Double(rgb & 0xFF) / 255)
    }

    init(light: UInt32, dark: UInt32) {
        self.init(uiColor: UIColor { $0.userInterfaceStyle == .dark ? UIColor(rgb: dark) : UIColor(rgb: light) })
    }

    /// "#e0592a"
    init(hex: String) {
        self.init(rgb: UInt32(hex.trimmingCharacters(in: CharacterSet(charactersIn: "#")), radix: 16) ?? 0x888888)
    }

    /// A bot's colour, the same as on the web (by its id).
    static func hue(_ id: String) -> Color { Color(hex: Format.hues[Format.hueIndex(id)]) }

    static func tone(_ t: Format.Tone) -> Color {
        switch t {
        case .ok: .ok
        case .bad: .bad
        case .ember: .ember
        case .warn: .warn
        case .neutral: .secondary
        }
    }
}

extension UIColor {
    convenience init(rgb: UInt32) {
        self.init(red: CGFloat((rgb >> 16) & 0xFF) / 255, green: CGFloat((rgb >> 8) & 0xFF) / 255, blue: CGFloat(rgb & 0xFF) / 255, alpha: 1)
    }
}

// MARK: - Pills

/// A small rounded label.
struct Pill: View {
    let text: String
    var icon: String?
    var tint: Color = .secondary

    init(_ text: String, icon: String? = nil, tint: Color = .secondary) {
        self.text = text; self.icon = icon; self.tint = tint
    }

    var body: some View {
        HStack(spacing: 3) {
            if let icon { Image(systemName: icon).imageScale(.small) }
            Text(text).lineLimit(1)
        }
        .font(.caption2.weight(.semibold))
        .padding(.horizontal, 7).padding(.vertical, 3)
        .foregroundStyle(tint)
        .background(tint.opacity(0.14), in: Capsule())
    }
}

/// A status as a coloured pill: green done/met/applied/allowed/active, red failed/denied/budget/rejected, ember
/// running, amber waiting/queued/pending/limit.
struct StatusPill: View {
    let status: String
    var body: some View { Pill(status, tint: .tone(Format.tone(status))) }
}

// MARK: - Buttons that run something

/// Runs an async action: a spinner while it runs, an optional confirmation first, a toast if it fails.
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

    init(role: ButtonRole? = nil, confirm: String? = nil, confirmLabel: String = "Continue",
         action: @escaping () async throws -> Void, @ViewBuilder label: @escaping () -> Label) {
        self.role = role; self.confirm = confirm; self.confirmLabel = confirmLabel; self.action = action; self.label = label
    }

    var body: some View {
        Button(role: role) {
            if confirm != nil { asking = true } else { run() }
        } label: {
            if busy {
                ProgressView().controlSize(.small)
            } else {
                label()
            }
        }
        .disabled(busy)
        .alert(question, isPresented: $asking) {
            Button(confirmLabel, role: role) { run() }
            Button("Cancel", role: .cancel) {}
        } message: {
            if let detail { Text(detail) }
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
            do { try await action() } catch { app.fail(error) }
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

// MARK: - Loading

/// Something loaded from the server, kept by a screen: `@State private var runs = Remote<[RunRow]>()`, then
/// `.task(id: app.stamp(.runs)) { await runs.load(app) { try await app.api.runs(chatId: id) } }`.
@MainActor
@Observable
final class Remote<T> {
    var value: T?
    var error: String?
    var loading = false

    init(_ value: T? = nil) { self.value = value }

    func load(_ app: AppModel, _ fetch: () async throws -> T) async {
        loading = true
        defer { loading = false }
        do {
            value = try await fetch()
            error = nil
        } catch {
            if error is CancellationError || (error as? URLError)?.code == .cancelled { return }
            self.error = app.message(error)
            app.fail(error, quiet: true)
        }
    }
}

/// Shows a `Remote` value once it's there, a spinner until then, or why it failed.
struct RemoteContent<T, Content: View>: View {
    let remote: Remote<T>
    @ViewBuilder let content: (T) -> Content

    init(_ remote: Remote<T>, @ViewBuilder content: @escaping (T) -> Content) {
        self.remote = remote; self.content = content
    }

    var body: some View {
        if let v = remote.value {
            content(v)
        } else if let e = remote.error {
            ContentUnavailableView("Couldn't load this", systemImage: "exclamationmark.triangle", description: Text(e))
        } else {
            ProgressView().frame(maxWidth: .infinity, minHeight: 160)
        }
    }
}

// MARK: - Empty states

/// An icon, a title, a line of text and an optional action.
struct EmptyState<Action: View>: View {
    let icon: String
    let title: String
    let text: String
    @ViewBuilder var action: () -> Action

    init(icon: String, title: String, text: String, @ViewBuilder action: @escaping () -> Action) {
        self.icon = icon; self.title = title; self.text = text; self.action = action
    }

    var body: some View {
        ContentUnavailableView {
            Label(title, systemImage: icon)
        } description: {
            Text(text)
        } actions: {
            action()
        }
    }
}

extension EmptyState where Action == EmptyView {
    init(icon: String, title: String, text: String) {
        self.init(icon: icon, title: title, text: text) { EmptyView() }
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

// MARK: - Copy

enum Clipboard {
    @MainActor static func copy(_ text: String, _ app: AppModel) {
        UIPasteboard.general.string = text
        app.show("Copied")
    }
}

/// The IANA time zone, for schedules.
func currentTimeZone() -> String { TimeZone.current.identifier }

extension String {
    /// The text with its first letter in capitals.
    var capitalizedFirst: String { prefix(1).uppercased() + dropFirst() }
    var trimmed: String { trimmingCharacters(in: .whitespacesAndNewlines) }
}
