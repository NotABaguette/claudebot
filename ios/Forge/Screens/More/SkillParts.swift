import SwiftUI
import UIKit
import ForgeCore

// Pieces the Learning and Skills screens share.

/// A file's text as it is, in a monospaced block (the web app's code-block): what a skill or a memory says, before
/// you keep it. Long text scrolls inside the block.
struct SkillCodeBlock: View {
    let text: String

    private var isLong: Bool {
        text.count > 4000 || text.reduce(0) { $1 == "\n" ? $0 + 1 : $0 } > 30
    }

    var body: some View {
        Group {
            if isLong {
                ScrollView(.vertical) { content }
                    .frame(height: 360)
            } else {
                content
            }
        }
        .background(Color.surfaceSunk, in: .forge(Radius.field))
    }

    private var content: some View {
        Text(verbatim: text)
            .font(.footnote.monospaced())
            .textSelection(.enabled)
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.horizontal, 12)
            .padding(.vertical, 10)
    }
}

/// The tool servers a repository mentions. They're only listed: you add the ones you want as connections.
struct SkillServersBlock: View {
    let servers: [SkillPackServer]

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("It also mentions these tool servers. Add the ones you want in Settings → Connections:")
                .font(.footnote)
            ForEach(servers) { (s: SkillPackServer) in
                VStack(alignment: .leading, spacing: 2) {
                    Text(verbatim: s.name).font(.footnote.monospaced().bold())
                    if !s.target.isEmpty {
                        Text(verbatim: s.target)
                            .font(.caption.monospaced())
                            .foregroundStyle(.secondary)
                            .textSelection(.enabled)
                    }
                    if let note = s.note, !note.isEmpty {
                        Text(note).font(.caption).foregroundStyle(.secondary)
                    }
                }
            }
        }
        .padding(.horizontal, Space.m)
        .padding(.vertical, 10)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color.emberSoft, in: .forge(Radius.field))
    }
}

/// A small glyph on a tile, for an entry without a bot (✨ a skill, 🧠 a memory).
struct LearningGlyph: View {
    let systemName: String
    /// Scales with text like an avatar of the same size.
    @ScaledMetric(relativeTo: .body) private var scale: CGFloat = 1

    var body: some View {
        let side = Avatar.Size.sm.side * min(scale, 1.35)
        Image(systemName: systemName)
            .symbolRenderingMode(.hierarchical)
            .font(.caption.weight(.semibold))
            .foregroundStyle(.secondary)
            .frame(width: side, height: side)
            .background(Color(.tertiarySystemFill), in: .forge(side * 0.3))
            .accessibilityHidden(true)
    }
}
