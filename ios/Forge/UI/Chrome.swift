import SwiftUI

// Bars and floating chrome: system scroll-edge glass on iOS 26, materials on iOS 18. Reduce Transparency is
// handled by the system for `.bar`, `.regularMaterial` and glass alike.

extension View {
    /// A bar pinned to the top or bottom edge (composer, run reply bar, build bar, bottom primary button):
    /// `safeAreaBar` with the system scroll-edge effect on iOS 26, `safeAreaInset` on `.bar` material on iOS 18.
    /// Don't give `content` a background of its own.
    @ViewBuilder
    func forgeBar<C: View>(_ edge: VerticalEdge, @ViewBuilder _ content: () -> C) -> some View {
        if #available(iOS 26, *) {
            safeAreaBar(edge: edge, spacing: 0) { content() }
        } else {
            safeAreaInset(edge: edge, spacing: 0) { content().background(.bar) }
        }
    }

    /// The surface of a floating element (toast, jump-to-bottom button, the composer field on iOS 26): glass on
    /// iOS 26, regular material with a hairline and a soft shadow on iOS 18. Content never casts shadows; only
    /// floating elements do.
    @ViewBuilder
    /// `dense`: tinted with the background so text scrolling underneath can't be read through it (a control that
    /// floats over the thread itself, such as the open-work capsule).
    func floatingGlass<S: Shape>(in shape: S, interactive: Bool = false, dense: Bool = false) -> some View {
        if #available(iOS 26, *) {
            let glass: Glass = dense ? .regular.tint(Color(.systemBackground).opacity(0.7)) : .regular
            glassEffect(interactive ? glass.interactive() : glass, in: shape)
        } else {
            background(.regularMaterial, in: shape)
                .overlay(shape.stroke(Color(.separator).opacity(0.5), lineWidth: 0.5))
                .shadow(color: .black.opacity(0.12), radius: 12, y: 4)
        }
    }

    /// The padding a bottom bar's content uses (16 pt sides, 8 pt top and bottom).
    func barPadding() -> some View {
        padding(.horizontal, Space.l).padding(.vertical, Space.s)
    }
}
