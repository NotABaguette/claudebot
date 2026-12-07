import UIKit
import UniformTypeIdentifiers
import ForgeCore

/// Turns photos and files into message attachments sized for Claude.
enum AttachmentMaker {
    static let maxImageSide: CGFloat = 1568
    static let maxPDFBytes = 20 * 1024 * 1024
    static let maxTextBytes = 400_000

    static func image(_ data: Data, name: String = "image.jpg") -> Attachment? {
        guard let img = UIImage(data: data) else { return nil }
        let size = img.size
        let scale = min(1, maxImageSide / max(size.width, size.height, 1))
        let target = CGSize(width: (size.width * scale).rounded(), height: (size.height * scale).rounded())
        let format = UIGraphicsImageRendererFormat.default()
        format.scale = 1
        let resized = UIGraphicsImageRenderer(size: target, format: format).image { _ in
            img.draw(in: CGRect(origin: .zero, size: target))
        }
        guard let jpeg = resized.jpegData(compressionQuality: 0.8) else { return nil }
        return Attachment(kind: .image, name: name, mediaType: "image/jpeg", data: jpeg.base64EncodedString())
    }

    enum FileError: LocalizedError {
        case tooLarge(String), unsupported(String)
        var errorDescription: String? {
            switch self {
            case .tooLarge(let n): return "\(n) is too large to send."
            case .unsupported(let n): return "\(n) isn't a PDF, image or text file."
            }
        }
    }

    static func file(at url: URL) throws -> Attachment {
        let scoped = url.startAccessingSecurityScopedResource()
        defer { if scoped { url.stopAccessingSecurityScopedResource() } }
        let name = url.lastPathComponent
        let data = try Data(contentsOf: url)
        let type = UTType(filenameExtension: url.pathExtension)
        if type?.conforms(to: .pdf) == true {
            guard data.count <= maxPDFBytes else { throw FileError.tooLarge(name) }
            return Attachment(kind: .pdf, name: name, mediaType: "application/pdf", data: data.base64EncodedString())
        }
        if type?.conforms(to: .image) == true, let a = image(data, name: name) { return a }
        guard data.count <= maxTextBytes else { throw FileError.tooLarge(name) }
        guard let text = String(data: data, encoding: .utf8) else { throw FileError.unsupported(name) }
        return Attachment(kind: .text, name: name, mediaType: "text/plain", data: text)
    }

    static let fileTypes: [UTType] = [.pdf, .image, .plainText, .sourceCode, .json, .commaSeparatedText, .text, .xml, .yaml]
}

extension Attachment {
    var thumbnail: UIImage? {
        guard kind == .image, let d = Data(base64Encoded: data) else { return nil }
        return UIImage(data: d)
    }
}
