import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

/// Which API the server's model calls go to. The server always speaks Claude's API to its callers and
/// translates for OpenAI-compatible endpoints.
public enum ProviderKind: String, Codable, Sendable, CaseIterable, Identifiable {
    case anthropic, openai
    public var id: String { rawValue }
    /// As the web app's Settings says it.
    public var label: String { self == .anthropic ? "Anthropic" : "OpenAI-compatible" }
    /// What the endpoint becomes when you switch to this kind in the provider form.
    public var defaultBaseUrl: String { self == .anthropic ? "https://api.anthropic.com" : "" }
    /// The model fields' placeholder: Anthropic falls back to Claude's own models, OpenAI-compatible needs names.
    public var modelPlaceholder: String { self == .anthropic ? "default" : "required" }
}

/// The provider's model name for each tier. Empty means "Claude's own model for that tier" (Anthropic only).
public struct TierModels: Codable, Sendable, Equatable {
    public var fast: String
    public var build: String
    public var deep: String
    public init(fast: String = "", build: String = "", deep: String = "") {
        self.fast = fast; self.build = build; self.deep = deep
    }
    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        fast = c.soft(.fast, ""); build = c.soft(.build, ""); deep = c.soft(.deep, "")
    }
    public var isComplete: Bool { ![fast, build, deep].contains { $0.trimmingCharacters(in: .whitespaces).isEmpty } }
    /// "Fast <model> · Build <model> · Deep <model>", with "default" for an empty one (the web's Settings line).
    public var line: String {
        let name = { (m: String) in m.isEmpty ? "default" : m }
        return "Fast \(name(fast)) · Build \(name(build)) · Deep \(name(deep))"
    }
}

/// What `GET /settings/provider` returns (also the answer of every provider and subscription change). The key
/// itself never comes back.
public struct ProviderSettings: Codable, Sendable, Equatable {
    public var kind: ProviderKind
    public var baseUrl: String
    public var models: TierModels
    public var hasKey: Bool
    /// A Claude subscription token is set for Claude Code on the team machines.
    public var subscription: Bool
    /// The server accepts http and private-network URLs (FORGE_ALLOW_PRIVATE_PROVIDER=1).
    public var allowPrivate: Bool

    public init(kind: ProviderKind, baseUrl: String, models: TierModels, hasKey: Bool, subscription: Bool, allowPrivate: Bool = false) {
        self.kind = kind; self.baseUrl = baseUrl; self.models = models
        self.hasKey = hasKey; self.subscription = subscription; self.allowPrivate = allowPrivate
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        kind = ProviderKind(rawValue: c.soft(.kind, "anthropic")) ?? .anthropic
        baseUrl = c.soft(.baseUrl, "")
        models = c.soft(.models, TierModels())
        hasKey = c.flag(.hasKey)
        subscription = c.flag(.subscription)
        allowPrivate = c.flag(.allowPrivate)
    }

    /// Ready-made starting points for a provider form; the user can edit everything.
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

    enum CodingKeys: String, CodingKey { case kind, host, models }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        kind = ProviderKind(rawValue: c.soft(.kind, "anthropic")) ?? .anthropic
        host = c.soft(.host, "")
        models = c.soft(.models, TierModels())
    }

    public var summary: String {
        var names: [String] = []
        for n in [models.fast, models.build, models.deep] where !n.isEmpty && !names.contains(n) { names.append(n) }
        let what = kind == .anthropic && host == "api.anthropic.com" ? "Claude" : host
        return names.isEmpty ? what : "\(what) · \(names.joined(separator: ", "))"
    }
}

extension BackendClient {
    public func providerSettings() async throws -> ProviderSettings { try await send("GET", "settings/provider") }

    /// `PUT /settings/provider`. The server makes one tiny test call with the Fast model before saving and answers
    /// 400 or 502 with the reason when it fails. Leave `apiKey` empty to keep the saved key (only allowed when the
    /// host doesn't change).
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
