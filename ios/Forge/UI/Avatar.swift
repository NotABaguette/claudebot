import SwiftUI
import ForgeCore

/// A bot's emoji on a tile in its colour (the web app's Avatar): the hue at 20% fill and 45% stroke, a continuous
/// corner of 30% of the side. Scales with Dynamic Type, capped at 135%. In a thread, `md` on the first item of a
/// speaker group only.
struct Avatar: View {
    enum Size {
        case xs, sm, md, lg, xl
        /// The side at the default text size.
        var side: CGFloat {
            switch self {
            case .xs: 18
            case .sm: 26
            case .md: 34
            case .lg: 46
            case .xl: 62
            }
        }
    }

    let id: String
    let emoji: String
    var size: Size = .md
    @ScaledMetric(relativeTo: .body) private var scale: CGFloat = 1

    init(id: String, emoji: String, size: Size = .md) {
        self.id = id; self.emoji = emoji; self.size = size
    }

    init(bot: Bot, size: Size = .md) {
        self.init(id: bot.id, emoji: bot.emoji, size: size)
    }

    /// The side drawn, after Dynamic Type.
    var side: CGFloat { size.side * min(scale, 1.35) }

    var body: some View {
        let hue = Color.hue(id)
        let side = side
        let shape = RoundedRectangle.forge(side * 0.3)
        Text(emoji.isEmpty ? "🤖" : emoji)
            .font(.system(size: side * 0.55))
            .frame(width: side, height: side)
            .background(hue.opacity(0.2), in: shape)
            .overlay(shape.strokeBorder(hue.opacity(0.45), lineWidth: 1))
            .accessibilityHidden(true)
    }
}

/// The first few members' avatars, overlapping. Each is cut out of the one before by a ring in the container's
/// own background, so it works on plain and grouped lists alike.
struct AvatarStack: View {
    let bots: [Bot]
    var max = 3
    var size: Avatar.Size = .sm
    @ScaledMetric(relativeTo: .body) private var scale: CGFloat = 1

    var body: some View {
        let side = size.side * min(scale, 1.35)
        HStack(spacing: -side * 0.35) {
            ForEach(bots.prefix(max), id: \.id) { b in
                Avatar(bot: b, size: size)
                    .padding(1.5)
                    .background(.background, in: RoundedRectangle.forge(side * 0.3 + 1.5))
            }
        }
        .accessibilityHidden(true)
    }
}

/// A bot's name: `.primary` text (hues fail contrast as text), with an optional hue dot before it for identity.
struct BotName: View {
    let id: String
    let name: String
    var dot = false

    var body: some View {
        HStack(spacing: 6) {
            if dot {
                Circle().fill(Color.hue(id)).frame(width: 6, height: 6).accessibilityHidden(true)
            }
            Text(name).font(.subheadline.weight(.semibold)).foregroundStyle(.primary)
        }
        .accessibilityAddTraits(.isHeader)
    }
}
