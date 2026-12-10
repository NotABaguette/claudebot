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
    /// Listening paused by you; replies are still read aloud.
    private(set) var muted = false

    var speaking: Bool {
        if case .speaking = phase { return true }
        return false
    }

    /// Pause or resume listening.
    func toggleMute() {
        muted.toggle()
        if muted {
            input.stop()
            if phase == .listening { phase = .idle }
            transcript = ""
        } else if roundDone, !output.isSpeaking {
            listen()
        }
    }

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
        guard !muted else {
            phase = .idle
            return
        }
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

/// Voice mode, full screen (it zooms out of the composer's voice button): a living orb, what you're saying, who's
/// talking, and at the bottom Mute and End (the FaceTime idiom). Tap the orb while a bot talks to interrupt it.
struct VoiceModeView: View {
    @Environment(AppModel.self) private var app
    @Environment(\.dismiss) private var dismiss
    @Environment(\.accessibilityReduceMotion) private var reduce
    let lane: ChatController
    @State private var voice = VoiceSession()
    @ScaledMetric(relativeTo: .largeTitle) private var orbSide: CGFloat = 200

    var body: some View {
        VStack(spacing: Space.xxl) {
            Spacer()
            orb
            Text(status)
                .font(.headline)
                .multilineTextAlignment(.center)
                .contentTransition(.opacity)
                .motion(Motion.snappy, value: voice.phase)
            Text(voice.transcript)
                .font(.title2)
                .multilineTextAlignment(.center)
                .contentTransition(.interpolate)
                .animation(Motion.resolved(Motion.smooth, reduce: reduce), value: voice.transcript)
                .padding(.horizontal, Space.xxl)
                .frame(minHeight: 100, alignment: .top)
                .accessibilityLabel(voice.transcript.isEmpty ? "" : "You said: \(voice.transcript)")
            if let error = voice.error {
                Label(error, systemImage: "exclamationmark.triangle.fill")
                    .font(.subheadline)
                    .foregroundStyle(Color.bad)
                    .multilineTextAlignment(.center)
                    .padding(.horizontal)
            }
            Spacer()
            controls.padding(.bottom, Space.xxl)
        }
        .frame(maxWidth: .infinity)
        .task { await voice.start(lane: lane, app: app) }
        .onDisappear { voice.end() }
        .sensoryFeedback(.start, trigger: voice.phase) { old, new in old != .listening && new == .listening }
        .sensoryFeedback(.impact(flexibility: .soft, intensity: 0.6), trigger: voice.speaking) { old, new in !old && new }
    }

    private var orb: some View {
        VoiceOrb(energy: energy)
            .frame(width: min(orbSide, 280), height: min(orbSide, 280))
            .overlay {
                Image(systemName: icon)
                    .font(.largeTitle.weight(.semibold))
                    .imageScale(.large)
                    .foregroundStyle(.white)
                    .shadow(color: .black.opacity(0.15), radius: 6, y: 2)
                    .contentTransition(.symbolEffect(.replace))
                    .symbolEffect(.variableColor.iterative, options: .repeating, isActive: voice.phase == .listening && !reduce)
                    .symbolEffect(.breathe, options: .repeating, isActive: voice.phase == .waiting && !reduce)
            }
            .contentShape(Circle())
            .onTapGesture { if voice.speaking { voice.interrupt() } }
            .accessibilityElement(children: .ignore)
            .accessibilityLabel(status)
            .accessibilityHint(voice.speaking ? "Double-tap to interrupt" : "")
            .accessibilityAddTraits(voice.speaking ? .isButton : [])
            .accessibilityAction { if voice.speaking { voice.interrupt() } }
            .accessibilityAction(named: "Interrupt") { voice.interrupt() }
    }

    private var controls: some View {
        HStack(spacing: 56) {
            VStack(spacing: Space.s) {
                Button { voice.toggleMute() } label: {
                    Image(systemName: voice.muted ? "mic.slash.fill" : "mic.fill")
                        .font(.title2.weight(.semibold))
                        .foregroundStyle(voice.muted ? Color.black : Color.primary)
                        .contentTransition(.symbolEffect(.replace))
                        .frame(width: 64, height: 64)
                        .background(voice.muted ? Color.white : Color(.tertiarySystemFill), in: Circle())
                        .overlay(Circle().strokeBorder(Color(.separator).opacity(voice.muted ? 0.6 : 0), lineWidth: 0.5))
                }
                .buttonStyle(.plain)
                .accessibilityLabel(voice.muted ? "Unmute" : "Mute")
                .accessibilityHint("Pauses listening; replies are still read aloud")
                Text(voice.muted ? "Unmute" : "Mute").font(.caption).foregroundStyle(.secondary)
                    .accessibilityHidden(true)
            }
            VStack(spacing: Space.s) {
                Button {
                    voice.end()
                    dismiss()
                } label: {
                    Image(systemName: "xmark")
                        .font(.title2.weight(.bold))
                        .foregroundStyle(.white)
                        .frame(width: 64, height: 64)
                        .background(Color.red, in: Circle())
                }
                .buttonStyle(.plain)
                .accessibilityLabel("End voice mode")
                Text("End").font(.caption).foregroundStyle(.secondary)
                    .accessibilityHidden(true)
            }
        }
        .motion(Motion.snappy, value: voice.muted)
        .sensoryFeedback(.selection, trigger: voice.muted)
    }

    /// How alive the orb is: still when idle, slow while listening or thinking, faster while a bot speaks.
    private var energy: Double {
        switch voice.phase {
        case .idle: 0
        case .listening: 0.45
        case .waiting: 0.3
        case .speaking: 1
        }
    }

    private var icon: String {
        if voice.muted { return "mic.slash.fill" }
        switch voice.phase {
        case .idle: return "mic.slash"
        case .listening: return "waveform"
        case .waiting: return "ellipsis"
        case .speaking: return "speaker.wave.2.fill"
        }
    }

    private var status: String {
        if voice.muted { return "Muted" }
        switch voice.phase {
        case .idle: return "Not listening"
        case .listening: return "Listening…"
        case .waiting: return "Thinking…"
        case .speaking(let id): return "\(app.bot(id)?.name ?? "A bot") is talking · tap to interrupt"
        }
    }
}

/// The voice mode orb: an ember mesh gradient whose inner points drift. Its speed and reach ease toward `energy`
/// (0 still, 1 lively); under Reduce Motion it is a still gradient.
private struct VoiceOrb: View {
    let energy: Double
    @Environment(\.accessibilityReduceMotion) private var reduce
    @State private var clock = OrbClock()

    private static let colors: [Color] = [
        .emberSoft, Color(hex: "FFB36B"), .emberSoft,
        Color(hex: "FFB36B"), .ember, Color(hex: "FFB36B"),
        .ember, .emberFill, .ember,
    ]

    var body: some View {
        TimelineView(.animation(minimumInterval: nil, paused: reduce)) { ctx in
            let (phase, reach) = clock.tick(ctx.date.timeIntervalSinceReferenceDate, energy: reduce ? 0 : energy)
            MeshGradient(width: 3, height: 3, points: Self.points(phase: phase, reach: reach), colors: Self.colors)
        }
        .clipShape(Circle())
        .overlay(Circle().strokeBorder(.white.opacity(0.25), lineWidth: 1))
        .shadow(color: Color.ember.opacity(0.35), radius: 28, y: 6)
        .accessibilityHidden(true)
    }

    private static func points(phase: Double, reach: Double) -> [SIMD2<Float>] {
        func w(_ offset: Double) -> Float { Float(sin(phase + offset) * reach * 0.14) }
        return [
            [0, 0], [0.5 + w(0), 0], [1, 0],
            [0, 0.5 + w(1.3)], [0.5 + w(2.1), 0.5 + w(0.7)], [1, 0.5 + w(2.9)],
            [0, 1], [0.5 + w(3.7), 1], [1, 1],
        ]
    }
}

/// Integrates the orb's drift so a change of speed never jumps, and eases its reach toward the target.
private final class OrbClock {
    private var last: Double?
    private var phase = 0.0
    private var reach = 0.0

    func tick(_ t: Double, energy: Double) -> (Double, Double) {
        let dt = min(max(t - (last ?? t), 0), 0.1)
        last = t
        reach += (energy - reach) * min(1, dt * 3)
        phase += dt * (0.8 + 2.2 * reach)
        return (phase, reach)
    }
}
