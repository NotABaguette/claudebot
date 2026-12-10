import SwiftUI

/// The Forge "F." mark from the app icon: an ember-gradient F with a glowing amber dot. Use it on sign-in, in the
/// `.checking` state and on the first-run welcome. `tile: true` draws it on the icon's dark rounded tile.
///
///     BrandMark(size: 64)
struct BrandMark: View {
    var size: CGFloat = 64
    var tile = false

    var body: some View {
        ZStack {
            if tile {
                RoundedRectangle.forge(size * 0.225)
                    .fill(LinearGradient(colors: [Color(rgb: 0x1E1F27), Color(rgb: 0x121216)], startPoint: .top, endPoint: .bottom))
            }
            Canvas { ctx, canvas in
                // The icon's 1024-unit grid, cropped to the mark (x 248...780, y 250...782) and padded on a tile.
                let inset: CGFloat = tile ? 0.2 : 0
                let side = canvas.width * (1 - inset * 2)
                let unit = side / 532
                let origin = CGPoint(x: canvas.width * inset - 248 * unit, y: canvas.height * inset - 250 * unit)
                func r(_ x: CGFloat, _ y: CGFloat, _ w: CGFloat, _ h: CGFloat) -> CGRect {
                    CGRect(x: origin.x + x * unit, y: origin.y + y * unit, width: w * unit, height: h * unit)
                }
                var f = Path()
                f.addRect(r(278, 250, 128, 528))
                f.addRect(r(278, 250, 424, 112))
                f.addRect(r(278, 458, 368, 108))
                ctx.fill(f, with: .linearGradient(
                    Gradient(colors: [Color(rgb: 0xF7844C), Color(rgb: 0xEA5A2C)]),
                    startPoint: r(278, 250, 0, 0).origin, endPoint: r(702, 778, 0, 0).origin))
                let dot = r(614, 646, 136, 136)
                var glow = ctx
                glow.addFilter(.blur(radius: 40 * unit))
                glow.fill(Path(ellipseIn: dot.insetBy(dx: -30 * unit, dy: -30 * unit)), with: .color(Color(rgb: 0xFFB36B).opacity(0.35)))
                ctx.fill(Path(ellipseIn: dot), with: .color(Color(rgb: 0xFFB36B)))
            }
        }
        .frame(width: size, height: size)
        .accessibilityElement()
        .accessibilityLabel("Forge")
        .accessibilityAddTraits(.isImage)
    }
}
