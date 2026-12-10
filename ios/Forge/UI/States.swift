import SwiftUI

// Loading, empty and error states. First load of a list: a skeleton (the real row with placeholder data,
// redacted, shimmering). Reload of shown data: nothing visible. Error on a whole screen: `LoadErrorView` with
// Try again. Error inside a section: `InlineErrorRow`. Empty: `EmptyState` with one primary action.

// MARK: - Loading from the server

/// Something loaded from the server, kept by a screen: `@State private var runs = Remote<[RunRow]>()`, then
/// `.task(id: app.stamp(.runs)) { await runs.load(app) { try await app.api.runs(chatId: id) } }`.
/// A reload that replaces a shown value animates (`Motion.smooth`), so lists diff their inserts and removals.
/// The last load is kept, so `retry()` (and `RemoteContent`'s Try again) can run it again.
@MainActor
@Observable
final class Remote<T> {
    var value: T?
    var error: String?
    var loading = false
    @ObservationIgnored private var last: (() async -> Void)?

    init(_ value: T? = nil) { self.value = value }

    /// Whether `retry()` has a load to run again.
    var canRetry: Bool { last != nil }

    func load(_ app: AppModel, _ fetch: @escaping () async throws -> T) async {
        last = { [weak self, weak app] in
            guard let self, let app else { return }
            await self.load(app, fetch)
        }
        loading = true
        defer { loading = false }
        do {
            let new = try await fetch()
            if value == nil { value = new } else { withMotion(Motion.smooth) { value = new } }
            error = nil
        } catch {
            if error is CancellationError || (error as? URLError)?.code == .cancelled { return }
            self.error = app.message(error)
            app.fail(error, quiet: true)
        }
    }

    /// Runs the last load again.
    func retry() async { await last?() }
}

/// The default placeholder of `RemoteContent`: a spinner in a 160 pt tall space.
struct RemoteSpinner: View {
    var body: some View {
        ProgressView().frame(maxWidth: .infinity, minHeight: 160)
    }
}

/// Shows a `Remote` value once it's there; until then a placeholder (a skeleton: pass the real view with sample
/// data, it is redacted and shimmers for you); if it failed, why, with Try again.
///
///     RemoteContent(runs) { list in RunsList(list) }                                    // spinner
///     RemoteContent(runs, placeholder: { RunsList(.samples) }) { list in RunsList(list) } // skeleton
struct RemoteContent<T, Content: View, Placeholder: View>: View {
    let remote: Remote<T>
    /// What Try again runs; by default the remote's last load.
    var retry: (() async -> Void)?
    let skeleton: Bool
    @ViewBuilder let placeholder: () -> Placeholder
    @ViewBuilder let content: (T) -> Content

    init(_ remote: Remote<T>, retry: (() async -> Void)? = nil,
         @ViewBuilder placeholder: @escaping () -> Placeholder,
         @ViewBuilder content: @escaping (T) -> Content) {
        self.remote = remote; self.retry = retry; self.skeleton = true; self.placeholder = placeholder; self.content = content
    }

    var body: some View {
        if let v = remote.value {
            content(v)
        } else if let e = remote.error {
            LoadErrorView(message: e, retrying: remote.loading, retry: retryAction)
        } else if skeleton {
            placeholder().skeleton()
        } else {
            placeholder()
        }
    }

    private var retryAction: (() async -> Void)? {
        if let retry { return retry }
        guard remote.canRetry else { return nil }
        let remote = remote
        return { await remote.retry() }
    }
}

extension RemoteContent where Placeholder == RemoteSpinner {
    init(_ remote: Remote<T>, retry: (() async -> Void)? = nil, @ViewBuilder content: @escaping (T) -> Content) {
        self.remote = remote; self.retry = retry; self.skeleton = false; self.placeholder = { RemoteSpinner() }; self.content = content
    }
}

// MARK: - Skeletons

/// A moving highlight over redacted placeholders; off under Reduce Motion (a static redaction then).
struct Shimmer: ViewModifier {
    @Environment(\.accessibilityReduceMotion) private var reduce
    @State private var phase: CGFloat = -1

    func body(content: Content) -> some View {
        content
            .overlay {
                if !reduce {
                    GeometryReader { g in
                        LinearGradient(colors: [.clear, .white.opacity(0.35), .clear], startPoint: .leading, endPoint: .trailing)
                            .frame(width: g.size.width * 0.6)
                            .rotationEffect(.degrees(12))
                            .offset(x: phase * g.size.width * 1.2)
                            .frame(maxWidth: .infinity, maxHeight: .infinity)
                    }
                    .blendMode(.plusLighter)
                    .allowsHitTesting(false)
                    .onAppear {
                        withAnimation(.linear(duration: 1.4).repeatForever(autoreverses: false)) { phase = 1 }
                    }
                }
            }
            .mask(content)
    }
}

extension View {
    /// A moving highlight (skeletons). Static under Reduce Motion.
    func shimmering() -> some View { modifier(Shimmer()) }

    /// This view as a loading skeleton: redacted, shimmering, not tappable, read as "Loading" by VoiceOver.
    /// Pass the real row view with sample data. With `active: false` it shows as normal.
    @ViewBuilder
    func skeleton(_ active: Bool = true) -> some View {
        if active {
            redacted(reason: .placeholder)
                .shimmering()
                .allowsHitTesting(false)
                .accessibilityElement(children: .ignore)
                .accessibilityLabel("Loading")
        } else {
            self
        }
    }
}

// MARK: - Errors

/// A whole screen (or list) that couldn't load: why, and Try again.
struct LoadErrorView: View {
    let message: String
    var title = "Couldn't load this"
    var retrying = false
    var retry: (() async -> Void)?

    var body: some View {
        ContentUnavailableView {
            Label(title, systemImage: "wifi.exclamationmark")
        } description: {
            Text(message)
        } actions: {
            if let retry {
                Button {
                    Task { await retry() }
                } label: {
                    Text("Try again").opacity(retrying ? 0 : 1)
                        .overlay { if retrying { ProgressView() } }
                }
                .buttonStyle(.bordered)
                .controlSize(.regular)
                .disabled(retrying)
            }
        }
    }
}

/// An error inside a section: one row with the reason in `bad` and a trailing Retry.
struct InlineErrorRow: View {
    let message: String
    var retry: (() async -> Void)?
    @State private var busy = false

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: Space.s) {
            Label {
                Text(message).fixedSize(horizontal: false, vertical: true)
            } icon: {
                Image(systemName: "exclamationmark.triangle.fill")
            }
            .font(.footnote)
            .foregroundStyle(Color.bad)
            Spacer(minLength: Space.s)
            if let retry {
                Button {
                    busy = true
                    Task { await retry(); busy = false }
                } label: {
                    Text("Retry").opacity(busy ? 0 : 1).overlay { if busy { ProgressView().controlSize(.small) } }
                }
                .buttonStyle(.borderless)
                .tint(Color.emberText)
                .disabled(busy)
            }
        }
    }
}

// MARK: - Empty states

/// An icon, a title, a line of text and an optional action (at most one primary).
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
