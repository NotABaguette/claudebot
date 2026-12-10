import UIKit
import UniformTypeIdentifiers
import ForgeCore

/// Files you attach to a message, made the way the web app makes them: images shrunk to a 1568 px long edge
/// (JPEG at 0.85 when they had to be shrunk; GIFs as they are), PDFs up to 10 MB, anything else as UTF-8 text up to
/// 300 KB. Photos in a format the server doesn't take (HEIC) are sent as JPEG.
enum AttachmentMaker {
    static func image(_ data: Data, name: String, type: UTType?) throws -> OutgoingAttachment {
        let mediaType = type?.preferredMIMEType ?? sniff(data)
        if mediaType == "image/gif" {
            return try OutgoingAttachment.image(name: name, mediaType: mediaType, data: data)
        }
        guard let image = UIImage(data: data) else { throw OutgoingAttachment.Problem.imageType(name) }
        let edge = CGFloat(OutgoingAttachment.imageEdge)
        let px = CGSize(width: image.size.width * image.scale, height: image.size.height * image.scale)
        let longest = max(px.width, px.height)
        if longest <= edge, OutgoingAttachment.imageTypes.contains(mediaType) {
            return try OutgoingAttachment.image(name: name, mediaType: mediaType, data: data)
        }
        let factor = min(1, edge / longest)
        let size = CGSize(width: (px.width * factor).rounded(), height: (px.height * factor).rounded())
        let format = UIGraphicsImageRendererFormat()
        format.scale = 1
        let resized = UIGraphicsImageRenderer(size: size, format: format).image { _ in image.draw(in: CGRect(origin: .zero, size: size)) }
        guard let jpeg = resized.jpegData(compressionQuality: 0.85) else { throw OutgoingAttachment.Problem.imageType(name) }
        let jpegName = (name as NSString).deletingPathExtension + ".jpg"
        return try OutgoingAttachment.image(name: jpegName, mediaType: "image/jpeg", data: jpeg)
    }

    /// A file picked in Files.
    static func file(at url: URL) throws -> OutgoingAttachment {
        let scoped = url.startAccessingSecurityScopedResource()
        defer { if scoped { url.stopAccessingSecurityScopedResource() } }
        let data = try Data(contentsOf: url)
        let name = url.lastPathComponent
        let type = UTType(filenameExtension: url.pathExtension)
        if let type, type.conforms(to: .image) {
            return try image(data, name: name, type: type)
        }
        return try OutgoingAttachment.file(name: name, mediaType: type?.preferredMIMEType ?? "text/plain", data: data)
    }

    private static func sniff(_ d: Data) -> String {
        let b = [UInt8](d.prefix(12))
        if b.starts(with: [0x89, 0x50, 0x4E, 0x47]) { return "image/png" }
        if b.starts(with: [0xFF, 0xD8, 0xFF]) { return "image/jpeg" }
        if b.starts(with: [0x47, 0x49, 0x46]) { return "image/gif" }
        if b.count >= 12, b[0...3] == [0x52, 0x49, 0x46, 0x46], b[8...11] == [0x57, 0x45, 0x42, 0x50] { return "image/webp" }
        return "image/heic"
    }
}
