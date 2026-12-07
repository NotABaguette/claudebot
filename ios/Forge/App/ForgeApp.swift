import SwiftUI
import ForgeCore

@main
struct ForgeApp: App {
    @UIApplicationDelegateAdaptor(AppDelegate.self) private var appDelegate
    @State private var model = AppModel()
    @Environment(\.scenePhase) private var scenePhase

    var body: some Scene {
        WindowGroup {
            RootView()
                .environment(model)
                .onAppear { appDelegate.attach(model) }
                .onOpenURL { url in
                    guard let cfg = BackendConfig.fromPairing(url.absoluteString) else { return }
                    Task {
                        do { try await model.pair(cfg) } catch { model.show(error) }
                    }
                }
        }
        .onChange(of: scenePhase) { _, phase in
            switch phase {
            case .active: Task { await model.syncFeed() }
            case .background: model.disk.flush()
            default: break
            }
        }
    }
}
