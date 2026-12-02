import Darwin
import Foundation
import SystemConfiguration

// MARK: - Protocol Constants & Enums

enum RemoteSyncProtocol {
    static let schemaVersion = 1
    static let timezoneIdentifier = "Asia/Shanghai"
    static let hourlyWindowHours = 48
    static let dailyWindowDays = 90
    static let requestTimeoutSeconds: TimeInterval = 10
    static let maxErrorBodyBytes = 16_384
    static let maxErrorDetailLength = 200
    static let maxBackoffMinutes = 60
}

enum RemoteSyncInterval: Int, CaseIterable, Identifiable, Sendable {
    case oneMinute = 1
    case fiveMinutes = 5
    case fifteenMinutes = 15
    case thirtyMinutes = 30
    case sixtyMinutes = 60

    var id: Int { rawValue }

    var title: String {
        switch self {
        case .oneMinute: "1 分钟"
        case .fiveMinutes: "5 分钟"
        case .fifteenMinutes: "15 分钟"
        case .thirtyMinutes: "30 分钟"
        case .sixtyMinutes: "60 分钟"
        }
    }

    var shortTitle: String {
        switch self {
        case .oneMinute: "1分"
        case .fiveMinutes: "5分"
        case .fifteenMinutes: "15分"
        case .thirtyMinutes: "30分"
        case .sixtyMinutes: "60分"
        }
    }
}

enum RemoteSyncTrigger: String, Codable, Sendable {
    case startup
    case scheduled
    case manual
    case test
}

enum RemoteAccountSource: String, Codable, Sendable {
    case live
    case cached
    case none
}

// MARK: - Date Formatting (Asia/Shanghai, Sendable & Lock-Free)

enum RemoteSyncDateFormatting {
    private static let fractionalISO8601 = Date.ISO8601FormatStyle(includingFractionalSeconds: true)
    private static let standardISO8601 = Date.ISO8601FormatStyle()

    /// Formats a date in Asia/Shanghai as `yyyy-MM-dd'T'HH:mm:ss+08:00`.
    static func iso8601Shanghai(_ date: Date, calendar: Calendar = UsageCalendar.shanghai) -> String {
        let c = calendar.dateComponents([.year, .month, .day, .hour, .minute, .second], from: date)
        return String(
            format: "%04d-%02d-%02dT%02d:%02d:%02d+08:00",
            c.year ?? 1970,
            c.month ?? 1,
            c.day ?? 1,
            c.hour ?? 0,
            c.minute ?? 0,
            c.second ?? 0
        )
    }

    /// Formats a date in Asia/Shanghai as `yyyy-MM-dd`.
    static func dateKeyShanghai(_ date: Date, calendar: Calendar = UsageCalendar.shanghai) -> String {
        let c = calendar.dateComponents([.year, .month, .day], from: date)
        return String(
            format: "%04d-%02d-%02d",
            c.year ?? 1970,
            c.month ?? 1,
            c.day ?? 1
        )
    }

    static func parseISO8601(_ text: String) -> Date? {
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return nil }
        if trimmed.contains(".") {
            return (try? fractionalISO8601.parse(trimmed)) ?? (try? standardISO8601.parse(trimmed))
        }
        return (try? standardISO8601.parse(trimmed)) ?? (try? fractionalISO8601.parse(trimmed))
    }
}

// MARK: - Persistent Config & Validation

struct RemoteSyncAccount: Codable, Equatable, Hashable, Sendable {
    let name: String
    let email: String
    let tierID: String?
    let tierName: String?
    let quota: AppAccountQuotaSnapshot?

    init(
        name: String,
        email: String,
        tierID: String? = nil,
        tierName: String? = nil,
        quota: AppAccountQuotaSnapshot? = nil
    ) {
        self.name = name
        self.email = email
        self.tierID = tierID
        self.tierName = tierName
        self.quota = quota
    }

    init(_ identity: AppAccountIdentity) {
        self.name = identity.name
        self.email = identity.email
        self.tierID = identity.tierID
        self.tierName = identity.tierName
        self.quota = identity.quota
    }

    /// Returns a copy suitable for persistent disk caching (keeps tier hints, omits time-sensitive quota).
    var withoutQuota: RemoteSyncAccount {
        RemoteSyncAccount(name: name, email: email, tierID: tierID, tierName: tierName, quota: nil)
    }

    private enum CodingKeys: String, CodingKey {
        case name
        case email
        case tierID = "tier_id"
        case tierName = "tier_name"
        case quota
    }

    init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        self.name = try container.decode(String.self, forKey: .name)
        self.email = try container.decode(String.self, forKey: .email)
        self.tierID = try container.decodeIfPresent(String.self, forKey: .tierID)
        self.tierName = try container.decodeIfPresent(String.self, forKey: .tierName)
        self.quota = try container.decodeIfPresent(AppAccountQuotaSnapshot.self, forKey: .quota)
    }

    func encode(to encoder: Encoder) throws {
        var container = encoder.container(keyedBy: CodingKeys.self)
        try container.encode(name, forKey: .name)
        try container.encode(email, forKey: .email)
        if let tierID, !tierID.isEmpty {
            try container.encode(tierID, forKey: .tierID)
        }
        if let tierName, !tierName.isEmpty {
            try container.encode(tierName, forKey: .tierName)
        }
        if let quota, !quota.buckets.isEmpty {
            try container.encode(quota, forKey: .quota)
        }
    }

    /// Trims, drops incomplete entries, sorts by `(name, email)`, and deduplicates by case-insensitive email.
    static func normalized(_ accounts: [RemoteSyncAccount], keepQuota: Bool = true) -> [RemoteSyncAccount] {
        var cleaned: [RemoteSyncAccount] = []
        cleaned.reserveCapacity(accounts.count)
        for account in accounts {
            let name = account.name.trimmingCharacters(in: .whitespacesAndNewlines)
            let email = account.email.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !name.isEmpty, !email.isEmpty else { continue }
            let tierID = account.tierID?.trimmingCharacters(in: .whitespacesAndNewlines)
            let tierName = account.tierName?.trimmingCharacters(in: .whitespacesAndNewlines)
            cleaned.append(
                RemoteSyncAccount(
                    name: name,
                    email: email,
                    tierID: tierID.flatMap { $0.isEmpty ? nil : String($0.prefix(128)) },
                    tierName: tierName.flatMap { $0.isEmpty ? nil : String($0.prefix(128)) },
                    quota: keepQuota ? account.quota : nil
                )
            )
        }
        cleaned.sort { ($0.name, $0.email) < ($1.name, $1.email) }
        var deduped: [RemoteSyncAccount] = []
        var indexByEmail: [String: Int] = [:]
        for item in cleaned {
            let key = item.email.lowercased()
            if let existingIndex = indexByEmail[key] {
                let prev = deduped[existingIndex]
                deduped[existingIndex] = RemoteSyncAccount(
                    name: prev.name,
                    email: prev.email,
                    tierID: prev.tierID ?? item.tierID,
                    tierName: prev.tierName ?? item.tierName,
                    quota: AppAccountIdentity.preferredQuota(prev.quota, item.quota)
                )
            } else {
                indexByEmail[key] = deduped.count
                deduped.append(item)
            }
        }
        return deduped
    }
}

struct RemoteSyncConfig: Equatable, Sendable {
    var enabled: Bool
    var endpointURL: String
    var token: String
    var intervalMinutes: Int
    var memberDisplayName: String
    var deviceLabel: String
    var deviceID: String
    var cachedAccounts: [RemoteSyncAccount]
    var accountObservedAt: Date?

    static func defaultConfig(deviceID: String = UUID().uuidString.lowercased()) -> RemoteSyncConfig {
        RemoteSyncConfig(
            enabled: false,
            endpointURL: "",
            token: "",
            intervalMinutes: RemoteSyncInterval.fiveMinutes.rawValue,
            memberDisplayName: "",
            deviceLabel: "",
            deviceID: deviceID,
            cachedAccounts: [],
            accountObservedAt: nil
        )
    }

    var trimmedEndpointURL: String {
        endpointURL.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    var trimmedToken: String {
        token.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    var normalizedMemberDisplayName: String? {
        let trimmed = memberDisplayName.trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.isEmpty ? nil : trimmed
    }

    var normalizedDeviceLabel: String? {
        let trimmed = deviceLabel.trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.isEmpty ? nil : trimmed
    }

    var effectiveIntervalMinutes: Int {
        if let preset = RemoteSyncInterval(rawValue: intervalMinutes) {
            return preset.rawValue
        }
        return min(max(intervalMinutes, 1), 1440)
    }

    var isPlainHTTPWithToken: Bool {
        guard !trimmedToken.isEmpty,
              case .valid(let url) = RemoteSyncURLValidator.validate(trimmedEndpointURL) else {
            return false
        }
        return url.scheme?.lowercased() == "http"
    }

    /// Generates a shareable `agy-sync://v1?...` URI for one-click import on macOS or Linux CLI.
    /// Deliberately excludes `device_id` and cached accounts so each machine keeps its own identity.
    func exportImportURI(panelName: String? = nil) -> String? {
        guard case .valid(let url) = RemoteSyncURLValidator.validate(trimmedEndpointURL),
              RemoteSyncTokenValidator.validate(trimmedToken) == nil else {
            return nil
        }
        var components = URLComponents()
        components.scheme = RemoteSyncImportParser.uriScheme
        components.host = "v1"
        var items: [URLQueryItem] = [
            URLQueryItem(name: "url", value: url.absoluteString),
        ]
        if !trimmedToken.isEmpty {
            items.append(URLQueryItem(name: "token", value: trimmedToken))
        }
        items.append(URLQueryItem(name: "interval", value: String(effectiveIntervalMinutes)))
        items.append(URLQueryItem(name: "enable", value: enabled ? "1" : "0"))
        if let member = normalizedMemberDisplayName {
            items.append(URLQueryItem(name: "member", value: member))
        }
        if let panelName {
            let trimmedName = panelName.trimmingCharacters(in: .whitespacesAndNewlines)
            if !trimmedName.isEmpty {
                items.append(URLQueryItem(name: "name", value: trimmedName))
            }
        }
        components.queryItems = items
        return components.url?.absoluteString
    }
}

// MARK: - One-Click Config Import

struct RemoteSyncImportConfig: Equatable, Sendable {
    let endpointURL: String
    let token: String
    let intervalMinutes: Int?
    let enabled: Bool
    let memberDisplayName: String?
    let deviceLabel: String?
    let panelName: String?

    var endpointHostSummary: String {
        if let components = URLComponents(string: endpointURL), let host = components.host, !host.isEmpty {
            if let port = components.port {
                return "\(host):\(port)"
            }
            return host
        }
        return endpointURL
    }
}

enum RemoteSyncImportError: Error, Equatable, Sendable, LocalizedError {
    case emptyInput
    case unrecognizedFormat
    case invalidURL(String)
    case invalidToken(String)
    case invalidInterval(String)

    var errorDescription: String? {
        switch self {
        case .emptyInput:
            return "导入内容为空，请先复制 agy-sync:// 链接、JSON 或 CLI 配置命令"
        case .unrecognizedFormat:
            return "无法识别导入格式，支持 agy-sync:// 链接、JSON 配置或 agy-usage sync 命令"
        case .invalidURL(let message):
            return message
        case .invalidToken(let message):
            return message
        case .invalidInterval(let message):
            return message
        }
    }
}

enum RemoteSyncImportParser {
    static let uriScheme = "agy-sync"

    static func parse(_ rawInput: String) throws -> RemoteSyncImportConfig {
        let trimmed = rawInput.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else {
            throw RemoteSyncImportError.emptyInput
        }

        if let embeddedURI = extractEmbeddedSyncURI(from: trimmed) {
            return try parseSyncURI(embeddedURI)
        }

        if trimmed.hasPrefix("{") {
            return try parseJSON(trimmed)
        }

        if let cliConfig = try parseCLICommandIfPresent(trimmed) {
            return cliConfig
        }

        if case .valid(let directURL) = RemoteSyncURLValidator.validate(trimmed) {
            return RemoteSyncImportConfig(
                endpointURL: directURL.absoluteString,
                token: "",
                intervalMinutes: nil,
                enabled: true,
                memberDisplayName: nil,
                deviceLabel: nil,
                panelName: nil
            )
        }

        throw RemoteSyncImportError.unrecognizedFormat
    }

    private static func extractEmbeddedSyncURI(from text: String) -> String? {
        guard let range = text.range(of: "\(uriScheme)://", options: [.caseInsensitive]) else {
            return nil
        }
        let tail = text[range.lowerBound...]
        var end = tail.endIndex
        for index in tail.indices {
            let ch = tail[index]
            if ch.isWhitespace || ch == "'" || ch == "\"" || ch == "`" || ch == ")" || ch == ">" {
                end = index
                break
            }
        }
        let candidate = String(tail[..<end]).trimmingCharacters(in: CharacterSet(charactersIn: ".,;"))
        return candidate.isEmpty ? nil : candidate
    }

    private static func parseSyncURI(_ uriText: String) throws -> RemoteSyncImportConfig {
        guard let components = URLComponents(string: uriText),
              components.scheme?.lowercased() == uriScheme else {
            throw RemoteSyncImportError.unrecognizedFormat
        }
        var params: [String: String] = [:]
        for item in components.queryItems ?? [] {
            let key = item.name.lowercased()
            if params[key] == nil, let value = item.value {
                params[key] = value
            }
        }

        let rawURL = params["url"] ?? params["endpoint_url"] ?? ""
        let rawToken = params["token"] ?? ""
        let rawInterval = params["interval"] ?? params["interval_minutes"]
        let rawEnable = params["enable"] ?? params["enabled"]
        let rawMember = params["member"] ?? params["member_display_name"]
        let rawDevice = params["device"] ?? params["device_label"]
        let rawName = params["name"] ?? params["group_name"]

        return try buildValidatedConfig(
            rawURL: rawURL,
            rawToken: rawToken,
            rawIntervalString: rawInterval,
            rawIntervalInt: nil,
            rawEnableString: rawEnable,
            rawEnableBool: nil,
            rawMember: rawMember,
            rawDevice: rawDevice,
            rawPanelName: rawName
        )
    }

    private static func parseJSON(_ jsonText: String) throws -> RemoteSyncImportConfig {
        guard let data = jsonText.data(using: .utf8),
              let object = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else {
            throw RemoteSyncImportError.unrecognizedFormat
        }

        let rawURL = (object["url"] as? String) ?? (object["endpoint_url"] as? String) ?? ""
        let rawToken = (object["token"] as? String) ?? ""
        let intervalInt = (object["interval"] as? Int) ?? (object["interval_minutes"] as? Int)
        let intervalStr = (object["interval"] as? String) ?? (object["interval_minutes"] as? String)
        let enableBool = (object["enabled"] as? Bool) ?? (object["enable"] as? Bool)
        let enableStr = (object["enabled"] as? String) ?? (object["enable"] as? String)
        let rawMember = (object["member"] as? String) ?? (object["member_display_name"] as? String)
        let rawDevice = (object["device"] as? String) ?? (object["device_label"] as? String)
        let rawName = (object["name"] as? String) ?? (object["group_name"] as? String)

        return try buildValidatedConfig(
            rawURL: rawURL,
            rawToken: rawToken,
            rawIntervalString: intervalStr,
            rawIntervalInt: intervalInt,
            rawEnableString: enableStr,
            rawEnableBool: enableBool,
            rawMember: rawMember,
            rawDevice: rawDevice,
            rawPanelName: rawName
        )
    }

    private static func parseCLICommandIfPresent(_ text: String) throws -> RemoteSyncImportConfig? {
        guard text.contains("--url") else { return nil }
        let tokens = tokenizeShellWords(text)
        guard !tokens.isEmpty else { return nil }

        var rawURL = ""
        var rawToken = ""
        var rawInterval: String?
        var rawEnable: Bool?
        var rawMember: String?
        var rawDevice: String?

        var index = 0
        while index < tokens.count {
            let arg = tokens[index]
            func nextValue() -> String? {
                guard index + 1 < tokens.count else { return nil }
                index += 1
                return tokens[index]
            }
            if arg == "--url" {
                rawURL = nextValue() ?? ""
            } else if arg.hasPrefix("--url=") {
                rawURL = String(arg.dropFirst("--url=".count))
            } else if arg == "--token" {
                rawToken = nextValue() ?? ""
            } else if arg.hasPrefix("--token=") {
                rawToken = String(arg.dropFirst("--token=".count))
            } else if arg == "--interval" {
                rawInterval = nextValue()
            } else if arg.hasPrefix("--interval=") {
                rawInterval = String(arg.dropFirst("--interval=".count))
            } else if arg == "--member" {
                rawMember = nextValue()
            } else if arg.hasPrefix("--member=") {
                rawMember = String(arg.dropFirst("--member=".count))
            } else if arg == "--device" {
                rawDevice = nextValue()
            } else if arg.hasPrefix("--device=") {
                rawDevice = String(arg.dropFirst("--device=".count))
            } else if arg == "--enable" {
                rawEnable = true
            } else if arg == "--disable" {
                rawEnable = false
            }
            index += 1
        }

        return try buildValidatedConfig(
            rawURL: rawURL,
            rawToken: rawToken,
            rawIntervalString: rawInterval,
            rawIntervalInt: nil,
            rawEnableString: nil,
            rawEnableBool: rawEnable,
            rawMember: rawMember,
            rawDevice: rawDevice,
            rawPanelName: nil
        )
    }

    private static func tokenizeShellWords(_ text: String) -> [String] {
        var result: [String] = []
        var current = ""
        var quote: Character?
        var escaping = false

        for ch in text {
            if escaping {
                current.append(ch)
                escaping = false
                continue
            }
            if ch == "\\", quote != "'" {
                escaping = true
                continue
            }
            if let activeQuote = quote {
                if ch == activeQuote {
                    quote = nil
                } else {
                    current.append(ch)
                }
            } else if ch == "'" || ch == "\"" {
                quote = ch
            } else if ch.isWhitespace {
                if !current.isEmpty {
                    result.append(current)
                    current = ""
                }
            } else {
                current.append(ch)
            }
        }
        if !current.isEmpty {
            result.append(current)
        }
        return result
    }

    private static func buildValidatedConfig(
        rawURL: String,
        rawToken: String,
        rawIntervalString: String?,
        rawIntervalInt: Int?,
        rawEnableString: String?,
        rawEnableBool: Bool?,
        rawMember: String?,
        rawDevice: String?,
        rawPanelName: String?
    ) throws -> RemoteSyncImportConfig {
        let validURL: URL
        switch RemoteSyncURLValidator.validate(rawURL) {
        case .empty:
            throw RemoteSyncImportError.invalidURL("导入配置缺少服务器地址（url）")
        case .invalid(let reason):
            throw RemoteSyncImportError.invalidURL(reason)
        case .valid(let url):
            validURL = url
        }

        let trimmedToken = rawToken.trimmingCharacters(in: .whitespacesAndNewlines)
        if let tokenError = RemoteSyncTokenValidator.validate(trimmedToken) {
            throw RemoteSyncImportError.invalidToken(tokenError)
        }

        var resolvedInterval: Int?
        if let rawIntervalInt {
            guard (1...1440).contains(rawIntervalInt) else {
                throw RemoteSyncImportError.invalidInterval("推送周期需在 1 到 1440 分钟之间")
            }
            resolvedInterval = rawIntervalInt
        } else if let rawIntervalString {
            let cleaned = rawIntervalString.trimmingCharacters(in: .whitespacesAndNewlines)
            if !cleaned.isEmpty {
                guard let parsed = Int(cleaned), (1...1440).contains(parsed) else {
                    throw RemoteSyncImportError.invalidInterval("推送周期需在 1 到 1440 分钟之间")
                }
                resolvedInterval = parsed
            }
        }

        var resolvedEnable = true
        if let rawEnableBool {
            resolvedEnable = rawEnableBool
        } else if let rawEnableString {
            let lowered = rawEnableString.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
            if ["0", "false", "no", "off"].contains(lowered) {
                resolvedEnable = false
            } else if ["1", "true", "yes", "on"].contains(lowered) {
                resolvedEnable = true
            }
        }

        func cleanedOptional(_ raw: String?) -> String? {
            guard let raw else { return nil }
            let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
            return trimmed.isEmpty ? nil : trimmed
        }

        return RemoteSyncImportConfig(
            endpointURL: validURL.absoluteString,
            token: trimmedToken,
            intervalMinutes: resolvedInterval,
            enabled: resolvedEnable,
            memberDisplayName: cleanedOptional(rawMember),
            deviceLabel: cleanedOptional(rawDevice),
            panelName: cleanedOptional(rawPanelName)
        )
    }
}

extension RemoteSyncConfig: Codable {
    private enum CodingKeys: String, CodingKey {
        case enabled
        case endpointURL = "endpoint_url"
        case token
        case intervalMinutes = "interval_minutes"
        case memberDisplayName = "member_display_name"
        case deviceLabel = "device_label"
        case deviceID = "device_id"
        case cachedAccounts = "cached_accounts"
        case accountObservedAt = "account_observed_at"
    }

    init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        enabled = try container.decodeIfPresent(Bool.self, forKey: .enabled) ?? false
        endpointURL = try container.decodeIfPresent(String.self, forKey: .endpointURL) ?? ""
        token = try container.decodeIfPresent(String.self, forKey: .token) ?? ""
        let rawInterval = try container.decodeIfPresent(Int.self, forKey: .intervalMinutes)
            ?? RemoteSyncInterval.fiveMinutes.rawValue
        intervalMinutes = min(max(rawInterval, 1), 1440)
        memberDisplayName = try container.decodeIfPresent(String.self, forKey: .memberDisplayName) ?? ""
        deviceLabel = try container.decodeIfPresent(String.self, forKey: .deviceLabel) ?? ""
        let rawDeviceID = (try container.decodeIfPresent(String.self, forKey: .deviceID) ?? "")
            .trimmingCharacters(in: .whitespacesAndNewlines)
        let validDeviceID = !rawDeviceID.isEmpty && rawDeviceID.utf8.allSatisfy { (0x21...0x7E).contains($0) }
        deviceID = validDeviceID ? rawDeviceID : UUID().uuidString.lowercased()
        let rawCachedAccounts = try container.decodeIfPresent([RemoteSyncAccount].self, forKey: .cachedAccounts) ?? []
        cachedAccounts = RemoteSyncAccount.normalized(rawCachedAccounts, keepQuota: false)
        if let rawObserved = try container.decodeIfPresent(String.self, forKey: .accountObservedAt) {
            accountObservedAt = RemoteSyncDateFormatting.parseISO8601(rawObserved)
        } else {
            accountObservedAt = nil
        }
    }

    func encode(to encoder: Encoder) throws {
        var container = encoder.container(keyedBy: CodingKeys.self)
        try container.encode(enabled, forKey: .enabled)
        try container.encode(endpointURL, forKey: .endpointURL)
        try container.encode(token, forKey: .token)
        try container.encode(effectiveIntervalMinutes, forKey: .intervalMinutes)
        try container.encode(memberDisplayName, forKey: .memberDisplayName)
        try container.encode(deviceLabel, forKey: .deviceLabel)
        try container.encode(deviceID, forKey: .deviceID)
        try container.encode(RemoteSyncAccount.normalized(cachedAccounts, keepQuota: false), forKey: .cachedAccounts)
        if let accountObservedAt {
            try container.encode(RemoteSyncDateFormatting.iso8601Shanghai(accountObservedAt), forKey: .accountObservedAt)
        } else {
            try container.encodeNil(forKey: .accountObservedAt)
        }
    }
}

enum RemoteSyncURLValidationResult: Equatable, Sendable {
    case empty
    case valid(URL)
    case invalid(String)

    var url: URL? {
        if case .valid(let url) = self { return url }
        return nil
    }

    var errorMessage: String? {
        if case .invalid(let message) = self { return message }
        return nil
    }
}

enum RemoteSyncURLValidator {
    static func validate(_ raw: String) -> RemoteSyncURLValidationResult {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return .empty }
        if trimmed.rangeOfCharacter(from: .whitespacesAndNewlines.union(.controlCharacters)) != nil {
            return .invalid("地址不能包含空格或控制字符")
        }
        guard let components = URLComponents(string: trimmed),
              let scheme = components.scheme?.lowercased(),
              scheme == "http" || scheme == "https" else {
            return .invalid("地址需以 http:// 或 https:// 开头")
        }
        guard let host = components.host, !host.isEmpty else {
            return .invalid("地址缺少有效的主机名或 IP")
        }
        if let port = components.port, !(1...65535).contains(port) {
            return .invalid("端口号无效")
        }
        guard let url = components.url else {
            return .invalid("服务器地址格式无效")
        }
        return .valid(url)
    }
}

enum RemoteSyncTokenValidator {
    /// Validates an optional Bearer token for safe HTTP header transmission.
    /// Empty tokens are allowed (the Authorization header is omitted).
    static func validate(_ raw: String) -> String? {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return nil }
        guard trimmed.utf8.allSatisfy({ (0x20...0x7E).contains($0) }) else {
            return "Token 不能包含换行、控制字符或非 ASCII 字符"
        }
        return nil
    }
}

struct RemoteSyncConfigLoadResult: Equatable, Sendable {
    let config: RemoteSyncConfig
    let loadError: String?
}

/// Persists remote sync configuration and optional bearer token in a user-only (0600) JSON file.
/// Avoids Keychain authorization prompts across ad-hoc signed in-app updates while keeping
/// permissions stricter than UserDefaults.
struct RemoteSyncConfigStore: Sendable {
    let fileURL: URL

    init(fileURL: URL? = nil) {
        if let fileURL {
            self.fileURL = fileURL
        } else {
            let supportRoot = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first
                ?? FileManager.default.homeDirectoryForCurrentUser.appending(path: "Library/Application Support", directoryHint: .isDirectory)
            self.fileURL = supportRoot
                .appending(path: "AntigravityUsageBar", directoryHint: .isDirectory)
                .appending(path: "remote-sync.json")
        }
    }

    func load() -> RemoteSyncConfig {
        loadResult().config
    }

    func loadResult() -> RemoteSyncConfigLoadResult {
        var openErrno: Int32 = 0
        let descriptor = fileURL.withUnsafeFileSystemRepresentation { path -> Int32 in
            guard let path else {
                openErrno = EINVAL
                return -1
            }
            let fd = open(path, O_RDONLY | O_NOFOLLOW)
            if fd < 0 {
                openErrno = errno
            }
            return fd
        }
        if descriptor < 0 {
            let fallback = RemoteSyncConfig.defaultConfig()
            // Persist a stable device_id on first load only when the file genuinely does not exist.
            if openErrno == ENOENT {
                try? save(fallback)
                return RemoteSyncConfigLoadResult(config: fallback, loadError: nil)
            }
            let reason = String(cString: strerror(openErrno))
            return RemoteSyncConfigLoadResult(
                config: fallback,
                loadError: "无法读取远程推送配置（\(reason)），已暂停自动覆写以保护原文件"
            )
        }
        let handle = FileHandle(fileDescriptor: descriptor, closeOnDealloc: true)
        defer { try? handle.close() }

        var info = stat()
        guard fstat(descriptor, &info) == 0,
              (info.st_mode & S_IFMT) == S_IFREG,
              info.st_size <= 1_048_576,
              let data = try? handle.readToEnd(),
              let decoded = try? JSONDecoder().decode(RemoteSyncConfig.self, from: data) else {
            return RemoteSyncConfigLoadResult(
                config: RemoteSyncConfig.defaultConfig(),
                loadError: "远程推送配置文件损坏或格式无效，已暂停自动覆写；修改并保存设置后生效"
            )
        }
        return RemoteSyncConfigLoadResult(config: decoded, loadError: nil)
    }

    func save(_ config: RemoteSyncConfig) throws {
        let directory = fileURL.deletingLastPathComponent()
        try FileManager.default.createDirectory(
            at: directory,
            withIntermediateDirectories: true,
            attributes: [.posixPermissions: 0o700]
        )
        _ = directory.withUnsafeFileSystemRepresentation { path in
            path.map { chmod($0, 0o700) }
        }

        let encoder = JSONEncoder()
        encoder.outputFormatting = [.prettyPrinted, .sortedKeys, .withoutEscapingSlashes]
        var data = try encoder.encode(config)
        data.append(0x0A)

        let tempURL = directory.appending(path: ".remote-sync.\(UUID().uuidString).tmp")
        var openErrno: Int32 = 0
        let fd = tempURL.withUnsafeFileSystemRepresentation { path -> Int32 in
            guard let path else {
                openErrno = EINVAL
                return -1
            }
            let descriptor = open(path, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW, 0o600)
            if descriptor < 0 {
                openErrno = errno
            }
            return descriptor
        }
        guard fd >= 0 else {
            throw POSIXError(POSIXErrorCode(rawValue: openErrno) ?? .EIO)
        }

        var replaced = false
        defer {
            if !replaced {
                try? FileManager.default.removeItem(at: tempURL)
            }
        }

        do {
            let handle = FileHandle(fileDescriptor: fd, closeOnDealloc: true)
            try handle.write(contentsOf: data)
            _ = fchmod(fd, 0o600)
            try handle.close()

            var renameErrno: Int32 = 0
            let renameStatus = tempURL.withUnsafeFileSystemRepresentation { src in
                fileURL.withUnsafeFileSystemRepresentation { dst -> Int32 in
                    guard let src, let dst else {
                        renameErrno = EINVAL
                        return -1
                    }
                    let status = rename(src, dst)
                    if status != 0 {
                        renameErrno = errno
                    }
                    return status
                }
            }
            guard renameStatus == 0 else {
                throw POSIXError(POSIXErrorCode(rawValue: renameErrno) ?? .EIO)
            }
            replaced = true
        }
    }
}

// MARK: - Device Metadata

struct RemoteDeviceInfo: Equatable, Sendable {
    let hostname: String
    let platform: String
    let osVersion: String
    let arch: String
    let clientKind: String
    let clientVersion: String

    static func current(bundle: Bundle = .main, clientVersionOverride: String? = nil) -> RemoteDeviceInfo {
        let hostname = currentHostname()

        let os = ProcessInfo.processInfo.operatingSystemVersion
        let osVersion = os.patchVersion > 0
            ? "macOS \(os.majorVersion).\(os.minorVersion).\(os.patchVersion)"
            : "macOS \(os.majorVersion).\(os.minorVersion)"

        let arch = currentArch()
        let version = clientVersionOverride
            ?? (bundle.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String)
            ?? "0.0.0"

        return RemoteDeviceInfo(
            hostname: hostname,
            platform: "macos",
            osVersion: osVersion,
            arch: arch,
            clientKind: "macos-app",
            clientVersion: version
        )
    }

    /// Reads the local computer/host name without triggering deprecated `Host.current()` DNS lookups.
    private static func currentHostname() -> String {
        if let computerName = SCDynamicStoreCopyComputerName(nil, nil) as String? {
            let trimmed = computerName.trimmingCharacters(in: .whitespacesAndNewlines)
            if !trimmed.isEmpty { return trimmed }
        }
        var buffer = [CChar](repeating: 0, count: Int(MAXHOSTNAMELEN) + 1)
        if gethostname(&buffer, buffer.count - 1) == 0 {
            let bytes = buffer.prefix { $0 != 0 }.map(UInt8.init(bitPattern:))
            let raw = String(decoding: bytes, as: UTF8.self).trimmingCharacters(in: .whitespacesAndNewlines)
            if !raw.isEmpty { return raw }
        }
        return "macOS"
    }

    private static func currentArch() -> String {
        var systemInfo = utsname()
        if uname(&systemInfo) == 0 {
            let machineSize = MemoryLayout.size(ofValue: systemInfo.machine)
            let machine = withUnsafePointer(to: systemInfo.machine) { ptr in
                ptr.withMemoryRebound(to: CChar.self, capacity: machineSize) {
                    String(cString: $0)
                }
            }
            if !machine.isEmpty { return machine }
        }
        #if arch(arm64)
        return "arm64"
        #elseif arch(x86_64)
        return "x86_64"
        #else
        return "unknown"
        #endif
    }
}

// MARK: - Aggregated Usage Data & Protocol Payload Models

struct RemoteTokenMetrics: Equatable, Sendable {
    var inputTokens: Int64 = 0
    var outputTokens: Int64 = 0
    var cacheReadTokens: Int64 = 0
    var responses: Int = 0
    var toolCalls: Int = 0
    var userPrompts: Int = 0

    var totalTokens: Int64 {
        Self.clampedAdd(Self.clampedAdd(inputTokens, outputTokens), cacheReadTokens)
    }

    var cacheShare: Double? {
        let denominator = Double(inputTokens) + Double(cacheReadTokens)
        guard denominator > 0 else { return nil }
        return Double(cacheReadTokens) / denominator
    }

    mutating func addResponse(tokens: TokenCounts, toolCalls: Int) {
        inputTokens = Self.clampedAdd(inputTokens, Self.decimalToInt64(tokens.input))
        outputTokens = Self.clampedAdd(outputTokens, Self.decimalToInt64(tokens.output))
        cacheReadTokens = Self.clampedAdd(cacheReadTokens, Self.decimalToInt64(tokens.cache))
        responses += 1
        self.toolCalls += max(0, toolCalls)
    }

    private static func clampedAdd(_ lhs: Int64, _ rhs: Int64) -> Int64 {
        let (sum, overflow) = lhs.addingReportingOverflow(rhs)
        return overflow ? Int64.max : sum
    }

    private static func decimalToInt64(_ value: Decimal) -> Int64 {
        guard value > 0 else { return 0 }
        if value >= Decimal(Int64.max) { return Int64.max }
        return NSDecimalNumber(decimal: value).int64Value
    }
}

struct RemoteOverallMetrics: Equatable, Sendable, Encodable {
    let inputTokens: Int64
    let outputTokens: Int64
    let cacheReadTokens: Int64
    let totalTokens: Int64
    let cacheShare: Double?
    let responses: Int
    let toolCalls: Int
    let userPrompts: Int

    init(_ metrics: RemoteTokenMetrics) {
        self.inputTokens = metrics.inputTokens
        self.outputTokens = metrics.outputTokens
        self.cacheReadTokens = metrics.cacheReadTokens
        self.totalTokens = metrics.totalTokens
        self.cacheShare = metrics.cacheShare
        self.responses = metrics.responses
        self.toolCalls = metrics.toolCalls
        self.userPrompts = metrics.userPrompts
    }

    private enum CodingKeys: String, CodingKey {
        case inputTokens = "input_tokens"
        case outputTokens = "output_tokens"
        case cacheReadTokens = "cache_read_tokens"
        case totalTokens = "total_tokens"
        case cacheShare = "cache_share"
        case responses
        case toolCalls = "tool_calls"
        case userPrompts = "user_prompts"
    }

    func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encode(inputTokens, forKey: .inputTokens)
        try c.encode(outputTokens, forKey: .outputTokens)
        try c.encode(cacheReadTokens, forKey: .cacheReadTokens)
        try c.encode(totalTokens, forKey: .totalTokens)
        if let cacheShare {
            try c.encode(cacheShare, forKey: .cacheShare)
        } else {
            try c.encodeNil(forKey: .cacheShare)
        }
        try c.encode(responses, forKey: .responses)
        try c.encode(toolCalls, forKey: .toolCalls)
        try c.encode(userPrompts, forKey: .userPrompts)
    }
}

struct RemoteModelMetrics: Equatable, Sendable, Encodable {
    let model: String?
    let displayName: String
    let inputTokens: Int64
    let outputTokens: Int64
    let cacheReadTokens: Int64
    let totalTokens: Int64
    let cacheShare: Double?
    let responses: Int
    let toolCalls: Int

    init(model: String?, metrics: RemoteTokenMetrics) {
        self.model = model
        self.displayName = ModelDisplayName(id: model).fullLabel
        self.inputTokens = metrics.inputTokens
        self.outputTokens = metrics.outputTokens
        self.cacheReadTokens = metrics.cacheReadTokens
        self.totalTokens = metrics.totalTokens
        self.cacheShare = metrics.cacheShare
        self.responses = metrics.responses
        self.toolCalls = metrics.toolCalls
    }

    private enum CodingKeys: String, CodingKey {
        case model
        case displayName = "display_name"
        case inputTokens = "input_tokens"
        case outputTokens = "output_tokens"
        case cacheReadTokens = "cache_read_tokens"
        case totalTokens = "total_tokens"
        case cacheShare = "cache_share"
        case responses
        case toolCalls = "tool_calls"
    }

    func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        if let model {
            try c.encode(model, forKey: .model)
        } else {
            try c.encodeNil(forKey: .model)
        }
        try c.encode(displayName, forKey: .displayName)
        try c.encode(inputTokens, forKey: .inputTokens)
        try c.encode(outputTokens, forKey: .outputTokens)
        try c.encode(cacheReadTokens, forKey: .cacheReadTokens)
        try c.encode(totalTokens, forKey: .totalTokens)
        if let cacheShare {
            try c.encode(cacheShare, forKey: .cacheShare)
        } else {
            try c.encodeNil(forKey: .cacheShare)
        }
        try c.encode(responses, forKey: .responses)
        try c.encode(toolCalls, forKey: .toolCalls)
    }
}

struct RemoteSourceMetrics: Equatable, Sendable, Encodable {
    let source: String
    let inputTokens: Int64
    let outputTokens: Int64
    let cacheReadTokens: Int64
    let totalTokens: Int64
    let cacheShare: Double?
    let responses: Int
    let toolCalls: Int
    let userPrompts: Int

    init(source: UsageSource, metrics: RemoteTokenMetrics) {
        self.source = source.rawValue
        self.inputTokens = metrics.inputTokens
        self.outputTokens = metrics.outputTokens
        self.cacheReadTokens = metrics.cacheReadTokens
        self.totalTokens = metrics.totalTokens
        self.cacheShare = metrics.cacheShare
        self.responses = metrics.responses
        self.toolCalls = metrics.toolCalls
        self.userPrompts = metrics.userPrompts
    }

    private enum CodingKeys: String, CodingKey {
        case source
        case inputTokens = "input_tokens"
        case outputTokens = "output_tokens"
        case cacheReadTokens = "cache_read_tokens"
        case totalTokens = "total_tokens"
        case cacheShare = "cache_share"
        case responses
        case toolCalls = "tool_calls"
        case userPrompts = "user_prompts"
    }

    func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encode(source, forKey: .source)
        try c.encode(inputTokens, forKey: .inputTokens)
        try c.encode(outputTokens, forKey: .outputTokens)
        try c.encode(cacheReadTokens, forKey: .cacheReadTokens)
        try c.encode(totalTokens, forKey: .totalTokens)
        if let cacheShare {
            try c.encode(cacheShare, forKey: .cacheShare)
        } else {
            try c.encodeNil(forKey: .cacheShare)
        }
        try c.encode(responses, forKey: .responses)
        try c.encode(toolCalls, forKey: .toolCalls)
        try c.encode(userPrompts, forKey: .userPrompts)
    }
}

struct RemoteRangeSummary: Equatable, Sendable, Encodable {
    let overall: RemoteOverallMetrics
    let models: [RemoteModelMetrics]
    let sources: [RemoteSourceMetrics]
}

struct RemoteSummaryCollection: Equatable, Sendable, Encodable {
    let today: RemoteRangeSummary
    let week: RemoteRangeSummary
    let month: RemoteRangeSummary
    let all: RemoteRangeSummary

    private enum CodingKeys: String, CodingKey {
        case today
        case week = "7d"
        case month = "30d"
        case all
    }
}

struct RemoteHourlyBucket: Equatable, Sendable, Encodable {
    let bucketStart: String
    let model: String?
    let displayName: String
    let source: String
    let inputTokens: Int64
    let outputTokens: Int64
    let cacheReadTokens: Int64
    let totalTokens: Int64
    let cacheShare: Double?
    let responses: Int
    let toolCalls: Int

    private enum CodingKeys: String, CodingKey {
        case bucketStart = "bucket_start"
        case model
        case displayName = "display_name"
        case source
        case inputTokens = "input_tokens"
        case outputTokens = "output_tokens"
        case cacheReadTokens = "cache_read_tokens"
        case totalTokens = "total_tokens"
        case cacheShare = "cache_share"
        case responses
        case toolCalls = "tool_calls"
    }

    func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encode(bucketStart, forKey: .bucketStart)
        if let model {
            try c.encode(model, forKey: .model)
        } else {
            try c.encodeNil(forKey: .model)
        }
        try c.encode(displayName, forKey: .displayName)
        try c.encode(source, forKey: .source)
        try c.encode(inputTokens, forKey: .inputTokens)
        try c.encode(outputTokens, forKey: .outputTokens)
        try c.encode(cacheReadTokens, forKey: .cacheReadTokens)
        try c.encode(totalTokens, forKey: .totalTokens)
        if let cacheShare {
            try c.encode(cacheShare, forKey: .cacheShare)
        } else {
            try c.encodeNil(forKey: .cacheShare)
        }
        try c.encode(responses, forKey: .responses)
        try c.encode(toolCalls, forKey: .toolCalls)
    }
}

struct RemoteDailyBucket: Equatable, Sendable, Encodable {
    let date: String
    let model: String?
    let displayName: String
    let source: String
    let inputTokens: Int64
    let outputTokens: Int64
    let cacheReadTokens: Int64
    let totalTokens: Int64
    let cacheShare: Double?
    let responses: Int
    let toolCalls: Int

    private enum CodingKeys: String, CodingKey {
        case date
        case model
        case displayName = "display_name"
        case source
        case inputTokens = "input_tokens"
        case outputTokens = "output_tokens"
        case cacheReadTokens = "cache_read_tokens"
        case totalTokens = "total_tokens"
        case cacheShare = "cache_share"
        case responses
        case toolCalls = "tool_calls"
    }

    func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encode(date, forKey: .date)
        if let model {
            try c.encode(model, forKey: .model)
        } else {
            try c.encodeNil(forKey: .model)
        }
        try c.encode(displayName, forKey: .displayName)
        try c.encode(source, forKey: .source)
        try c.encode(inputTokens, forKey: .inputTokens)
        try c.encode(outputTokens, forKey: .outputTokens)
        try c.encode(cacheReadTokens, forKey: .cacheReadTokens)
        try c.encode(totalTokens, forKey: .totalTokens)
        if let cacheShare {
            try c.encode(cacheShare, forKey: .cacheShare)
        } else {
            try c.encodeNil(forKey: .cacheShare)
        }
        try c.encode(responses, forKey: .responses)
        try c.encode(toolCalls, forKey: .toolCalls)
    }
}

struct RemoteHourlyPromptBucket: Equatable, Sendable, Encodable {
    let bucketStart: String
    let source: String
    let userPrompts: Int

    private enum CodingKeys: String, CodingKey {
        case bucketStart = "bucket_start"
        case source
        case userPrompts = "user_prompts"
    }
}

struct RemoteDailyPromptBucket: Equatable, Sendable, Encodable {
    let date: String
    let source: String
    let userPrompts: Int

    private enum CodingKeys: String, CodingKey {
        case date
        case source
        case userPrompts = "user_prompts"
    }
}

struct RemoteUsageBuckets: Equatable, Sendable, Encodable {
    let hourlyWindowHours: Int
    let dailyWindowDays: Int
    let hourly: [RemoteHourlyBucket]
    let daily: [RemoteDailyBucket]
    let hourlyPrompts: [RemoteHourlyPromptBucket]
    let dailyPrompts: [RemoteDailyPromptBucket]

    private enum CodingKeys: String, CodingKey {
        case hourlyWindowHours = "hourly_window_hours"
        case dailyWindowDays = "daily_window_days"
        case hourly
        case daily
        case hourlyPrompts = "hourly_prompts"
        case dailyPrompts = "daily_prompts"
    }
}

struct RemoteUsageData: Equatable, Sendable, Encodable {
    let generatedAt: String
    let fileCount: Int
    let readFailures: Int
    let summary: RemoteSummaryCollection
    let buckets: RemoteUsageBuckets

    private enum CodingKeys: String, CodingKey {
        case generatedAt = "generated_at"
        case fileCount = "file_count"
        case readFailures = "read_failures"
        case summary
        case buckets
    }

    static func empty(now: Date = .now) -> RemoteUsageData {
        RemoteUsageBuilder.build(responses: [], userInputs: [], fileCount: 0, readFailures: 0, now: now)
    }
}

// MARK: - Usage Aggregation Builder

enum RemoteUsageBuilder {
    private struct HourlyKey: Hashable {
        let bucketStart: Date
        let source: UsageSource
        let model: String?
    }

    private struct DailyKey: Hashable {
        let dayStart: Date
        let source: UsageSource
        let model: String?
    }

    private struct PromptHourlyKey: Hashable {
        let bucketStart: Date
        let source: UsageSource
    }

    private struct PromptDailyKey: Hashable {
        let dayStart: Date
        let source: UsageSource
    }

    static func build(
        responses: [UsageResponse],
        userInputs: [UsageUserInput],
        fileCount: Int,
        readFailures: Int,
        now: Date,
        calendar: Calendar = UsageCalendar.shanghai
    ) -> RemoteUsageData {
        let summary = RemoteSummaryCollection(
            today: buildRangeSummary(responses: responses, userInputs: userInputs, range: .today, now: now, calendar: calendar),
            week: buildRangeSummary(responses: responses, userInputs: userInputs, range: .week, now: now, calendar: calendar),
            month: buildRangeSummary(responses: responses, userInputs: userInputs, range: .month, now: now, calendar: calendar),
            all: buildRangeSummary(responses: responses, userInputs: userInputs, range: .all, now: now, calendar: calendar)
        )

        let currentHourStart = calendar.dateInterval(of: .hour, for: now)?.start ?? now
        let hourlyStart = calendar.date(byAdding: .hour, value: -(RemoteSyncProtocol.hourlyWindowHours - 1), to: currentHourStart)
            ?? currentHourStart
        let hourlyEnd = calendar.date(byAdding: .hour, value: 1, to: currentHourStart) ?? now

        let todayStart = calendar.startOfDay(for: now)
        let dailyStart = calendar.date(byAdding: .day, value: -(RemoteSyncProtocol.dailyWindowDays - 1), to: todayStart)
            ?? todayStart
        let dailyEnd = calendar.date(byAdding: .day, value: 1, to: todayStart) ?? now

        var hourlyMap: [HourlyKey: RemoteTokenMetrics] = [:]
        var dailyMap: [DailyKey: RemoteTokenMetrics] = [:]
        var hourlyPromptMap: [PromptHourlyKey: Int] = [:]
        var dailyPromptMap: [PromptDailyKey: Int] = [:]

        for response in responses {
            if response.time >= hourlyStart && response.time < hourlyEnd,
               let hourBucket = calendar.dateInterval(of: .hour, for: response.time)?.start {
                let key = HourlyKey(bucketStart: hourBucket, source: response.source, model: response.model)
                hourlyMap[key, default: RemoteTokenMetrics()].addResponse(
                    tokens: response.tokens,
                    toolCalls: response.toolCalls.count
                )
            }
            if response.time >= dailyStart && response.time < dailyEnd {
                let dayBucket = calendar.startOfDay(for: response.time)
                let key = DailyKey(dayStart: dayBucket, source: response.source, model: response.model)
                dailyMap[key, default: RemoteTokenMetrics()].addResponse(
                    tokens: response.tokens,
                    toolCalls: response.toolCalls.count
                )
            }
        }

        for input in userInputs {
            if input.time >= hourlyStart && input.time < hourlyEnd,
               let hourBucket = calendar.dateInterval(of: .hour, for: input.time)?.start {
                let key = PromptHourlyKey(bucketStart: hourBucket, source: input.source)
                hourlyPromptMap[key, default: 0] += 1
            }
            if input.time >= dailyStart && input.time < dailyEnd {
                let dayBucket = calendar.startOfDay(for: input.time)
                let key = PromptDailyKey(dayStart: dayBucket, source: input.source)
                dailyPromptMap[key, default: 0] += 1
            }
        }

        let hourly = hourlyMap
            .sorted { lhs, rhs in
                if lhs.key.bucketStart != rhs.key.bucketStart { return lhs.key.bucketStart < rhs.key.bucketStart }
                if lhs.key.source.rawValue != rhs.key.source.rawValue { return lhs.key.source.rawValue < rhs.key.source.rawValue }
                return (lhs.key.model ?? "") < (rhs.key.model ?? "")
            }
            .map { key, metrics in
                RemoteHourlyBucket(
                    bucketStart: RemoteSyncDateFormatting.iso8601Shanghai(key.bucketStart, calendar: calendar),
                    model: key.model,
                    displayName: ModelDisplayName(id: key.model).fullLabel,
                    source: key.source.rawValue,
                    inputTokens: metrics.inputTokens,
                    outputTokens: metrics.outputTokens,
                    cacheReadTokens: metrics.cacheReadTokens,
                    totalTokens: metrics.totalTokens,
                    cacheShare: metrics.cacheShare,
                    responses: metrics.responses,
                    toolCalls: metrics.toolCalls
                )
            }

        let daily = dailyMap
            .sorted { lhs, rhs in
                if lhs.key.dayStart != rhs.key.dayStart { return lhs.key.dayStart < rhs.key.dayStart }
                if lhs.key.source.rawValue != rhs.key.source.rawValue { return lhs.key.source.rawValue < rhs.key.source.rawValue }
                return (lhs.key.model ?? "") < (rhs.key.model ?? "")
            }
            .map { key, metrics in
                RemoteDailyBucket(
                    date: RemoteSyncDateFormatting.dateKeyShanghai(key.dayStart, calendar: calendar),
                    model: key.model,
                    displayName: ModelDisplayName(id: key.model).fullLabel,
                    source: key.source.rawValue,
                    inputTokens: metrics.inputTokens,
                    outputTokens: metrics.outputTokens,
                    cacheReadTokens: metrics.cacheReadTokens,
                    totalTokens: metrics.totalTokens,
                    cacheShare: metrics.cacheShare,
                    responses: metrics.responses,
                    toolCalls: metrics.toolCalls
                )
            }

        let hourlyPrompts = hourlyPromptMap
            .sorted { lhs, rhs in
                if lhs.key.bucketStart != rhs.key.bucketStart { return lhs.key.bucketStart < rhs.key.bucketStart }
                return lhs.key.source.rawValue < rhs.key.source.rawValue
            }
            .map { key, count in
                RemoteHourlyPromptBucket(
                    bucketStart: RemoteSyncDateFormatting.iso8601Shanghai(key.bucketStart, calendar: calendar),
                    source: key.source.rawValue,
                    userPrompts: count
                )
            }

        let dailyPrompts = dailyPromptMap
            .sorted { lhs, rhs in
                if lhs.key.dayStart != rhs.key.dayStart { return lhs.key.dayStart < rhs.key.dayStart }
                return lhs.key.source.rawValue < rhs.key.source.rawValue
            }
            .map { key, count in
                RemoteDailyPromptBucket(
                    date: RemoteSyncDateFormatting.dateKeyShanghai(key.dayStart, calendar: calendar),
                    source: key.source.rawValue,
                    userPrompts: count
                )
            }

        return RemoteUsageData(
            generatedAt: RemoteSyncDateFormatting.iso8601Shanghai(now, calendar: calendar),
            fileCount: fileCount,
            readFailures: readFailures,
            summary: summary,
            buckets: RemoteUsageBuckets(
                hourlyWindowHours: RemoteSyncProtocol.hourlyWindowHours,
                dailyWindowDays: RemoteSyncProtocol.dailyWindowDays,
                hourly: hourly,
                daily: daily,
                hourlyPrompts: hourlyPrompts,
                dailyPrompts: dailyPrompts
            )
        )
    }

    private static func buildRangeSummary(
        responses: [UsageResponse],
        userInputs: [UsageUserInput],
        range: UsageRange,
        now: Date,
        calendar: Calendar
    ) -> RemoteRangeSummary {
        let interval = range.interval(containing: now, calendar: calendar)
        var overall = RemoteTokenMetrics()
        var byModel: [String?: RemoteTokenMetrics] = [:]
        var bySource: [UsageSource: RemoteTokenMetrics] = [:]

        for input in userInputs where interval?.contains(input.time) ?? true {
            overall.userPrompts += 1
            bySource[input.source, default: RemoteTokenMetrics()].userPrompts += 1
        }

        for response in responses where interval?.contains(response.time) ?? true {
            let toolCount = response.toolCalls.count
            overall.addResponse(tokens: response.tokens, toolCalls: toolCount)
            byModel[response.model, default: RemoteTokenMetrics()].addResponse(tokens: response.tokens, toolCalls: toolCount)
            bySource[response.source, default: RemoteTokenMetrics()].addResponse(tokens: response.tokens, toolCalls: toolCount)
        }

        let models = byModel
            .map { RemoteModelMetrics(model: $0.key, metrics: $0.value) }
            .sorted { lhs, rhs in
                if lhs.totalTokens != rhs.totalTokens { return lhs.totalTokens > rhs.totalTokens }
                if lhs.displayName != rhs.displayName { return lhs.displayName < rhs.displayName }
                return (lhs.model ?? "") < (rhs.model ?? "")
            }

        let sources = bySource
            .map { RemoteSourceMetrics(source: $0.key, metrics: $0.value) }
            .sorted { lhs, rhs in
                if lhs.totalTokens != rhs.totalTokens { return lhs.totalTokens > rhs.totalTokens }
                return lhs.source < rhs.source
            }

        return RemoteRangeSummary(
            overall: RemoteOverallMetrics(overall),
            models: models,
            sources: sources
        )
    }
}

// MARK: - Complete Push Payload

struct RemotePayloadDevice: Equatable, Sendable, Encodable {
    let deviceID: String
    let label: String?
    let hostname: String
    let platform: String
    let osVersion: String
    let arch: String
    let clientKind: String
    let clientVersion: String

    private enum CodingKeys: String, CodingKey {
        case deviceID = "device_id"
        case label
        case hostname
        case platform
        case osVersion = "os_version"
        case arch
        case clientKind = "client_kind"
        case clientVersion = "client_version"
    }

    func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encode(deviceID, forKey: .deviceID)
        if let label {
            try c.encode(label, forKey: .label)
        } else {
            try c.encodeNil(forKey: .label)
        }
        try c.encode(hostname, forKey: .hostname)
        try c.encode(platform, forKey: .platform)
        try c.encode(osVersion, forKey: .osVersion)
        try c.encode(arch, forKey: .arch)
        try c.encode(clientKind, forKey: .clientKind)
        try c.encode(clientVersion, forKey: .clientVersion)
    }
}

struct RemotePayloadMember: Equatable, Sendable, Encodable {
    let displayName: String?
    let primaryAccount: RemoteSyncAccount?
    let accounts: [RemoteSyncAccount]
    let accountSource: RemoteAccountSource
    let accountObservedAt: String?

    private enum CodingKeys: String, CodingKey {
        case displayName = "display_name"
        case primaryAccount = "primary_account"
        case accounts
        case accountSource = "account_source"
        case accountObservedAt = "account_observed_at"
    }

    func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        if let displayName {
            try c.encode(displayName, forKey: .displayName)
        } else {
            try c.encodeNil(forKey: .displayName)
        }
        if let primaryAccount {
            try c.encode(primaryAccount, forKey: .primaryAccount)
        } else {
            try c.encodeNil(forKey: .primaryAccount)
        }
        try c.encode(accounts, forKey: .accounts)
        try c.encode(accountSource, forKey: .accountSource)
        if let accountObservedAt {
            try c.encode(accountObservedAt, forKey: .accountObservedAt)
        } else {
            try c.encodeNil(forKey: .accountObservedAt)
        }
    }
}

struct RemoteSyncPayload: Equatable, Sendable, Encodable {
    let schemaVersion: Int
    let eventID: String
    let trigger: RemoteSyncTrigger
    let sentAt: String
    let timezone: String
    let device: RemotePayloadDevice
    let member: RemotePayloadMember
    let usage: RemoteUsageData

    private enum CodingKeys: String, CodingKey {
        case schemaVersion = "schema_version"
        case eventID = "event_id"
        case trigger
        case sentAt = "sent_at"
        case timezone
        case device
        case member
        case usage
    }

    static func make(
        config: RemoteSyncConfig,
        deviceInfo: RemoteDeviceInfo,
        liveAccounts: [RemoteSyncAccount]?,
        liveObservedAt: Date?,
        usage: RemoteUsageData,
        trigger: RemoteSyncTrigger,
        now: Date = .now,
        eventID: String = UUID().uuidString.lowercased()
    ) -> RemoteSyncPayload {
        let resolvedAccounts: [RemoteSyncAccount]
        let accountSource: RemoteAccountSource
        let observedAt: Date?

        let normalizedLive = liveAccounts.map { RemoteSyncAccount.normalized($0, keepQuota: true) } ?? []
        let normalizedCached = RemoteSyncAccount.normalized(config.cachedAccounts, keepQuota: false)

        if !normalizedLive.isEmpty {
            resolvedAccounts = normalizedLive
            accountSource = .live
            observedAt = liveObservedAt ?? now
        } else if !normalizedCached.isEmpty {
            resolvedAccounts = normalizedCached
            accountSource = .cached
            observedAt = config.accountObservedAt
        } else {
            resolvedAccounts = []
            accountSource = .none
            observedAt = nil
        }

        return RemoteSyncPayload(
            schemaVersion: RemoteSyncProtocol.schemaVersion,
            eventID: eventID,
            trigger: trigger,
            sentAt: RemoteSyncDateFormatting.iso8601Shanghai(now),
            timezone: RemoteSyncProtocol.timezoneIdentifier,
            device: RemotePayloadDevice(
                deviceID: config.deviceID,
                label: config.normalizedDeviceLabel,
                hostname: deviceInfo.hostname,
                platform: deviceInfo.platform,
                osVersion: deviceInfo.osVersion,
                arch: deviceInfo.arch,
                clientKind: deviceInfo.clientKind,
                clientVersion: deviceInfo.clientVersion
            ),
            member: RemotePayloadMember(
                displayName: config.normalizedMemberDisplayName,
                primaryAccount: resolvedAccounts.first,
                accounts: resolvedAccounts,
                accountSource: accountSource,
                accountObservedAt: observedAt.map { RemoteSyncDateFormatting.iso8601Shanghai($0) }
            ),
            usage: usage
        )
    }

    func encodedJSON(prettyPrinted: Bool = false) throws -> Data {
        let encoder = JSONEncoder()
        encoder.outputFormatting = prettyPrinted
            ? [.prettyPrinted, .sortedKeys, .withoutEscapingSlashes]
            : [.withoutEscapingSlashes]
        return try encoder.encode(self)
    }
}

// MARK: - Backoff & HTTP Push Client

enum RemoteSyncBackoff {
    static func delaySeconds(intervalMinutes: Int, consecutiveFailures: Int) -> TimeInterval {
        let baseMinutes = min(max(intervalMinutes, 1), 1440)
        guard consecutiveFailures > 0 else {
            return TimeInterval(baseMinutes * 60)
        }
        let shift = min(consecutiveFailures, 6)
        let multiplied = baseMinutes * (1 << shift)
        let capped = max(baseMinutes, min(multiplied, RemoteSyncProtocol.maxBackoffMinutes))
        return TimeInterval(capped * 60)
    }
}

struct RemoteSyncPushResult: Equatable, Sendable {
    let statusCode: Int
    let sentAt: Date
    let eventID: String
}

enum RemoteSyncError: Error, Equatable, Sendable, LocalizedError {
    case invalidEndpoint(String)
    case invalidToken(String)
    case redirectBlocked(statusCode: Int)
    case unauthorized(statusCode: Int, detail: String?)
    case httpError(statusCode: Int, detail: String?)
    case network(String)
    case encoding(String)

    var isAuthError: Bool {
        if case .unauthorized = self { return true }
        return false
    }

    var errorDescription: String? {
        switch self {
        case .invalidEndpoint(let message):
            return message
        case .invalidToken(let message):
            return message
        case .redirectBlocked(let statusCode):
            return "服务器返回重定向（HTTP \(statusCode)），请填写最终接收地址"
        case .unauthorized(let statusCode, let detail):
            if let detail, !detail.isEmpty {
                return "鉴权失败（HTTP \(statusCode)）：\(detail)"
            }
            return "鉴权失败（HTTP \(statusCode)），请检查 Token"
        case .httpError(let statusCode, let detail):
            if let detail, !detail.isEmpty {
                return "服务端拒绝（HTTP \(statusCode)）：\(detail)"
            }
            return "服务端返回异常（HTTP \(statusCode)）"
        case .network(let message):
            return message
        case .encoding(let message):
            return "数据序列化失败：\(message)"
        }
    }
}

final class RemoteSyncClient: Sendable {
    private final class NoRedirectDelegate: NSObject, URLSessionTaskDelegate, Sendable {
        func urlSession(
            _ session: URLSession,
            task: URLSessionTask,
            willPerformHTTPRedirection response: HTTPURLResponse,
            newRequest request: URLRequest,
            completionHandler: @escaping @Sendable (URLRequest?) -> Void
        ) {
            // Never forward Bearer tokens across redirects.
            completionHandler(nil)
        }
    }

    private let session: URLSession
    private let ownsSession: Bool
    private let redirectDelegate = NoRedirectDelegate()

    init(session: URLSession? = nil) {
        if let session {
            self.session = session
            self.ownsSession = false
        } else {
            let configuration = URLSessionConfiguration.ephemeral
            configuration.httpShouldSetCookies = false
            configuration.requestCachePolicy = .reloadIgnoringLocalCacheData
            configuration.timeoutIntervalForRequest = RemoteSyncProtocol.requestTimeoutSeconds
            configuration.timeoutIntervalForResource = RemoteSyncProtocol.requestTimeoutSeconds
            self.session = URLSession(
                configuration: configuration,
                delegate: redirectDelegate,
                delegateQueue: nil
            )
            self.ownsSession = true
        }
    }

    deinit {
        if ownsSession {
            session.invalidateAndCancel()
        }
    }

    func push(
        payload: RemoteSyncPayload,
        to endpointURL: String,
        token: String,
        now: Date = .now
    ) async throws -> RemoteSyncPushResult {
        let url: URL
        switch RemoteSyncURLValidator.validate(endpointURL) {
        case .empty:
            throw RemoteSyncError.invalidEndpoint("请先填写服务器地址")
        case .invalid(let reason):
            throw RemoteSyncError.invalidEndpoint(reason)
        case .valid(let validURL):
            url = validURL
        }

        if let tokenError = RemoteSyncTokenValidator.validate(token) {
            throw RemoteSyncError.invalidToken(tokenError)
        }

        let body: Data
        do {
            body = try payload.encodedJSON(prettyPrinted: false)
        } catch {
            throw RemoteSyncError.encoding(error.localizedDescription)
        }

        var request = URLRequest(url: url)
        request.httpMethod = "POST"
        request.httpBody = body
        request.timeoutInterval = RemoteSyncProtocol.requestTimeoutSeconds
        request.setValue("application/json; charset=utf-8", forHTTPHeaderField: "Content-Type")
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        request.setValue(
            "AntigravityUsageBar/\(payload.device.clientVersion) (\(payload.device.platform))",
            forHTTPHeaderField: "User-Agent"
        )
        request.setValue(String(payload.schemaVersion), forHTTPHeaderField: "X-Usage-Schema-Version")
        request.setValue(payload.device.deviceID, forHTTPHeaderField: "X-Device-Id")
        let trimmedToken = token.trimmingCharacters(in: .whitespacesAndNewlines)
        if !trimmedToken.isEmpty {
            request.setValue("Bearer \(trimmedToken)", forHTTPHeaderField: "Authorization")
        }

        let bytes: URLSession.AsyncBytes
        let response: URLResponse
        do {
            (bytes, response) = try await session.bytes(for: request, delegate: redirectDelegate)
        } catch is CancellationError {
            throw CancellationError()
        } catch let urlError as URLError where urlError.code == .cancelled && Task.isCancelled {
            throw CancellationError()
        } catch let urlError as URLError {
            throw RemoteSyncError.network(Self.describe(urlError))
        } catch {
            throw RemoteSyncError.network("网络请求失败：\(error.localizedDescription)")
        }

        guard let http = response as? HTTPURLResponse else {
            bytes.task.cancel()
            throw RemoteSyncError.network("未收到有效的 HTTP 响应")
        }

        switch http.statusCode {
        case 200...299:
            bytes.task.cancel()
            return RemoteSyncPushResult(statusCode: http.statusCode, sentAt: now, eventID: payload.eventID)
        case 300...399:
            bytes.task.cancel()
            throw RemoteSyncError.redirectBlocked(statusCode: http.statusCode)
        case 401, 403:
            let responseData = try await Self.readLimitedBody(from: bytes, maxBytes: RemoteSyncProtocol.maxErrorBodyBytes)
            throw RemoteSyncError.unauthorized(statusCode: http.statusCode, detail: Self.extractErrorDetail(from: responseData))
        default:
            let responseData = try await Self.readLimitedBody(from: bytes, maxBytes: RemoteSyncProtocol.maxErrorBodyBytes)
            throw RemoteSyncError.httpError(statusCode: http.statusCode, detail: Self.extractErrorDetail(from: responseData))
        }
    }

    private static func readLimitedBody(from bytes: URLSession.AsyncBytes, maxBytes: Int) async throws -> Data {
        var data = Data()
        data.reserveCapacity(min(maxBytes, 4096))
        do {
            for try await byte in bytes {
                if data.count >= maxBytes {
                    bytes.task.cancel()
                    break
                }
                data.append(byte)
            }
        } catch is CancellationError {
            throw CancellationError()
        } catch let urlError as URLError where urlError.code == .cancelled && Task.isCancelled {
            throw CancellationError()
        } catch {
            // Preserve partial diagnostic bytes if the stream closes early.
        }
        return data
    }

    static func extractErrorDetail(from data: Data) -> String? {
        guard !data.isEmpty else { return nil }
        let limited = data.prefix(RemoteSyncProtocol.maxErrorBodyBytes)
        if let json = try? JSONSerialization.jsonObject(with: limited) as? [String: Any] {
            for key in ["error", "message", "detail"] {
                if let value = json[key] as? String {
                    let cleaned = sanitizeDetail(value)
                    if !cleaned.isEmpty { return cleaned }
                }
            }
        }
        guard let text = String(data: limited, encoding: .utf8) else { return nil }
        let cleaned = sanitizeDetail(text)
        return cleaned.isEmpty ? nil : cleaned
    }

    private static func sanitizeDetail(_ text: String) -> String {
        let singleLine = text
            .components(separatedBy: .whitespacesAndNewlines)
            .filter { !$0.isEmpty }
            .joined(separator: " ")
        if singleLine.count <= RemoteSyncProtocol.maxErrorDetailLength {
            return singleLine
        }
        return String(singleLine.prefix(RemoteSyncProtocol.maxErrorDetailLength)) + "…"
    }

    private static func describe(_ error: URLError) -> String {
        switch error.code {
        case .timedOut:
            return "连接超时（超过 10 秒）"
        case .cannotFindHost, .dnsLookupFailed:
            return "无法解析服务器域名"
        case .cannotConnectToHost:
            return "无法连接到服务器，请确认地址和端口"
        case .notConnectedToInternet, .networkConnectionLost:
            return "网络连接不可用"
        case .serverCertificateUntrusted, .serverCertificateHasBadDate, .serverCertificateNotYetValid,
             .serverCertificateHasUnknownRoot, .secureConnectionFailed:
            return "TLS 证书校验失败"
        default:
            return "网络错误：\(error.localizedDescription)"
        }
    }
}
