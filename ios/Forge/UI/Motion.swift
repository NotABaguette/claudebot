import SwiftUI
import UIKit

// Motion and feel: the app's springs, the Reduce Motion fallback, the thread arrival transition, the haptic
// vocabulary and the zoom-transition namespace. A spring for anything that moves, a fade for anything that only
// appears or disappears. Under Reduce Motion every movement becomes a 0.2 s cross-fade.

/// The app's animations. Use them through `.motion(_:value:)` or `withMotion(_:_:)`, which swap in `fade` under
/// Reduce Motion, rather than `.animation` / `withAnimation` directly.
enum Motion {
    /// Toggles, chevrons, symbol and button morphs.
    static let snappy = Animation.spring(duration: 0.28, bounce: 0.12)
    /// Layout changes, list inserts and removals, scrolling.
    static let smooth = Animation.spring(duration: 0.38, bounce: 0.0)
    /// Toast, jump-to-bottom button, an approval's decided state.
    static let lively = Animation.spring(duration: 0.45, bounce: 0.28)
    /// Appear and disappear; also what every animation becomes under Reduce Motion.
    static let fade = Animation.easeInOut(duration: 0.2)

    /// The animation to use given the Reduce Motion setting.
    static func resolved(_ animation: Animation, reduce: Bool) -> Animation { reduce ? fade : animation }
}

/// `.animation(_:value:)` that falls back to a cross-fade under Reduce Motion.
struct MotionModifier<V: Equatable>: ViewModifier {
    @Environment(\.accessibilityReduceMotion) private var reduce
    let animation: Animation
    let value: V

    func body(content: Content) -> some View {
        content.animation(Motion.resolved(animation, reduce: reduce), value: value)
    }
}

extension View {
    /// Animates changes of `value` with one of the `Motion` springs (a fade under Reduce Motion).
    /// Animate identities (keys, ids, a state enum), never a streaming revision counter.
    func motion<V: Equatable>(_ animation: Animation, value: V) -> some View {
        modifier(MotionModifier(animation: animation, value: value))
    }
}

/// `withAnimation` with a `Motion` spring, a fade under Reduce Motion.
@MainActor
@discardableResult
func withMotion<Result>(_ animation: Animation, _ body: () throws -> Result) rethrows -> Result {
    try withAnimation(Motion.resolved(animation, reduce: UIAccessibility.isReduceMotionEnabled), body)
}

extension AnyTransition {
    /// A thread item arriving: rises 8 pt, scales from 98% and fades in; only fades under Reduce Motion.
    /// Removal is a fade.
    static func arrive(reduce: Bool) -> AnyTransition {
        reduce ? .opacity : .asymmetric(
            insertion: .opacity.combined(with: .offset(y: 8)).combined(with: .scale(scale: 0.98, anchor: .bottom)),
            removal: .opacity)
    }

    /// A floating control (jump-to-bottom button, small badges) popping in.
    static func pop(reduce: Bool) -> AnyTransition {
        reduce ? .opacity : .scale(scale: 0.5).combined(with: .opacity)
    }

    /// One state replacing another in place (an approval's decided state, a stage change): blur-replace, a fade
    /// under Reduce Motion.
    static func swap(reduce: Bool) -> AnyTransition {
        reduce ? .opacity : AnyTransition(.blurReplace)
    }

    /// A toast dropping in from the top.
    static func drop(reduce: Bool) -> AnyTransition {
        reduce ? .opacity : .move(edge: .top).combined(with: .opacity).combined(with: .scale(scale: 0.9, anchor: .top))
    }
}

// MARK: - Haptics

/// The app's haptic vocabulary, used with `.sensoryFeedback(_:trigger:)`:
/// `.sensoryFeedback(.send, trigger: sendCount)`. System ones used as-is: `.success` (approval allowed, copy,
/// run finished), `.error` (error toast, failed action), `.selection` (chips, option picks), `.start` / `.stop`
/// (dictation, voice listening). No haptics on tab switches, scrolling, pull-to-refresh, tool steps, streamed
/// chunks, toggles or opening sheets.
extension SensoryFeedback {
    /// You sent a message.
    static var send: SensoryFeedback { .impact(weight: .light) }
    /// The first token of the latest reply arrived (screen active).
    static var firstToken: SensoryFeedback { .impact(flexibility: .soft, intensity: 0.6) }
    /// A live handoff between bots appeared.
    static var handoff: SensoryFeedback { .impact(flexibility: .soft, intensity: 0.5) }
    /// An approval was denied.
    static var denied: SensoryFeedback { .impact(weight: .medium) }
    /// A destructive action completed (chat deleted, everything stopped).
    static var destructive: SensoryFeedback { .impact(weight: .heavy) }
}

// MARK: - Zoom transitions

private struct ZoomNamespaceKey: EnvironmentKey {
    static let defaultValue: Namespace.ID? = nil
}

extension EnvironmentValues {
    /// The namespace zoom navigation transitions use (set once per `NavigationStack`, since `routes()` is shared).
    var zoomNS: Namespace.ID? {
        get { self[ZoomNamespaceKey.self] }
        set { self[ZoomNamespaceKey.self] = newValue }
    }
}

/// The destination side of a zoom transition; does nothing when no namespace is set.
struct ZoomIn: ViewModifier {
    @Environment(\.zoomNS) private var ns
    let id: String

    func body(content: Content) -> some View {
        if let ns { content.navigationTransition(.zoom(sourceID: id, in: ns)) } else { content }
    }
}

/// The source side of a zoom transition; does nothing when no namespace is set.
struct ZoomSource: ViewModifier {
    @Environment(\.zoomNS) private var ns
    let id: String

    func body(content: Content) -> some View {
        if let ns { content.matchedTransitionSource(id: id, in: ns) } else { content }
    }
}

extension View {
    /// Zooms this destination out of the source marked `.zoomSource(id:)`.
    func zoomIn(id: String) -> some View { modifier(ZoomIn(id: id)) }
    /// Marks the view a zoom transition grows out of.
    func zoomSource(id: String) -> some View { modifier(ZoomSource(id: id)) }
}

// MARK: - arrivals in a lazy list

/// A row that has just arrived rises 8 pt (yours scales up from its corner instead) and fades in; every other row
/// shows as it is. Unlike an insertion transition this needs no animation on the list: a lazy stack builds and
/// rebuilds rows as they scroll into view, and an animation over the whole list would also move and fade those, so
/// rows slid over one another and some were left invisible. `fresh` is read once, when the row is built.
struct Arrival: ViewModifier {
    let yours: Bool
    let reduce: Bool
    @State private var shown: Bool

    init(fresh: Bool, yours: Bool, reduce: Bool) {
        self.yours = yours
        self.reduce = reduce
        _shown = State(initialValue: !fresh)
    }

    func body(content: Content) -> some View {
        content
            .opacity(shown ? 1 : 0)
            .scaleEffect(shown || reduce ? 1 : (yours ? 0.96 : 0.98), anchor: yours ? .bottomTrailing : .bottom)
            .offset(y: shown || reduce || yours ? 0 : 8)
            .onAppear {
                guard !shown else { return }
                withMotion(yours ? Motion.lively : Motion.smooth) { shown = true }
            }
            // never left hidden, whatever happens to onAppear in a lazy stack
            .task {
                try? await Task.sleep(for: .seconds(0.6))
                if !shown { shown = true }
            }
    }
}

extension View {
    /// Fades the row in when `fresh` (it arrived a moment ago); see `Arrival`.
    func arrival(fresh: Bool, yours: Bool = false, reduce: Bool) -> some View {
        modifier(Arrival(fresh: fresh, yours: yours, reduce: reduce))
    }
}
