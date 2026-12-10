import SwiftUI
import ForgeCore

/// A bot's emoji on a tile in its colour (the web app's Avatar).
struct Avatar: View {
    enum Size {
        case xs, sm, md, lg, xl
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

    init(id: String, emoji: String, size: Size = .md) {
        self.id = id; self.emoji = emoji; self.size = size
    }

    init(bot: Bot, size: Size = .md) {
        self.init(id: bot.id, emoji: bot.emoji, size: size)
    }

    var body: some View {
        let hue = Color.hue(id)
        Text(emoji.isEmpty ? "🤖" : emoji)
            .font(.system(size: size.side * 0.55))
            .frame(width: size.side, height: size.side)
            .background(hue.opacity(0.2), in: RoundedRectangle(cornerRadius: size.side * 0.3, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: size.side * 0.3, style: .continuous).strokeBorder(hue.opacity(0.45), lineWidth: 1))
            .accessibilityHidden(true)
    }
}

/// The first few members' avatars, overlapping.
struct AvatarStack: View {
    let bots: [Bot]
    var max = 3
    var size: Avatar.Size = .sm

    var body: some View {
        HStack(spacing: -size.side * 0.35) {
            ForEach(bots.prefix(max), id: \.id) { b in
                Avatar(bot: b, size: size)
                    .background(Color(.systemBackground), in: RoundedRectangle(cornerRadius: size.side * 0.3, style: .continuous))
            }
        }
    }
}

/// A bot's name in its colour.
struct BotName: View {
    let id: String
    let name: String
    var body: some View {
        Text(name).font(.subheadline.weight(.semibold)).foregroundStyle(Color.hue(id))
    }
}
