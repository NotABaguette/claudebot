import SwiftUI

/// The one approval card, everywhere a bot asks for your OK (chat thread, Activity, a run): an ember-soft frame,
/// what it wants and why, the command, then Deny on the left and Allow (prominent) on the right. Once decided it
/// collapses to one line ("Allowed · rm -rf build") with a blur-replace and a haptic (success / medium impact).
///
///     ApprovalCard(title: "Allow this?", detail: a.reason, command: a.command, decision: .init(a)) { allow in
///         await lane.decide(a.id, allow: allow)
///     }
///
/// Inside a `List` row pass `framed: false` and give the row `.listRowBackground(Color.emberSoft)`.
struct ApprovalCard<Footer: View>: View {
    typealias Decision = ApprovalDecision

    let title: String
    var detail: String?
    /// Where it comes from, above the title (Activity: "Chat title · 2m").
    var context: String?
    var command: String?
    let decision: Decision
    var framed = true
    let decide: (Bool) async throws -> Void
    @ViewBuilder var footer: () -> Footer

    @Environment(\.accessibilityReduceMotion) private var reduce

    init(title: String, detail: String? = nil, context: String? = nil, command: String? = nil,
         decision: Decision, framed: Bool = true,
         decide: @escaping (Bool) async throws -> Void, @ViewBuilder footer: @escaping () -> Footer) {
        self.title = title; self.detail = detail; self.context = context; self.command = command
        self.decision = decision; self.framed = framed; self.decide = decide; self.footer = footer
    }

    var body: some View {
        Group {
            if decision.isDecided {
                decided.transition(.swap(reduce: reduce))
            } else {
                pending.transition(.swap(reduce: reduce))
            }
        }
        .modifier(ApprovalFrame(framed: framed, decided: decision.isDecided))
        .motion(Motion.lively, value: decision)
        .sensoryFeedback(.success, trigger: decision) { _, new in new == .allowed }
        .sensoryFeedback(.denied, trigger: decision) { _, new in new == .denied }
    }

    // MARK: pending

    private var pending: some View {
        VStack(alignment: .leading, spacing: Space.s) {
            if let context, !context.isEmpty {
                Text(context).font(.footnote).foregroundStyle(.secondary).lineLimit(1)
            }
            Label {
                Text(title).font(.headline).fixedSize(horizontal: false, vertical: true)
            } icon: {
                Image(systemName: "checkmark.shield.fill").foregroundStyle(Color.emberText)
            }
            .accessibilityAddTraits(.isHeader)
            if let detail, !detail.isEmpty {
                Text(detail).font(.subheadline).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            }
            if let command, !command.isEmpty { commandBox(command) }
            if case .failed(let why) = decision {
                Label(why, systemImage: "exclamationmark.triangle.fill").font(.footnote).foregroundStyle(Color.bad)
            }
            HStack(spacing: Space.s) {
                ActButton(action: { try await decide(false) }) {
                    Text("Deny").frame(maxWidth: .infinity)
                }
                .buttonStyle(.bordered)
                ActButton(action: { try await decide(true) }) {
                    Text("Allow").bold().frame(maxWidth: .infinity)
                }
                .emberProminent()
            }
            .controlSize(.large)
            .padding(.top, Space.xs)
            footer()
        }
    }

    /// The whole command, always: what you approve is exactly what you can read. A long one scrolls inside its box
    /// instead of being cut off, and characters that could hide or reorder text are shown as visible escapes.
    private func commandBox(_ command: String) -> some View {
        let shown = Self.visible(command)
        let long = shown.count > 600 || shown.split(whereSeparator: \.isNewline).count > 12
        return Group {
            if long {
                ScrollView {
                    commandText(shown)
                }
                .frame(maxHeight: 240)
                .scrollIndicators(.visible)
            } else {
                commandText(shown)
            }
        }
        .padding(10)
        .background(Color.surfaceSunk, in: .forge(Radius.field))
        .accessibilityLabel("Command")
        .accessibilityValue(shown)
    }

    private func commandText(_ text: String) -> some View {
        Text(verbatim: text)
            .font(.footnote.monospaced())
            .textSelection(.enabled)
            .frame(maxWidth: .infinity, alignment: .leading)
            .fixedSize(horizontal: false, vertical: true)
    }

    /// Control characters, bidirectional overrides, zero-width and line/paragraph separators made visible as
    /// `\u{…}`, so nothing in a command can be hidden from you or shown out of order. Newlines and tabs stay.
    static func visible(_ s: String) -> String {
        var out = ""
        for u in s.unicodeScalars {
            let v = u.value
            let hidden = (v < 0x20 && u != "\n" && u != "\t") || v == 0x7F || (0x80...0x9F).contains(v)
                || (0x200B...0x200F).contains(v) || (0x2028...0x202E).contains(v) || (0x2060...0x2069).contains(v)
                || v == 0xFEFF
            if hidden { out += "\\u{" + String(v, radix: 16, uppercase: true) + "}" } else { out.unicodeScalars.append(u) }
        }
        return out
    }

    // MARK: decided

    private var decided: some View {
        let allowed = decision == .allowed
        return HStack(alignment: .firstTextBaseline, spacing: Space.s) {
            Image(systemName: allowed ? "checkmark.circle.fill" : "xmark.circle.fill")
                .foregroundStyle(allowed ? Color.ok : Color.bad)
            (Text(allowed ? "Allowed" : "Denied").fontWeight(.semibold)
             + Text(verbatim: command.map { " · " + Self.visible($0) } ?? ""))
                .font(.subheadline)
                .lineLimit(1)
                .truncationMode(.tail)
            Spacer(minLength: 0)
        }
        .accessibilityElement(children: .combine)
    }
}

extension ApprovalCard where Footer == EmptyView {
    init(title: String, detail: String? = nil, context: String? = nil, command: String? = nil,
         decision: Decision, framed: Bool = true, decide: @escaping (Bool) async throws -> Void) {
        self.init(title: title, detail: detail, context: context, command: command, decision: decision,
                  framed: framed, decide: decide) { EmptyView() }
    }
}

/// Where an approval stands.
enum ApprovalDecision: Equatable, Sendable {
    case pending, allowed, denied
    /// Deciding failed; the buttons stay so you can try again.
    case failed(String)

    var isDecided: Bool { self == .allowed || self == .denied }
}

/// The card frame: ember-soft with an ember line while pending; plain surface with a hairline once decided.
private struct ApprovalFrame: ViewModifier {
    let framed: Bool
    let decided: Bool

    func body(content: Content) -> some View {
        if framed {
            content
                .padding(Space.m)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(decided ? Color.surface : Color.emberSoft, in: .forge(Radius.card))
                .overlay(RoundedRectangle.forge(Radius.card).strokeBorder(decided ? Color(.separator) : Color.emberLine, lineWidth: 1))
        } else {
            content.padding(.vertical, Space.xs)
        }
    }
}
