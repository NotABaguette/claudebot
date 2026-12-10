import SwiftUI
import UIKit
import ForgeCore

// The design tokens: colour roles, tones, spacing, radii and the card and hit-target modifiers.
// System neutrals for surfaces and labels, brand accents (ember, the user bubble, bot hues) on top.
// Every text colour here passes 4.5:1 on white, the grouped background and the dark surfaces.

// MARK: - Colour roles

extension Color {
    /// Fills, glyphs, tint, progress, unread dots. Never small text in light mode (3.79:1 on white).
    static let ember = Color(light: 0xEA4C16, dark: 0xFF6A33)
    /// Ember for text on any surface: links, ember pills, tinted labels.
    static let emberText = Color(light: 0xB93A0B, dark: 0xFF8A5C)
    /// The background of a prominent button. Put `onEmber` on it.
    static let emberFill = Color(light: 0xC9400F, dark: 0xFF6A33)
    /// A label on `emberFill` (white in light mode, ink in dark, where white on ember is only 2.85:1).
    static let onEmber = Color(light: 0xFFFFFF, dark: 0x1F0D04)
    /// Approval cards, highlighted rows, ember pill backgrounds.
    static let emberSoft = Color(light: 0xFDEEE7, dark: 0x2C1A12)
    /// The border of an approval or pending card.
    static let emberLine = Color(light: 0xF6C3AD, dark: 0x5A2C19)

    /// Success, as text or glyph.
    static let ok = Color(light: 0x1E7A46, dark: 0x4CCF87)
    static let okSoft = Color(light: 0xE8F6EE, dark: 0x11261A)
    /// Waiting or pending, as text or glyph.
    static let warn = Color(light: 0x8A5A00, dark: 0xF2BD4B)
    static let warnSoft = Color(light: 0xFDF4E1, dark: 0x2A2110)
    /// Errors and destructive text.
    static let bad = Color(light: 0xC8321F, dark: 0xFF7A66)
    static let badSoft = Color(light: 0xFCEBE8, dark: 0x2C1512)

    /// Your message bubble (the web's warm graphite, in both modes).
    static let you = Color(light: 0x211D18, dark: 0x2D2A26)
    /// The text in your bubble.
    static let onYou = Color(light: 0xF7F4EF, dark: 0xF2EEE8)

    /// A card on a plain background.
    static let surface = Color(.secondarySystemBackground)
    /// Code, command boxes, table headers.
    static let surfaceSunk = Color(.tertiarySystemFill)

    init(rgb: UInt32) {
        self.init(red: Double((rgb >> 16) & 0xFF) / 255, green: Double((rgb >> 8) & 0xFF) / 255, blue: Double(rgb & 0xFF) / 255)
    }

    init(light: UInt32, dark: UInt32) {
        self.init(uiColor: UIColor { $0.userInterfaceStyle == .dark ? UIColor(rgb: dark) : UIColor(rgb: light) })
    }

    /// "#e0592a"
    init(hex: String) {
        self.init(rgb: UInt32(hex.trimmingCharacters(in: CharacterSet(charactersIn: "#")), radix: 16) ?? 0x888888)
    }

    /// A bot's colour, the same as on the web (by its id). For avatar tiles and dots only, never text:
    /// most hues fail contrast as text.
    static func hue(_ id: String) -> Color { Color(hex: Format.hues[Format.hueIndex(id)]) }

    /// The text colour of a status tone.
    static func tone(_ t: Format.Tone) -> Color { Tone(t).text }
}

extension UIColor {
    convenience init(rgb: UInt32) {
        self.init(red: CGFloat((rgb >> 16) & 0xFF) / 255, green: CGFloat((rgb >> 8) & 0xFF) / 255, blue: CGFloat(rgb & 0xFF) / 255, alpha: 1)
    }
}

// MARK: - Tone

/// A colour role for pills, cards and notices: its text colour and its soft background.
enum Tone: Hashable, Sendable {
    case neutral, ember, ok, warn, bad

    init(_ t: Format.Tone) {
        switch t {
        case .ok: self = .ok
        case .bad: self = .bad
        case .ember: self = .ember
        case .warn: self = .warn
        case .neutral: self = .neutral
        }
    }

    /// For a status word ("running", "failed", ...).
    init(status: String) { self.init(Format.tone(status)) }

    /// Text and glyphs.
    var text: Color {
        switch self {
        case .neutral: .secondary
        case .ember: .emberText
        case .ok: .ok
        case .warn: .warn
        case .bad: .bad
        }
    }

    /// Backgrounds of pills and tinted cards.
    var soft: Color {
        switch self {
        case .neutral: Color(.tertiarySystemFill)
        case .ember: .emberSoft
        case .ok: .okSoft
        case .warn: .warnSoft
        case .bad: .badSoft
        }
    }

    /// The border of a tinted card (ember uses its own line colour).
    var line: Color {
        switch self {
        case .neutral: Color(.separator)
        case .ember: .emberLine
        default: text.opacity(0.35)
        }
    }
}

// MARK: - Spacing and radii

/// Spacing, in points.
enum Space {
    static let xxs: CGFloat = 2
    static let xs: CGFloat = 4
    static let s: CGFloat = 8
    static let m: CGFloat = 12
    static let l: CGFloat = 16
    static let xl: CGFloat = 20
    static let xxl: CGFloat = 24
    static let xxxl: CGFloat = 32
}

/// Corner radii. Capsules (pills, composer field, toast, jump button) use `Capsule()`.
enum Radius {
    /// Inline code, small tags.
    static let chip: CGFloat = 8
    /// Command boxes, code blocks, tables.
    static let field: CGFloat = 10
    /// Approval, report, loop and outcome cards.
    static let card: CGFloat = 16
    /// The user bubble (its tail corner is `bubbleTail`).
    static let bubble: CGFloat = 20
    static let bubbleTail: CGFloat = 6
}

extension Shape where Self == RoundedRectangle {
    /// A continuous rounded rectangle: `.background(Color.surface, in: .forge(Radius.card))`.
    static func forge(_ radius: CGFloat) -> RoundedRectangle { RoundedRectangle(cornerRadius: radius, style: .continuous) }
}

// MARK: - Cards and targets

/// A card: `surface` (or the tone's soft colour), a continuous 16 pt corner and 12 pt padding. With Increase
/// Contrast it gains a hairline border.
struct CardModifier: ViewModifier {
    var tone: Tone?
    var padding: CGFloat = Space.m
    /// Draw the tone's line even without Increase Contrast (approval and pending cards).
    var bordered = false
    @Environment(\.colorSchemeContrast) private var contrast

    func body(content: Content) -> some View {
        let shape = RoundedRectangle.forge(Radius.card)
        content
            .padding(padding)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(tone?.soft ?? .surface, in: shape)
            .overlay {
                if bordered || contrast == .increased {
                    shape.strokeBorder(bordered ? (tone ?? .neutral).line : Color(.separator), lineWidth: 1)
                }
            }
    }
}

extension View {
    /// A card: `.card()` on `surface`, `.card(tone: .bad)` for a tinted notice.
    func card(tone: Tone? = nil, padding: CGFloat = Space.m, bordered: Bool = false) -> some View {
        modifier(CardModifier(tone: tone, padding: padding, bordered: bordered))
    }

    /// At least 44 x 44 points to tap, the whole frame hit-testable.
    func hitTarget() -> some View {
        frame(minWidth: 44, minHeight: 44).contentShape(Rectangle())
    }
}
