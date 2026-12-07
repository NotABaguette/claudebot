import SwiftUI
import ForgeCore

/// Hands-free: talk, and each bot answers in its own voice.
struct VoiceView: View {
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    let chatId: String
    @State private var session = VoiceSession()

    var body: some View {
        VStack(spacing: 28) {
            HStack {
                Text(model.chat(chatId)?.info.title ?? "").font(.headline)
                Spacer()
                Button { session.end(); dismiss() } label: {
                    Image(systemName: "xmark").font(.title3.bold()).padding(10).background(.quaternary, in: Circle())
                }
            }
            Spacer()
            orb
                .onTapGesture { if case .speaking = session.phase { session.interrupt() } }
            Text(caption).font(.title3.weight(.semibold)).multilineTextAlignment(.center)
            Text(session.transcript.isEmpty ? " " : session.transcript)
                .font(.body).foregroundStyle(.secondary).multilineTextAlignment(.center).lineLimit(4)
                .frame(minHeight: 80, alignment: .top)
            if let error = session.error {
                Text(error).font(.callout).foregroundStyle(.red).multilineTextAlignment(.center)
            }
            Spacer()
            if let last = model.liveReplies(in: chatId).last, !last.text.isEmpty {
                Text(last.text).font(.footnote).foregroundStyle(.secondary).lineLimit(3)
            }
        }
        .padding(24)
        .task { await session.start(model: model, chatId: chatId) }
        .onDisappear { session.end() }
    }

    private var speakingBot: Bot? {
        if case .speaking(let id) = session.phase { return model.bot(id) }
        return nil
    }

    private var caption: String {
        switch session.phase {
        case .idle: return "Starting…"
        case .listening: return "Listening"
        case .waiting: return "Thinking"
        case .speaking: return "\(speakingBot?.name ?? "Bot") is speaking · tap to interrupt"
        }
    }

    private var orb: some View {
        let active: Bool = {
            if case .idle = session.phase { return false }
            return true
        }()
        return ZStack {
            Circle()
                .fill(.tint.opacity(0.18))
                .frame(width: 220, height: 220)
                .scaleEffect(active ? 1.06 : 0.94)
                .animation(.easeInOut(duration: 0.9).repeatForever(autoreverses: true), value: active)
            Circle().fill(.tint.opacity(0.35)).frame(width: 150, height: 150)
            Text(speakingBot?.emoji ?? (session.phase == .listening ? "🎙️" : "⚒️")).font(.system(size: 64))
        }
    }
}
