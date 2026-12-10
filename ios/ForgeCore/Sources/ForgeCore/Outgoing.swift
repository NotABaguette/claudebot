import Foundation

/// A file sent with a message (POST /chats/:id/messages), always base64, within the server's limits.
public struct OutgoingAttachment: Codable, Hashable, Sendable, Identifiable {
    public enum Kind: String, Codable, Sendable { case image, pdf, text }
    public var kind: Kind
    public var mediaType: String
    public var name: String
    /// base64
    public var data: String
    public var id: String { "\(name)-\(data.count)-\(data.prefix(16))" }
    public init(kind: Kind, mediaType: String, name: String, data: String) { self.kind = kind; self.mediaType = mediaType; self.name = name; self.data = data }

    public enum Problem: Error, LocalizedError, Equatable {
        case imageType(String), tooLarge(String), pdfTooLarge(String), textTooLarge(String), notText(String), tooMany
        public var errorDescription: String? {
            switch self {
            case .imageType(let n): "\(n): use PNG, JPEG, WebP or GIF"
            case .tooLarge(let n): "\(n) is too large"
            case .pdfTooLarge(let n): "\(n) is over 10 MB"
            case .textTooLarge(let n): "\(n) is over 300 KB"
            case .notText(let n): "\(n) isn't a text file"
            case .tooMany: "At most 5 attachments"
            }
        }
    }

    public static let maxCount = 5
    public static let imageTypes: Set<String> = ["image/png", "image/jpeg", "image/webp", "image/gif"]
    /// Longest edge an image is shrunk to before it is sent.
    public static let imageEdge = 1568

    /// An image already shrunk (the app does that with UIKit), checked against the server's limits.
    public static func image(name: String, mediaType: String, data: Data) throws -> OutgoingAttachment {
        guard imageTypes.contains(mediaType) else { throw Problem.imageType(name) }
        let b64 = data.base64EncodedString()
        guard b64.count <= 7_000_000 else { throw Problem.tooLarge(name) }
        return OutgoingAttachment(kind: .image, mediaType: mediaType, name: name, data: b64)
    }

    /// A PDF, or anything else as text.
    public static func file(name: String, mediaType: String, data: Data) throws -> OutgoingAttachment {
        if mediaType == "application/pdf" || name.lowercased().hasSuffix(".pdf") {
            guard data.count <= 10_000_000 else { throw Problem.pdfTooLarge(name) }
            return OutgoingAttachment(kind: .pdf, mediaType: "application/pdf", name: name, data: data.base64EncodedString())
        }
        guard data.count <= 300_000 else { throw Problem.textTooLarge(name) }
        guard !data.contains(0), String(data: data, encoding: .utf8) != nil else { throw Problem.notText(name) }
        return OutgoingAttachment(kind: .text, mediaType: "text/plain", name: name, data: data.base64EncodedString())
    }
}
