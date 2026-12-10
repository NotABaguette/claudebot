import SwiftUI
import ForgeCore

@main
struct ForgeApp: App {
    @UIApplicationDelegateAdaptor(AppDelegate.self) private var appDelegate
    @State private var app = AppModel()
    @Environment(\.scenePhase) private var scenePhase

    var body: some Scene {
        WindowGroup {
            RootView()
                .environment(app)
                .tint(.ember)
                .onAppear { appDelegate.attach(app) }
                .onOpenURL { url in
                    // forge://pair?url=<server>&token=<APP_TOKEN>
                    guard let cfg = BackendConfig.fromPairing(url.absoluteString) else { return }
                    Task { do { try await app.signIn(cfg) } catch { app.fail(error) } }
                }
        }
        .onChange(of: scenePhase) { _, phase in
            if phase == .active { app.foreground() }
        }
    }
}
