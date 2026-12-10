import SwiftUI
import AVFoundation
import ForgeCore

/// Voice mode (iPhone only): listen, send what you said, read each bot's reply aloud as it streams, listen again.
@MainActor
@Observable
final class VoiceSession {
    enum Phase: Equatable { case idle, listening, waiting, speaking(String) }

    var phase: Phase = .idle
    var transcript = ""
    var error: String?

    @ObservationIgnored private let input = SpeechInput()
    @ObservationIgnored private let output = SpeechOutput()
    @ObservationIgnored private var chunkers: [String: SentenceChunker] = [:]
    @ObservationIgnored private weak var lane: ChatController?
    @ObservationIgnored private weak var app: AppModel?
    @ObservationIgnored private var active = false
    @ObservationIgnored private var roundDone = true

    func start(lane: ChatController, app: AppModel) async {
        self.lane = lane
        self.app = app
        guard await SpeechInput.authorize() else {
            error = "Allow microphone and speech recognition in Settings to use voice mode."
            return
        }
        active = true
        input.onPartial = { [weak self] t in self?.transcript = t }
        input.onFinal = { [weak self] t in self?.send(t) }
        output.onIdle = { [weak self] in self?.listenIfDone() }
        lane.onText = { [weak self] entryId, delta in self?.heard(entryId, delta, done: false) }
        lane.onFinished = { [weak self] entry, bot in self?.finished(entry, bot) }
        lane.onRoundDone = { [weak self] in
            self?.roundDone = true
            self?.listenIfDone()
        }
        listen()
    }

    func end() {
        active = false
        input.stop()
        output.stop()
        lane?.onText = nil
        lane?.onFinished = nil
        lane?.onRoundDone = nil
        phase = .idle
        try? AVAudioSession.sharedInstance().setActive(false, options: .notifyOthersOnDeactivation)
    }

    /// Tap while a bot talks: stop it and listen.
    func interrupt() {
        output.stop()
        chunkers.removeAll()
        if let lane { Task { try? await lane.stopReply() } }
        roundDone = true
        listen()
    }

    private func listen() {
        guard active else { return }
        transcript = ""
        do {
            try input.start()
            phase = .listening
        } catch {
            self.error = error.localizedDescription
            phase = .idle
        }
    }

    private func send(_ text: String) {
        guard active, let lane, !text.trimmed.isEmpty else { listen(); return }
        input.stop()
        phase = .waiting
        chunkers.removeAll()
        roundDone = false
        lane.send(text.trimmed)
    }

    @ObservationIgnored private var speakers: [String: String] = [:]

    private func heard(_ entryId: String, _ delta: String, done: Bool) {
        guard active else { return }
        var chunker = chunkers[entryId] ?? SentenceChunker()
        let sentences = chunker.feed(delta)
        chunkers[entryId] = chunker
        speak(sentences, botId: speakers[entryId] ?? botId(of: entryId))
    }

    private func finished(_ entry: Entry, _ bot: BotTag) {
        guard active else { return }
        speakers[entry.id] = bot.id
        var chunker = chunkers[entry.id] ?? SentenceChunker()
        let rest = chunker.flush()
        chunkers[entry.id] = nil
        speak(rest, botId: bot.id)
    }

    private func botId(of entryId: String) -> String? {
        lane?.state.items.first { $0.key == entryId }?.entry.botId
    }

    private func speak(_ sentences: [String], botId: String?) {
        guard !sentences.isEmpty else { return }
        let voice = SpeechOutput.voice(for: app?.bot(botId))
        for s in sentences { output.speak(s, voice: voice) }
        phase = .speaking(botId ?? "")
    }

    private func listenIfDone() {
        guard active, roundDone, !output.isSpeaking, phase != .listening else { return }
        listen()
    }
}

/// Splits streamed text into sentences to speak, without Markdown symbols.
struct SentenceChunker {
    private var buffer = ""

    mutating func feed(_ s: String) -> [String] {
        buffer += s
        var out: [String] = []
        while let r = buffer.range(of: #"(?<=[.!?…])\s+|\n+"#, options: .regularExpression) {
            let sentence = String(buffer[..<r.lowerBound])
            buffer = String(buffer[r.upperBound...])
            let s = Self.speakable(sentence)
            if !s.isEmpty { out.append(s) }
        }
        return out
    }

    mutating func flush() -> [String] {
        let s = Self.speakable(buffer)
        buffer = ""
        return s.isEmpty ? [] : [s]
    }

    static func speakable(_ s: String) -> String {
        var t = s.replacingOccurrences(of: #"\[([^\]]*)\]\([^)]*\)"#, with: "$1", options: .regularExpression)
        t = t.replacingOccurrences(of: #"[*_`#>|]"#, with: "", options: .regularExpression)
        t = t.replacingOccurrences(of: #"^\s*[-•]\s+"#, with: "", options: .regularExpression)
        return t.trimmed
    }
}

/// The voice mode sheet: what you're saying, who's talking, tap to interrupt.
struct VoiceModeView: View {
    @Environment(AppModel.self) private var app
    @Environment(\.dismiss) private var dismiss
    let lane: ChatController
    @State private var voice = VoiceSession()

    var body: some View {
        VStack(spacing: 28) {
            Spacer()
            ZStack {
                Circle().fill(Color.ember.opacity(0.15)).frame(width: 180, height: 180)
                Image(systemName: icon).font(.system(size: 64)).foregroundStyle(Color.ember)
                    .symbolEffect(.pulse, isActive: voice.phase != .idle)
            }
            .onTapGesture { voice.interrupt() }
            Text(status).font(.headline)
            Text(voice.transcript).font(.title3).multilineTextAlignment(.center).padding(.horizontal).frame(minHeight: 80)
            if let error = voice.error { Text(error).foregroundStyle(Color.bad).multilineTextAlignment(.center).padding(.horizontal) }
            Spacer()
            Button("End voice mode") { voice.end(); dismiss() }
                .buttonStyle(.borderedProminent)
                .padding(.bottom, 24)
        }
        .task { await voice.start(lane: lane, app: app) }
        .onDisappear { voice.end() }
    }

    private var icon: String {
        switch voice.phase {
        case .idle: "mic.slash"
        case .listening: "mic.fill"
        case .waiting: "ellipsis"
        case .speaking: "speaker.wave.2.fill"
        }
    }

    private var status: String {
        switch voice.phase {
        case .idle: "Not listening"
        case .listening: "Listening…"
        case .waiting: "Thinking…"
        case .speaking(let id): "\(app.bot(id)?.name ?? "A bot") is talking · tap to interrupt"
        }
    }
}
