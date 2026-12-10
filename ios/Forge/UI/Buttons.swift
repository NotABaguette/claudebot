import SwiftUI

// The one button style family. Rule: one primary per screen. Inside List / Form rows use system `.borderless`
// buttons; inline card buttons use `.bordered` / `.emberProminent()` at the regular control size (never `.small`,
// which drops below 44 pt).

/// A capsule button, at least 44 pt tall: `.buttonStyle(.forgePrimary)` for the screen's one primary action
/// (creation flows, sign-in, "Start chat", in a `forgeBar(.bottom)`), `.forgeSecondary`, `.forgeDestructive`.
struct ForgeButtonStyle: ButtonStyle {
    enum Kind: Sendable { case primary, secondary, destructive }
    var kind: Kind = .primary
    /// Stretch to the available width (bottom-bar primaries).
    var fullWidth = false
    @Environment(\.isEnabled) private var enabled
    @Environment(\.accessibilityReduceMotion) private var reduce

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.body.weight(.semibold))
            .lineLimit(2)
            .multilineTextAlignment(.center)
            .frame(maxWidth: fullWidth ? .infinity : nil, minHeight: 44)
            .padding(.horizontal, 18)
            .foregroundStyle(foreground)
            .background(background, in: Capsule())
            .contentShape(Capsule())
            .opacity(enabled ? 1 : 0.4)
            .scaleEffect(configuration.isPressed && !reduce ? 0.97 : 1)
            .animation(.spring(duration: 0.2, bounce: 0.3), value: configuration.isPressed)
    }

    private var foreground: Color {
        switch kind {
        case .primary: .onEmber
        case .secondary: .primary
        case .destructive: .bad
        }
    }

    private var background: Color {
        kind == .primary ? .emberFill : Color(.tertiarySystemFill)
    }
}

extension ButtonStyle where Self == ForgeButtonStyle {
    static var forgePrimary: ForgeButtonStyle { ForgeButtonStyle(kind: .primary) }
    static var forgeSecondary: ForgeButtonStyle { ForgeButtonStyle(kind: .secondary) }
    static var forgeDestructive: ForgeButtonStyle { ForgeButtonStyle(kind: .destructive) }
    static func forge(_ kind: ForgeButtonStyle.Kind, fullWidth: Bool = false) -> ForgeButtonStyle {
        ForgeButtonStyle(kind: kind, fullWidth: fullWidth)
    }
}

extension View {
    /// A system `.borderedProminent` button in ember that passes contrast in both modes (`emberFill` with an
    /// `onEmber` label; white on the dark-mode ember would be 2.85:1).
    func emberProminent() -> some View {
        buttonStyle(.borderedProminent).tint(Color.emberFill).foregroundStyle(Color.onEmber)
    }

    /// A suggestion or answer chip: bordered capsule, regular size, ember text.
    func chipButton() -> some View {
        buttonStyle(.bordered).buttonBorderShape(.capsule).controlSize(.regular).tint(Color.emberText)
    }
}
