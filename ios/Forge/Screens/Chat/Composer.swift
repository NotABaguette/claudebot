import SwiftUI
import PhotosUI
import UniformTypeIdentifiers
import ForgeCore

/// The message box, laid out the way Messages does it: `[+] [ field … (mic) ] [action]`, every target 44 pt.
/// The text is kept as a draft per chat; up to 5 attachments show as thumbnails above the field; dictation sits
/// inside the field while it has focus. One trailing button morphs between voice mode (empty box), send (something
/// typed) and stop (a reply running, empty box). While a reply runs, what you send joins the queue.
struct Composer: View {
    @Environment(AppModel.self) private var app
    @Environment(\.accessibilityReduceMotion) private var reduce
    @Environment(\.dynamicTypeSize) private var typeSize
    let chatId: String
    let placeholder: String
    let running: Bool
    /// Messages waiting their turn.
    var queued = 0
    let onSend: (String, [OutgoingAttachment]) -> Void
    let onStop: () async throws -> Void
    let onVoice: () -> Void

    @State private var text = ""
    @State private var files: [OutgoingAttachment] = []
    @State private var thumbs: [String: UIImage] = [:]
    @State private var pickingPhotos = false
    @State private var photoItems: [PhotosPickerItem] = []
    @State private var importing = false
    @State private var dictation = Dictation()
    @State private var sendCount = 0
    @State private var stopping = false
    @State private var stopFailures = 0
    @FocusState private var focused: Bool

    private enum Action: Equatable { case voice, send, stop }

    private var empty: Bool { text.trimmed.isEmpty && files.isEmpty }
    private var action: Action { !empty ? .send : running ? .stop : .voice }

    private static let fileTypes: [UTType] = [.plainText, .pdf, .image, .json, .commaSeparatedText, .sourceCode]
        + [UTType("net.daringfireball.markdown")].compactMap { $0 }

    var body: some View {
        VStack(alignment: .leading, spacing: Space.s) {
            if queued > 0 {
                Pill("\(queued) queued", icon: "clock")
                    .contentTransition(.numericText(value: Double(queued)))
                    .accessibilityLabel("\(queued) message\(queued == 1 ? "" : "s") waiting their turn")
                    .transition(.opacity)
            }
            if !files.isEmpty {
                tray.transition(reduce ? .opacity : .move(edge: .bottom).combined(with: .opacity))
            }
            controls
        }
        .barPadding()
        .motion(Motion.snappy, value: queued)
        .onAppear { text = app.drafts[chatId] ?? "" }
        .onChange(of: text) { _, t in app.drafts[chatId] = t.isEmpty ? nil : t }
        .photosPicker(isPresented: $pickingPhotos, selection: $photoItems, maxSelectionCount: OutgoingAttachment.maxCount, matching: .images)
        .onChange(of: photoItems) { _, items in
            guard !items.isEmpty else { return }
            Task { await addPhotos(items) }
        }
        .fileImporter(isPresented: $importing, allowedContentTypes: Self.fileTypes, allowsMultipleSelection: true) { result in
            switch result {
            case .success(let urls): addFiles(urls)
            case .failure(let e): app.fail(e)
            }
        }
        .onDisappear { dictation.stop() }
    }

    // MARK: the row

    @ViewBuilder private var controls: some View {
        if #available(iOS 26, *) {
            GlassEffectContainer(spacing: Space.s) { row }
        } else {
            row
        }
    }

    private var row: some View {
        HStack(alignment: .bottom, spacing: Space.s) {
            attachMenu
            field
            actionButton
        }
    }

    private var attachMenu: some View {
        Menu {
            Button { pickingPhotos = true } label: { Label("Photos", systemImage: "photo.on.rectangle") }
            Button { importing = true } label: { Label("Files", systemImage: "folder") }
        } label: {
            Image(systemName: "plus")
                .font(.title3.weight(.medium))
                .foregroundStyle(.secondary)
                .frame(width: 44, height: 44)
                .contentShape(Circle())
        }
        .modifier(ComposerSurface(shape: Circle(), fill: nil))
        .accessibilityLabel("Attach")
        .accessibilityHint("Images, PDFs or text files, up to \(OutgoingAttachment.maxCount)")
    }

    private var field: some View {
        HStack(alignment: .bottom, spacing: 0) {
            TextField(running ? "Add to the queue…" : placeholder, text: $text, axis: .vertical)
                .lineLimit(typeSize.isAccessibilitySize ? 1...4 : 1...6)
                .focused($focused)
                .padding(.leading, 14)
                .padding(.trailing, focused || dictation.listening ? 0 : 14)
                .padding(.vertical, 11)
                .frame(minHeight: 44)
            if focused || dictation.listening {
                micButton.transition(.opacity.combined(with: .scale(scale: 0.8)))
            }
        }
        .modifier(ComposerSurface(shape: RoundedRectangle.forge(Radius.bubble), fill: Color.surface))
        .motion(Motion.snappy, value: focused || dictation.listening)
    }

    private var micButton: some View {
        Button {
            if dictation.listening { dictation.stop() } else { Task { await dictation.start(into: $text) } }
        } label: {
            Image(systemName: dictation.listening ? "mic.fill" : "mic")
                .font(.body.weight(.medium))
                .foregroundStyle(dictation.listening ? Color.emberText : Color.secondary)
                .symbolEffect(.variableColor.iterative, options: .repeating, isActive: dictation.listening && !reduce)
                .contentTransition(.symbolEffect(.replace))
                .frame(width: 44, height: 44)
                .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .sensoryFeedback(.start, trigger: dictation.listening) { old, new in !old && new }
        .sensoryFeedback(.stop, trigger: dictation.listening) { old, new in old && !new }
        .accessibilityLabel(dictation.listening ? "Stop dictating" : "Dictate")
    }

    private var actionButton: some View {
        let a = action
        return Button { perform(a) } label: {
            Image(systemName: a == .send ? "arrow.up.circle.fill" : a == .stop ? "stop.circle.fill" : "waveform.circle.fill")
                .font(.title)
                .symbolRenderingMode(.palette)
                .foregroundStyle(Color.onEmber, a == .voice ? Color.primary : Color.emberFill)
                .contentTransition(.symbolEffect(.replace.magic(fallback: .downUp)))
                .symbolEffect(.bounce.up, value: sendCount)
                .frame(width: 44, height: 44)
                .contentShape(Circle())
        }
        .buttonStyle(.plain)
        .disabled(a == .stop && stopping)
        .keyboardShortcut(a == .send ? KeyboardShortcut(.return, modifiers: .command) : nil)
        .zoomSource(id: "voice")
        .motion(Motion.snappy, value: a)
        .sensoryFeedback(.send, trigger: sendCount)
        .sensoryFeedback(.error, trigger: stopFailures)
        .accessibilityLabel(a == .send ? "Send" : a == .stop ? "Stop reply" : "Voice mode")
        .accessibilityHint(a == .voice ? "Talk with the bots and hear their replies" : "")
    }

    // MARK: attachments

    private var tray: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: Space.s) {
                ForEach(files) { f in
                    thumbnail(f)
                        .transition(reduce ? .opacity : .scale(scale: 0.6).combined(with: .opacity))
                }
            }
            .padding(.top, Space.s)
            .padding(.trailing, Space.s)
        }
        .scrollClipDisabled()
    }

    private func thumbnail(_ f: OutgoingAttachment) -> some View {
        ZStack {
            Color.surface
            if let image = thumbs[f.id] {
                Image(uiImage: image).resizable().scaledToFill()
            } else {
                VStack(spacing: 2) {
                    Image(systemName: f.kind == .pdf ? "doc.richtext" : f.kind == .image ? "photo" : "doc.text")
                        .font(.title3)
                    Text((f.name as NSString).pathExtension.uppercased())
                        .font(.caption2.weight(.semibold))
                        .lineLimit(1)
                }
                .foregroundStyle(.secondary)
            }
        }
        .frame(width: 56, height: 56)
        .clipShape(.forge(12))
        .overlay(RoundedRectangle.forge(12).strokeBorder(Color(.separator).opacity(0.5), lineWidth: 0.5))
        .overlay(alignment: .topTrailing) {
            Button { remove(f) } label: {
                Image(systemName: "xmark.circle.fill")
                    .font(.body)
                    .symbolRenderingMode(.palette)
                    .foregroundStyle(.white, Color.black.opacity(0.65))
                    .frame(width: 44, height: 44)
                    .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .offset(x: 16, y: -16)
            .accessibilityLabel("Remove \(f.name)")
        }
        .accessibilityElement(children: .contain)
        .accessibilityLabel(f.name)
    }

    // MARK: what it does

    private func perform(_ a: Action) {
        switch a {
        case .send: send()
        case .voice:
            focused = false
            onVoice()
        case .stop:
            stopping = true
            Task {
                do { try await onStop() } catch {
                    if !(error is CancellationError) { stopFailures += 1 }
                    app.fail(error)
                }
                stopping = false
            }
        }
    }

    private func send() {
        guard !empty else { return }
        dictation.stop()
        onSend(text.trimmed, files)
        sendCount += 1
        text = ""
        withMotion(Motion.lively) {
            files = []
            thumbs = [:]
        }
    }

    private func remove(_ f: OutgoingAttachment) {
        withMotion(Motion.lively) {
            files.removeAll { $0.id == f.id }
            thumbs[f.id] = nil
        }
    }

    private func add(_ a: OutgoingAttachment) {
        guard files.count < OutgoingAttachment.maxCount else {
            app.show(OutgoingAttachment.Problem.tooMany.localizedDescription, kind: .error)
            return
        }
        guard !files.contains(where: { $0.id == a.id }) else { return }
        if a.kind == .image, let data = Data(base64Encoded: a.data), let image = UIImage(data: data) {
            thumbs[a.id] = image.preparingThumbnail(of: CGSize(width: 168, height: 168)) ?? image
        }
        withMotion(Motion.lively) { files.append(a) }
    }

    private func addPhotos(_ items: [PhotosPickerItem]) async {
        for (i, item) in items.enumerated() {
            do {
                guard let data = try await item.loadTransferable(type: Data.self) else { continue }
                let type = item.supportedContentTypes.first
                let ext = type?.preferredFilenameExtension ?? "jpg"
                add(try AttachmentMaker.image(data, name: "photo-\(i + 1).\(ext)", type: type))
            } catch {
                app.fail(error)
            }
        }
        photoItems = []
    }

    private func addFiles(_ urls: [URL]) {
        for url in urls {
            do { add(try AttachmentMaker.file(at: url)) } catch { app.fail(error) }
        }
    }
}

/// The surface of a composer control: interactive glass on iOS 26 (the bar has no background there), the given
/// fill on iOS 18 (inside the `.bar` material).
private struct ComposerSurface<S: Shape>: ViewModifier {
    let shape: S
    let fill: Color?

    func body(content: Content) -> some View {
        if #available(iOS 26, *) {
            content.glassEffect(.regular.interactive(), in: shape)
        } else if let fill {
            content.background(fill, in: shape)
        } else {
            content
        }
    }
}

/// Speech to text into the message box (on the device).
@MainActor
@Observable
final class Dictation {
    private(set) var listening = false
    @ObservationIgnored private let input = SpeechInput()

    func start(into text: Binding<String>) async {
        guard await SpeechInput.authorize() else { return }
        let prefix = text.wrappedValue.isEmpty ? "" : text.wrappedValue + " "
        input.onPartial = { t in text.wrappedValue = prefix + t }
        input.onFinal = { [weak self] t in
            text.wrappedValue = prefix + t
            self?.stop()
        }
        do {
            try input.start()
            listening = true
        } catch {
            listening = false
        }
    }

    func stop() {
        guard listening else { return }
        input.stop()
        listening = false
    }
}
