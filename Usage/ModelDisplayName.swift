import Foundation

enum ModelFamily: Sendable {
    case gemini
    case claude
    case gpt
    case other
}

/// Human-readable model label derived from the raw model identifier found in transcripts.
/// The raw identifier stays available to the UI as a tooltip; this only drives the visible label.
struct ModelDisplayName: Equatable, Sendable {
    let name: String
    let variant: String?
    let family: ModelFamily

    var fullLabel: String {
        if let variant, !variant.isEmpty {
            return "\(name) (\(variant))"
        }
        return name
    }

    private static let variants: Set<String> = [
        "minimal", "low", "medium", "high", "xhigh", "max", "thinking", "byom", "preview", "latest",
    ]
    private static let acronyms: [String: String] = [
        "gpt": "GPT", "byom": "BYOM", "glm": "GLM", "api": "API", "cli": "CLI",
    ]
    private static let prefixes: Set<String> = ["model", "models", "google", "anthropic", "openai"]

    init(name: String, variant: String?, family: ModelFamily) {
        self.name = name
        self.variant = variant
        self.family = family
    }

    init(id: String?) {
        guard let raw = id?.trimmingCharacters(in: .whitespacesAndNewlines), !raw.isEmpty else {
            self.init(name: "未知模型", variant: nil, family: .other)
            return
        }

        let lower = raw.lowercased()
        let base = lower.split(separator: "/").last.map(String.init) ?? lower
        var tokens = base
            .split(whereSeparator: { $0 == "-" || $0 == "_" || $0 == " " })
            .map(String.init)
        while tokens.count > 1, let first = tokens.first, Self.prefixes.contains(first) {
            tokens.removeFirst()
        }
        // Release date stamps such as 20241022 add noise without helping tell models apart.
        tokens.removeAll { $0.count >= 6 && $0.allSatisfy(\.isNumber) }

        var variant: String?
        if tokens.count > 1, let last = tokens.last, Self.variants.contains(last) {
            variant = Self.acronyms[last] ?? last
            tokens.removeLast()
        }

        var words: [String] = []
        var previousWasNumber = false
        for token in tokens {
            let isNumber = token.allSatisfy(\.isNumber)
            if isNumber, previousWasNumber, let last = words.popLast() {
                // Version parts are split by dashes in ids (opus-5-5); show them as 5.5.
                words.append("\(last).\(token)")
            } else {
                words.append(Self.acronyms[token] ?? Self.capitalized(token))
            }
            previousWasNumber = isNumber
        }

        let name = words.isEmpty ? raw : words.joined(separator: " ")
        self.init(name: name, variant: variant, family: Self.family(for: base))
    }

    private static func capitalized(_ token: String) -> String {
        guard let first = token.first else { return token }
        return first.uppercased() + token.dropFirst()
    }

    private static func family(for id: String) -> ModelFamily {
        if id.contains("gemini")
            || id.contains("argon")
            || id.contains("carbon")
            || id.contains("neon")
            || id.contains("hydrogen")
            || id.contains("orchestrator") {
            return .gemini
        }
        if id.contains("claude") { return .claude }
        if id.contains("gpt")
            || id.contains("codex")
            || id.range(of: #"(?<![a-z0-9])o[134](?![a-z0-9])"#, options: .regularExpression) != nil {
            return .gpt
        }
        return .other
    }
}
