import SwiftUI

/// Lays its views out left to right, starting a new line when one is full (chips, pills, suggestion buttons).
/// A view wider than the line is offered the line's width, so long text wraps instead of overflowing.
///
///     FlowLayout(spacing: 8) { ForEach(options, id: \.self) { Button($0) { ... }.chipButton() } }
struct FlowLayout: Layout {
    var spacing: CGFloat = Space.s
    /// The gap between lines (defaults to `spacing`).
    var lineSpacing: CGFloat?

    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        let maxWidth = proposal.width ?? .infinity
        let gap = lineSpacing ?? spacing
        var x: CGFloat = 0, y: CGFloat = 0, line: CGFloat = 0, widest: CGFloat = 0
        for view in subviews {
            let size = measure(view, maxWidth)
            if x > 0, x + size.width > maxWidth {
                x = 0; y += line + gap; line = 0
            }
            x += size.width
            widest = max(widest, x)
            x += spacing
            line = max(line, size.height)
        }
        return CGSize(width: min(widest, maxWidth), height: y + line)
    }

    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        let gap = lineSpacing ?? spacing
        var x = bounds.minX, y = bounds.minY, line: CGFloat = 0
        for view in subviews {
            let size = measure(view, bounds.width)
            if x > bounds.minX, x + size.width > bounds.maxX {
                x = bounds.minX; y += line + gap; line = 0
            }
            view.place(at: CGPoint(x: x, y: y), anchor: .topLeading, proposal: ProposedViewSize(size))
            x += size.width + spacing
            line = max(line, size.height)
        }
    }

    /// The view's ideal size, or its size at the line's width when it is wider than that.
    private func measure(_ view: LayoutSubview, _ maxWidth: CGFloat) -> CGSize {
        let ideal = view.sizeThatFits(.unspecified)
        guard maxWidth.isFinite, ideal.width > maxWidth else { return ideal }
        return view.sizeThatFits(ProposedViewSize(width: maxWidth, height: nil))
    }
}
