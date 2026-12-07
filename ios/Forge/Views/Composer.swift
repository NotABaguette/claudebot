import SwiftUI
import UIKit
import PhotosUI
import ForgeCore

struct Composer: View {
    @Environment(AppModel.self) private var model
    let chatId: String
    var onVoice: () -> Void

    @State private var text = ""
    @State private var attachments: [Attachment] = []
    @State private var photoItems: [PhotosPickerItem] = []
    @State private var showFiles = false
    @State private var showPhotos = false
    @FocusState private var focused: Bool

    var body: some View {
        let members = model.members(of: chatId)
        let isGroup = members.count > 1
        let busy = model.isBusy(chatId)
        let suggestions = isGroup ? Mentions.suggestions(for: text, bots: members) : []

        VStack(spacing: 8) {
            if !suggestions.isEmpty {
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack {
                        ForEach(suggestions, id: \.self) { name in
                            Button {
                                text = Mentions.complete(text, with: name)
                            } label: {
                                Text("\(members.first { $0.name == name }?.emoji ?? "👥") @\(name)")
                                    .font(.subheadline)
                                    .padding(.horizontal, 10).padding(.vertical, 6)
                                    .background(.tint.opacity(0.15), in: Capsule())
                            }
                            .buttonStyle(.plain)
                        }
                    }
                    .padding(.horizontal)
                }
            }
            if !attachments.isEmpty {
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack {
                        ForEach(Array(attachments.enumerated()), id: \.offset) { i, a in
                            ZStack(alignment: .topTrailing) {
                                AttachmentView(attachment: a).frame(maxHeight: 70)
                                Button { attachments.remove(at: i) } label: {
                                    Image(systemName: "xmark.circle.fill").symbolRenderingMode(.palette).foregroundStyle(.white, .black.opacity(0.6))
                                }
                                .offset(x: 6, y: -6)
                            }
                        }
                    }
                    .padding(.horizontal)
                    .padding(.top, 6)
                }
            }
            HStack(alignment: .bottom, spacing: 8) {
                Menu {
                    Button { showPhotos = true } label: { Label("Photos", systemImage: "photo") }
                    Button { showFiles = true } label: { Label("Files", systemImage: "doc") }
                    if members.count == 1, let bot = members.first {
                        Section("Mode") {
                            ForEach(Mode.allCases) { m in
                                Button { model.setMode(m, botId: bot.id) } label: {
                                    if bot.mode == m { Label(m.label, systemImage: "checkmark") } else { Text(m.label) }
                                }
                            }
                        }
                    }
                } label: {
                    Image(systemName: "plus").font(.title3.weight(.medium))
                        .frame(width: 36, height: 36)
                        .background(.quaternary, in: Circle())
                }

                TextField(isGroup ? "Message the team, @ to mention" : "Message", text: $text, axis: .vertical)
                    .lineLimit(1...6)
                    .focused($focused)
                    .padding(.horizontal, 14).padding(.vertical, 9)
                    .background(Color(.secondarySystemBackground), in: RoundedRectangle(cornerRadius: 20))

                if busy {
                    Button { model.stop(chatId: chatId) } label: {
                        Image(systemName: "stop.fill").font(.body.weight(.bold))
                            .frame(width: 36, height: 36)
                            .foregroundStyle(.white)
                            .background(Color.primary, in: Circle())
                    }
                } else if text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty && attachments.isEmpty {
                    Button(action: onVoice) {
                        Image(systemName: "waveform").font(.body.weight(.semibold))
                            .frame(width: 36, height: 36)
                            .background(.quaternary, in: Circle())
                    }
                } else {
                    Button(action: send) {
                        Image(systemName: "arrow.up").font(.body.weight(.bold))
                            .frame(width: 36, height: 36)
                            .foregroundStyle(.white)
                            .background(Color.accentColor, in: Circle())
                    }
                }
            }
            .padding(.horizontal)
            .padding(.bottom, 8)
        }
        .padding(.top, 8)
        .background(.bar)
        .photosPicker(isPresented: $showPhotos, selection: $photoItems, maxSelectionCount: 4, matching: .images)
        .onChange(of: photoItems) { _, items in
            guard !items.isEmpty else { return }
            Task {
                for item in items {
                    if let data = try? await item.loadTransferable(type: Data.self), let a = AttachmentMaker.image(data) {
                        attachments.append(a)
                    }
                }
                photoItems = []
            }
        }
        .fileImporter(isPresented: $showFiles, allowedContentTypes: AttachmentMaker.fileTypes, allowsMultipleSelection: true) { result in
            switch result {
            case .success(let urls):
                for url in urls {
                    do { attachments.append(try AttachmentMaker.file(at: url)) } catch { model.show(error) }
                }
            case .failure(let error):
                model.show(error)
            }
        }
    }

    private func send() {
        model.send(chatId: chatId, text: text, attachments: attachments)
        text = ""
        attachments = []
    }
}
