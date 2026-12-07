import AVFoundation
import Speech
import Observation
import ForgeCore

/// On-device speech recognition. Calls `onFinal` once you stop talking.
@MainActor
final class SpeechInput {
    var onPartial: ((String) -> Void)?
    var onFinal: ((String) -> Void)?
    private(set) var isListening = false

    private let engine = AVAudioEngine()
    private var recognizer = SFSpeechRecognizer(locale: Locale.current) ?? SFSpeechRecognizer(locale: Locale(identifier: "en-US"))
    private var request: SFSpeechAudioBufferRecognitionRequest?
    private var task: SFSpeechRecognitionTask?
    private var silenceTimer: Task<Void, Never>?
    private var latest = ""
    var silence: Duration = .milliseconds(1200)

    static func authorize() async -> Bool {
        let speech = await withCheckedContinuation { c in
            SFSpeechRecognizer.requestAuthorization { c.resume(returning: $0 == .authorized) }
        }
        let mic = await AVAudioApplication.requestRecordPermission()
        return speech && mic
    }

    func start() throws {
        stop()
        guard let recognizer, recognizer.isAvailable else { throw SpeechError.unavailable }
        let session = AVAudioSession.sharedInstance()
        try session.setCategory(.playAndRecord, mode: .default, options: [.defaultToSpeaker, .allowBluetooth, .duckOthers])
        try session.setActive(true, options: .notifyOthersOnDeactivation)

        let req = SFSpeechAudioBufferRecognitionRequest()
        req.shouldReportPartialResults = true
        if recognizer.supportsOnDeviceRecognition { req.requiresOnDeviceRecognition = true }
        req.addsPunctuation = true
        request = req
        latest = ""

        let input = engine.inputNode
        let format = input.outputFormat(forBus: 0)
        input.removeTap(onBus: 0)
        input.installTap(onBus: 0, bufferSize: 1024, format: format) { buffer, _ in
            req.append(buffer)
        }
        engine.prepare()
        try engine.start()
        isListening = true

        task = recognizer.recognitionTask(with: req) { [weak self] result, error in
            Task { @MainActor in
                guard let self, self.isListening else { return }
                if let result {
                    self.latest = result.bestTranscription.formattedString
                    self.onPartial?(self.latest)
                    if result.isFinal { self.finish(); return }
                    self.armSilenceTimer()
                } else if error != nil {
                    self.finish()
                }
            }
        }
    }

    private func armSilenceTimer() {
        silenceTimer?.cancel()
        silenceTimer = Task { [weak self, silence] in
            try? await Task.sleep(for: silence)
            guard !Task.isCancelled else { return }
            self?.finish()
        }
    }

    private func finish() {
        guard isListening else { return }
        let text = latest.trimmingCharacters(in: .whitespacesAndNewlines)
        stop()
        if !text.isEmpty { onFinal?(text) }
    }

    func stop() {
        silenceTimer?.cancel()
        silenceTimer = nil
        if engine.isRunning { engine.stop() }
        engine.inputNode.removeTap(onBus: 0)
        request?.endAudio()
        task?.cancel()
        request = nil
        task = nil
        isListening = false
    }

    enum SpeechError: LocalizedError {
        case unavailable
        var errorDescription: String? { "Speech recognition isn't available right now." }
    }
}

/// Speaks replies sentence by sentence while they stream, in each bot's own voice.
@MainActor
final class SpeechOutput: NSObject, AVSpeechSynthesizerDelegate {
    private let synth = AVSpeechSynthesizer()
    var onIdle: (() -> Void)?
    var isSpeaking: Bool { synth.isSpeaking }

    override init() {
        super.init()
        synth.delegate = self
    }

    func speak(_ text: String, voice: AVSpeechSynthesisVoice?) {
        let u = AVSpeechUtterance(string: text)
        u.voice = voice
        u.rate = AVSpeechUtteranceDefaultSpeechRate * 1.08
        u.postUtteranceDelay = 0.05
        synth.speak(u)
    }

    func stop() { synth.stopSpeaking(at: .immediate) }

    nonisolated func speechSynthesizer(_ synthesizer: AVSpeechSynthesizer, didFinish utterance: AVSpeechUtterance) {
        Task { @MainActor in
            if !self.synth.isSpeaking { self.onIdle?() }
        }
    }

    /// A stable, distinct voice per bot (or the one picked in the bot editor).
    static func voice(for bot: Bot?) -> AVSpeechSynthesisVoice? {
        if let id = bot?.voice, let v = AVSpeechSynthesisVoice(identifier: id) { return v }
        let lang = AVSpeechSynthesisVoice.currentLanguageCode()
        let prefix = String(lang.prefix(2))
        let voices = AVSpeechSynthesisVoice.speechVoices()
            .filter { $0.language.hasPrefix(prefix) }
            .sorted { ($0.quality.rawValue, $0.identifier) > ($1.quality.rawValue, $1.identifier) }
        guard !voices.isEmpty else { return AVSpeechSynthesisVoice(language: lang) }
        let seed = (bot?.id ?? "").unicodeScalars.reduce(0) { ($0 &* 31 &+ Int($1.value)) & 0xFFFF }
        let best = voices.filter { $0.quality == voices[0].quality }
        return best[seed % best.count]
    }

    static func availableVoices() -> [AVSpeechSynthesisVoice] {
        let prefix = String(AVSpeechSynthesisVoice.currentLanguageCode().prefix(2))
        return AVSpeechSynthesisVoice.speechVoices().filter { $0.language.hasPrefix(prefix) }.sorted { $0.name < $1.name }
    }
}

/// Voice mode: listen → send → speak each bot's reply as it streams → listen again.
@MainActor
@Observable
final class VoiceSession {
    enum Phase: Equatable { case idle, listening, waiting, speaking(botId: String) }

    var phase: Phase = .idle
    var transcript = ""
    var error: String?

    @ObservationIgnored private let input = SpeechInput()
    @ObservationIgnored private let output = SpeechOutput()
    @ObservationIgnored private var chunkers: [String: SentenceChunker] = [:]
    @ObservationIgnored private weak var model: AppModel?
    @ObservationIgnored private var chatId = ""
    @ObservationIgnored private var active = false

    func start(model: AppModel, chatId: String) async {
        self.model = model
        self.chatId = chatId
        guard await SpeechInput.authorize() else {
            error = "Allow microphone and speech recognition in Settings to use voice mode."
            return
        }
        active = true
        input.onPartial = { [weak self] t in self?.transcript = t }
        input.onFinal = { [weak self] t in self?.send(t) }
        output.onIdle = { [weak self] in self?.resumeIfDone() }
        model.speech = { [weak self] botId, delta, done in self?.onBotSpeech(botId: botId, delta: delta, done: done) }
        listen()
    }

    func end() {
        active = false
        input.stop()
        output.stop()
        model?.speech = nil
        phase = .idle
        try? AVAudioSession.sharedInstance().setActive(false, options: .notifyOthersOnDeactivation)
    }

    /// Tap while a bot talks: stop it and listen.
    func interrupt() {
        output.stop()
        model?.stop(chatId: chatId)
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
        guard active, let model else { return }
        phase = .waiting
        chunkers.removeAll()
        model.send(chatId: chatId, text: text, spoken: true)
    }

    private func onBotSpeech(botId: String, delta: String, done: Bool) {
        guard active, let model else { return }
        if botId.isEmpty { resumeIfDone(); return }
        var chunker = chunkers[botId] ?? SentenceChunker()
        var sentences = chunker.feed(delta)
        if done { sentences += chunker.flush(); chunkers[botId] = nil } else { chunkers[botId] = chunker }
        guard !sentences.isEmpty else {
            if done { resumeIfDone() }
            return
        }
        let bot = model.bot(botId)
        let voice = SpeechOutput.voice(for: bot)
        for s in sentences { output.speak(s, voice: voice) }
        phase = .speaking(botId: botId)
    }

    private func resumeIfDone() {
        guard active, let model, !output.isSpeaking, !model.isBusy(chatId) else { return }
        listen()
    }
}
