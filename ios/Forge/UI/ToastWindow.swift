import SwiftUI
import UIKit

/// Toasts live in a window of their own above the app, so a toast raised from
/// inside a sheet (a save that failed, "Copied") shows on top of that sheet.
/// The window takes no touches; a toast goes away by itself.
@MainActor
enum ToastWindow {
    private static var window: UIWindow?

    static func install(in scene: UIWindowScene, app: AppModel) {
        guard window?.windowScene !== scene else { return }
        let host = UIHostingController(rootView: ToastLayer().environment(app))
        host.view.backgroundColor = .clear
        let w = UIWindow(windowScene: scene)
        w.rootViewController = host
        w.windowLevel = .alert + 1
        w.backgroundColor = .clear
        w.isUserInteractionEnabled = false
        w.isHidden = false
        window = w
    }
}

/// A short message at the top of the screen: what kind sets its icon, colour, haptic and how long it stays.
struct Toast: Equatable, Identifiable {
    enum Kind: Equatable { case info, success, error }
    var text: String
    var kind: Kind = .info
    var id = UUID()

    var icon: String {
        switch kind {
        case .info: "info.circle.fill"
        case .success: "checkmark.circle.fill"
        case .error: "exclamationmark.circle.fill"
        }
    }

    var tint: Color {
        switch kind {
        case .info: .secondary
        case .success: .ok
        case .error: .bad
        }
    }
}

/// The toast itself, at the top of the screen: glass on iOS 26, material on iOS 18; it drops in with
/// `Motion.lively` (a fade under Reduce Motion) and plays `.success` / `.error` haptics.
private struct ToastLayer: View {
    @Environment(AppModel.self) private var app
    @Environment(\.accessibilityReduceMotion) private var reduce

    var body: some View {
        VStack {
            if let toast = app.toast {
                HStack(spacing: Space.s) {
                    Image(systemName: toast.icon)
                        .foregroundStyle(toast.tint)
                        .accessibilityHidden(true)
                    Text(toast.text)
                        .font(.subheadline.weight(.semibold))
                        .lineLimit(3)
                        .multilineTextAlignment(.leading)
                }
                .padding(.horizontal, Space.l).padding(.vertical, 11)
                .floatingGlass(in: Capsule())
                .padding(.horizontal, Space.xxl).padding(.top, Space.s)
                .transition(.drop(reduce: reduce))
                .id(toast.id)
                .accessibilityElement(children: .combine)
                .accessibilityAddTraits(.isStaticText)
            }
            Spacer(minLength: 0)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .motion(Motion.lively, value: app.toast?.id)
        .sensoryFeedback(trigger: app.toast?.id) { _, new in
            guard new != nil, let kind = app.toast?.kind else { return nil }
            switch kind {
            case .error: return .error
            case .success: return .success
            case .info: return nil
            }
        }
        .onChange(of: app.toast?.id) { _, id in
            // The window takes no touches, so VoiceOver hears the toast this way.
            if id != nil, let text = app.toast?.text { UIAccessibility.post(notification: .announcement, argument: text) }
        }
    }
}

/// Hands the toast window the scene the app's own window is in.
struct ToastWindowInstaller: UIViewRepresentable {
    let app: AppModel

    func makeUIView(context: Context) -> Probe {
        let v = Probe()
        v.app = app
        v.isUserInteractionEnabled = false
        return v
    }

    func updateUIView(_ uiView: Probe, context: Context) {}

    final class Probe: UIView {
        var app: AppModel?
        override func didMoveToWindow() {
            super.didMoveToWindow()
            if let scene = window?.windowScene, let app { ToastWindow.install(in: scene, app: app) }
        }
    }
}
