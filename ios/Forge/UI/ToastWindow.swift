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

/// The toast itself, at the top of the screen.
private struct ToastLayer: View {
    @Environment(AppModel.self) private var app

    var body: some View {
        VStack {
            if let toast = app.toast {
                Text(toast)
                    .font(.subheadline.weight(.medium))
                    .multilineTextAlignment(.center)
                    .padding(.horizontal, 16).padding(.vertical, 10)
                    .background(.regularMaterial, in: Capsule())
                    .shadow(color: .black.opacity(0.15), radius: 10, y: 4)
                    .padding(.horizontal, 24).padding(.top, 8)
                    .transition(.move(edge: .top).combined(with: .opacity))
                    .accessibilityAddTraits(.isStaticText)
            }
            Spacer(minLength: 0)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .animation(.snappy, value: app.toast)
        .onChange(of: app.toast) { _, text in
            // The window takes no touches, so VoiceOver hears the toast this way.
            if let text { UIAccessibility.post(notification: .announcement, argument: text) }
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
