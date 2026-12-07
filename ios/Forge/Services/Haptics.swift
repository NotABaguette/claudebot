import UIKit

@MainActor
enum Haptics {
    private static let light = UIImpactFeedbackGenerator(style: .light)
    private static let soft = UIImpactFeedbackGenerator(style: .soft)
    private static let notify = UINotificationFeedbackGenerator()

    static func send() { light.impactOccurred(); soft.prepare() }
    /// The first token of a reply: you feel the bot start answering.
    static func firstToken() { soft.impactOccurred(intensity: 0.7) }
    static func handoff() { light.impactOccurred(intensity: 0.5) }
    static func tap() { light.impactOccurred() }
    static func success() { notify.notificationOccurred(.success) }
}
