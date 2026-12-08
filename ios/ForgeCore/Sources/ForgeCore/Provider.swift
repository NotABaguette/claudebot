import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

/// Which API the server's model calls go to. The server always speaks Claude's API to its callers and
/// translates for OpenAI-compatible endpoints.
public enum ProviderKind: String, Codable, Sendable, CaseIterable, Identifiable {
    case anthropic, openai
    public var id: String { rawValue }
    public var label: String { self == .anthropic ? "Anthropic-compatible" : "OpenAI-compatible" }
}

/// The provider's model name for each tier. Empty means "Claude's own model for that tier" (Anthropic only).
public struct TierModels: Codable, Sendable, Equatable {
    public var fast: String
    public var build: String
    public var deep: String
    public init(fast: String = "", build: String = "", deep: String = "") {
        self.fast = fast; self.build = build; self.deep = deep
    }
    public var isComplete: Bool { ![fast, build, deep].contains { $0.trimmingCharacters(in: .whitespaces).isEmpty } }
}

/// What `GET /settings/provider` returns. The key itself never comes back.
public struct ProviderSettings: Codable, Sendable, Equatable {
    public var kind: ProviderKind
    public var baseUrl: String
    public var models: TierModels
    public var hasKey: Bool
    /// A Claude subscription token is set for Claude Code on the team machines.
    public var subscription: Bool
    /// The server accepts http and private-network URLs (FORGE_ALLOW_PRIVATE_PROVIDER=1).
    public var allowPrivate: Bool

    /// Ready-made starting points for the form; the user can edit everything.
    public static let presets: [ProviderPreset] = [
        ProviderPreset(name: "Anthropic", kind: .anthropic, baseUrl: "https://api.anthropic.com"),
        ProviderPreset(name: "OpenAI", kind: .openai, baseUrl: "https://api.openai.com/v1"),
        ProviderPreset(name: "OpenRouter", kind: .openai, baseUrl: "https://openrouter.ai/api/v1"),
        ProviderPreset(name: "Ollama (your network)", kind: .openai, baseUrl: "http://192.168.1.10:11434/v1"),
    ]
}

public struct ProviderPreset: Sendable, Identifiable {
    public var name: String
    public var kind: ProviderKind
    public var baseUrl: String
    public var id: String { name }
}

/// The provider as `/health` reports it.
public struct ProviderInfo: Decodable, Sendable, Equatable {
    public var kind: ProviderKind
    public var host: String
    public var models: TierModels

    public var summary: String {
        var names: [String] = []
        for n in [models.fast, models.build, models.deep] where !n.isEmpty && !names.contains(n) { names.append(n) }
        let what = kind == .anthropic && host == "api.anthropic.com" ? "Claude" : host
        return names.isEmpty ? what : "\(what) · \(names.joined(separator: ", "))"
    }
}

extension BackendClient {
    public func providerSettings() async throws -> ProviderSettings { try await send("GET", "settings/provider") }

    /// The server makes one tiny test call with the Fast model before saving. Leave `apiKey` empty to keep the
    /// saved key (only allowed when the host doesn't change).
    @discardableResult
    public func setProvider(kind: ProviderKind, baseUrl: String, apiKey: String?, models: TierModels) async throws -> ProviderSettings {
        var body: [String: JSONValue] = [
            "kind": .string(kind.rawValue),
            "baseUrl": .string(baseUrl.trimmingCharacters(in: .whitespacesAndNewlines)),
            "models": .object(["fast": .string(models.fast.trimmed), "build": .string(models.build.trimmed), "deep": .string(models.deep.trimmed)]),
        ]
        if let k = apiKey?.trimmingCharacters(in: .whitespacesAndNewlines), !k.isEmpty { body["apiKey"] = .string(k) }
        return try await send("PUT", "settings/provider", json: JSONValue.object(body))
    }

    /// A token from `claude setup-token`, used only by Claude Code on the team machines.
    @discardableResult
    public func setSubscription(token: String) async throws -> ProviderSettings {
        try await send("PUT", "settings/subscription", json: ["token": token.trimmingCharacters(in: .whitespacesAndNewlines)])
    }

    @discardableResult
    public func removeSubscription() async throws -> ProviderSettings { try await send("DELETE", "settings/subscription") }
}

private extension String {
    var trimmed: String { trimmingCharacters(in: .whitespacesAndNewlines) }
}
