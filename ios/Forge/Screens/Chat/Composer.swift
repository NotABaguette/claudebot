import SwiftUI
import PhotosUI
import UniformTypeIdentifiers
import ForgeCore

/// The message box: text (kept as a draft per chat), up to 5 attachments, dictation, and Send, or Stop while a
/// reply runs and the box is empty.
struct Composer: View {
    @Environment(AppModel.self) private var app
    let chatId: String
    let placeholder: String
    let running: Bool
    let disabled: Bool
    let onSend: (String, [OutgoingAttachment]) -> Void
    let onStop: () async throws -> Void

    @State private var text = ""
    @State private var files: [OutgoingAttachment] = []
    @State private var pickingPhotos = false
    @State private var photoItems: [PhotosPickerItem] = []
    @State private var importing = false
    @State private var dictation = Dictation()
    @FocusState private var focused: Bool

    private var empty: Bool { text.trimmed.isEmpty && files.isEmpty }

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            if running {
                Text("A reply is in progress. What you send now waits its turn.")
                    .font(.caption).foregroundStyle(.secondary)
            }
            if !files.isEmpty { chips }
            HStack(alignment: .bottom, spacing: 8) {
                attachMenu
                TextField(placeholder, text: $text, axis: .vertical)
                    .lineLimit(1...8)
                    .focused($focused)
                    .padding(.horizontal, 12).padding(.vertical, 8)
                    .background(Color(.secondarySystemBackground), in: RoundedRectangle(cornerRadius: 20, style: .continuous))
                    .disabled(disabled)
                micButton
                sendOrStop
            }
        }
        .padding(.horizontal, 12).padding(.top, 8).padding(.bottom, 8)
        .background(.bar)
        .onAppear { text = app.drafts[chatId] ?? "" }
        .onChange(of: text) { _, t in app.drafts[chatId] = t.isEmpty ? nil : t }
        .photosPicker(isPresented: $pickingPhotos, selection: $photoItems, maxSelectionCount: OutgoingAttachment.maxCount, matching: .images)
        .onChange(of: photoItems) { _, items in
            guard !items.isEmpty else { return }
            Task { await addPhotos(items) }
        }
        .fileImporter(isPresented: $importing, allowedContentTypes: [.image, .pdf, .text, .sourceCode, .json, .commaSeparatedText, .data], allowsMultipleSelection: true) { result in
            switch result {
            case .success(let urls): addFiles(urls)
            case .failure(let e): app.fail(e)
            }
        }
        .onDisappear { dictation.stop() }
    }

    private var chips: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 6) {
                ForEach(files) { f in
                    HStack(spacing: 4) {
                        Image(systemName: f.kind == .image ? "photo" : f.kind == .pdf ? "doc.richtext" : "doc.text")
                        Text(f.name).lineLimit(1)
                        Button { files.removeAll { $0.id == f.id } } label: { Image(systemName: "xmark.circle.fill") }
                            .buttonStyle(.plain)
                            .accessibilityLabel("Remove \(f.name)")
                    }
                    .font(.caption)
                    .padding(.horizontal, 8).padding(.vertical, 5)
                    .background(Color(.secondarySystemBackground), in: Capsule())
                }
            }
        }
    }

    private var attachMenu: some View {
        Menu {
            Button { pickingPhotos = true } label: { Label("Photos", systemImage: "photo.on.rectangle") }
            Button { importing = true } label: { Label("Files", systemImage: "folder") }
        } label: {
            Image(systemName: "paperclip").font(.title3).frame(width: 32, height: 36)
        }
        .disabled(disabled)
        .accessibilityLabel("Attach images, PDFs or text files")
    }

    private var micButton: some View {
        Button {
            if dictation.listening { dictation.stop() } else { Task { await dictation.start(into: $text) } }
        } label: {
            Image(systemName: dictation.listening ? "mic.fill" : "mic").font(.title3).frame(width: 30, height: 36)
                .foregroundStyle(dictation.listening ? Color.ember : Color.secondary)
        }
        .disabled(disabled)
        .accessibilityLabel(dictation.listening ? "Stop dictating" : "Dictate")
    }

    @ViewBuilder private var sendOrStop: some View {
        if running && empty {
            ActButton { try await onStop() } label: {
                Image(systemName: "stop.circle.fill").font(.system(size: 30))
            }
            .accessibilityLabel("Stop")
        } else {
            Button { send() } label: {
                Image(systemName: "arrow.up.circle.fill").font(.system(size: 30))
            }
            .disabled(disabled || empty)
            .accessibilityLabel("Send")
        }
    }

    private func send() {
        dictation.stop()
        onSend(text.trimmed, files)
        text = ""
        files = []
    }

    private func add(_ a: OutgoingAttachment) {
        guard files.count < OutgoingAttachment.maxCount else {
            app.show(OutgoingAttachment.Problem.tooMany.localizedDescription, kind: .error)
            return
        }
        files.append(a)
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
