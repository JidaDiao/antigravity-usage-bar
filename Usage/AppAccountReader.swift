import Darwin
import Foundation
import os

struct AppAccountQuotaBucket: Codable, Hashable, Sendable {
    let bucketID: String
    let label: String
    let window: String
    let remainingFraction: Double
    let resetTime: String?

    init(
        bucketID: String,
        label: String,
        window: String,
        remainingFraction: Double,
        resetTime: String?
    ) {
        self.bucketID = bucketID
        self.label = label
        self.window = window
        self.remainingFraction = min(max(remainingFraction, 0.0), 1.0)
        self.resetTime = resetTime
    }

    private enum CodingKeys: String, CodingKey {
        case bucketID = "bucket_id"
        case label
        case window
        case remainingFraction = "remaining_fraction"
        case resetTime = "reset_time"
    }
}

struct AppAccountQuotaSnapshot: Codable, Hashable, Sendable {
    let observedAt: String
    let source: String
    let buckets: [AppAccountQuotaBucket]

    private enum CodingKeys: String, CodingKey {
        case observedAt = "observed_at"
        case source
        case buckets
    }
}

struct AppAccountIdentity: Decodable, Hashable, Sendable {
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

    init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        let name = try container.decode(String.self, forKey: .name)
            .trimmingCharacters(in: .whitespacesAndNewlines)
        let email = try container.decode(String.self, forKey: .email)
            .trimmingCharacters(in: .whitespacesAndNewlines)
        let parts = email.split(separator: "@", omittingEmptySubsequences: false)
        guard !name.isEmpty, parts.count == 2, parts.allSatisfy({ !$0.isEmpty }),
              email.rangeOfCharacter(from: .whitespacesAndNewlines.union(.controlCharacters)) == nil else {
            throw DecodingError.dataCorruptedError(forKey: .email, in: container, debugDescription: "Invalid account identity")
        }
        self.name = name
        self.email = email

        // Optional best-effort extraction of tier and local quota snapshots from GetUserStatus.
        // Never fail account identity decoding if Antigravity changes internal payload fields.
        let now = Date()
        let userTier = try? container.decodeIfPresent(RawUserTier.self, forKey: .userTier)
        let planStatus = try? container.decodeIfPresent(RawPlanStatus.self, forKey: .planStatus)
        let topTier = Self.cleanString(try? container.decodeIfPresent(String.self, forKey: .tier))

        let resolvedTier = Self.resolveTierMetadata(
            userTier: userTier,
            planInfo: planStatus?.planInfo,
            topTier: topTier
        )
        self.tierID = resolvedTier.tierID
        self.tierName = resolvedTier.tierName

        let parsedQuota = Self.parseQuotaBuckets(from: container, now: now)
        if !parsedQuota.buckets.isEmpty {
            self.quota = AppAccountQuotaSnapshot(
                observedAt: RemoteSyncDateFormatting.iso8601Shanghai(now),
                source: parsedQuota.source,
                buckets: parsedQuota.buckets
            )
        } else {
            self.quota = nil
        }
    }

    func withQuota(_ nextQuota: AppAccountQuotaSnapshot?) -> AppAccountIdentity {
        AppAccountIdentity(
            name: name,
            email: email,
            tierID: tierID,
            tierName: tierName,
            quota: nextQuota
        )
    }

    func mergedMetadata(with other: AppAccountIdentity) -> AppAccountIdentity {
        AppAccountIdentity(
            name: name,
            email: email,
            tierID: tierID ?? other.tierID,
            tierName: tierName ?? other.tierName,
            quota: Self.preferredQuota(quota, other.quota)
        )
    }

    static func preferredQuota(
        _ lhs: AppAccountQuotaSnapshot?,
        _ rhs: AppAccountQuotaSnapshot?
    ) -> AppAccountQuotaSnapshot? {
        switch (lhs, rhs) {
        case (nil, nil):
            return nil
        case let (a?, nil):
            return a
        case let (nil, b?):
            return b
        case let (a?, b?):
            let lhsRank = quotaSnapshotRank(a)
            let rhsRank = quotaSnapshotRank(b)
            if rhsRank > lhsRank {
                return b
            }
            return a
        }
    }

    private static func quotaSnapshotRank(_ snapshot: AppAccountQuotaSnapshot) -> (Int, Int, Int) {
        let isSummary = snapshot.source == "quota_summary" ? 1 : 0
        let hasWeekly = snapshot.buckets.contains(where: { $0.window == "weekly" }) ? 1 : 0
        return (isSummary, hasWeekly, snapshot.buckets.count)
    }

    static func mergeQuotaSnapshots(
        summary: AppAccountQuotaSnapshot?,
        fallback: AppAccountQuotaSnapshot?
    ) -> AppAccountQuotaSnapshot? {
        guard let summary, !summary.buckets.isEmpty else {
            return fallback
        }
        guard let fallback, !fallback.buckets.isEmpty else {
            return summary
        }
        // Keep authoritative summary buckets and only supplement missing model families from fallback
        // (e.g., older language servers that only return 3p buckets from RetrieveUserQuotaSummary).
        let coveredFamilies = Set(summary.buckets.compactMap { quotaFamilyKey($0.label, bucketID: $0.bucketID) })
        var combined = summary.buckets
        for bucket in fallback.buckets {
            guard combined.count < 64 else { break }
            if let family = quotaFamilyKey(bucket.label, bucketID: bucket.bucketID),
               coveredFamilies.contains(family) {
                continue
            }
            if !combined.contains(where: { $0.label == bucket.label && $0.window == bucket.window }) {
                combined.append(bucket)
            }
        }
        return AppAccountQuotaSnapshot(
            observedAt: summary.observedAt,
            source: summary.source,
            buckets: combined
        )
    }

    private static func quotaFamilyKey(_ label: String, bucketID: String) -> String? {
        let combined = "\(label) \(bucketID)".lowercased()
        if combined.contains("gemini") || combined.contains("argon") || combined.contains("carbon")
            || combined.contains("neon") || combined.contains("hydrogen") || combined.contains("orchestrator") {
            return "gemini"
        }
        if combined.contains("claude") || combined.contains("gpt") || combined.contains("3p")
            || combined.contains("codex") || combined.contains("openai") {
            return "3p"
        }
        return nil
    }

    private static func cleanString(_ value: String?, maxLength: Int = 128) -> String? {
        guard let value else { return nil }
        let trimmed = value.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return nil }
        if trimmed.count > maxLength {
            return String(trimmed.prefix(maxLength))
        }
        return trimmed
    }

    private static func extractUltraMultiplier(from hints: [String]) -> String? {
        let joined = hints.joined(separator: " ").lowercased()
        guard !joined.isEmpty else { return nil }
        // Match standalone multiplier tokens such as "20x", "ultra-20x", "ultra_5x", or "(5x)".
        if joined.range(of: #"(?<![0-9a-z])20x(?![0-9a-z])"#, options: .regularExpression) != nil {
            return "20x"
        }
        if joined.range(of: #"(?<![0-9a-z])5x(?![0-9a-z])"#, options: .regularExpression) != nil {
            return "5x"
        }
        return nil
    }

    private static func fallbackTierName(fromID tierID: String?) -> String? {
        guard let lowered = tierID?.lowercased() else { return nil }
        if lowered.contains("ultra") { return "Google AI Ultra" }
        if lowered.contains("pro") { return "Google AI Pro" }
        if lowered.contains("free") || lowered.contains("starter") { return "Free" }
        return nil
    }

    private static func resolveTierMetadata(
        userTier: RawUserTier?,
        planInfo: RawPlanInfo?,
        topTier: String?
    ) -> (tierID: String?, tierName: String?) {
        let tierID = cleanString(userTier?.id)
            ?? cleanString(planInfo?.tier)
            ?? topTier

        let baseName = cleanString(userTier?.preferredName)
            ?? cleanString(userTier?.name)
            ?? cleanString(planInfo?.displayName)
            ?? cleanString(planInfo?.planName)
            ?? fallbackTierName(fromID: tierID)
            ?? topTier

        let hintCandidates = [
            cleanString(userTier?.id, maxLength: 256),
            cleanString(userTier?.preferredName, maxLength: 256),
            cleanString(userTier?.name, maxLength: 256),
            cleanString(userTier?.description, maxLength: 256),
            cleanString(planInfo?.tier, maxLength: 256),
            cleanString(planInfo?.displayName, maxLength: 256),
            cleanString(planInfo?.planName, maxLength: 256),
            cleanString(planInfo?.description, maxLength: 256),
            topTier,
        ].compactMap { $0 }

        var resolvedName = baseName
        if let multiplier = extractUltraMultiplier(from: hintCandidates) {
            let lowerBase = (resolvedName ?? "").lowercased()
            let lowerAll = hintCandidates.joined(separator: " ").lowercased()
            let isUltraContext = lowerBase.contains("ultra") || lowerAll.contains("ultra")
            if isUltraContext {
                if let current = resolvedName {
                    if extractUltraMultiplier(from: [current]) == nil {
                        resolvedName = cleanString("\(current) \(multiplier)")
                    }
                } else {
                    resolvedName = "Google AI Ultra \(multiplier)"
                }
            }
        }

        return (tierID, resolvedName)
    }

    private static func cleanResetTime(_ value: String?) -> (raw: String, date: Date)? {
        guard let cleaned = cleanString(value, maxLength: 64),
              let parsed = RemoteSyncDateFormatting.parseISO8601(cleaned) else {
            return nil
        }
        return (cleaned, parsed)
    }

    private static func normalizeWindow(
        hints: [String?],
        resetDate: Date?,
        now: Date
    ) -> String {
        for hint in hints {
            guard let cleaned = cleanString(hint, maxLength: 64)?.lowercased() else { continue }
            if cleaned.contains("week")
                || cleaned.range(
                    of: #"(?<![a-z0-9])(?:7d|7[_ ]?days?|168h|168[_ ]?hours?|10080m?)(?![a-z0-9])"#,
                    options: .regularExpression
                ) != nil {
                return "weekly"
            }
            if cleaned.contains("daily")
                || cleaned.range(
                    of: #"(?<![a-z0-9])(?:24h|24[_ ]?hours?|1440m?|1[_ ]?day|day)(?![a-z0-9])"#,
                    options: .regularExpression
                ) != nil {
                return "daily"
            }
            if cleaned.contains("session") || cleaned.contains("hourly")
                || cleaned.range(
                    of: #"(?<![a-z0-9])(?:5h|5[_ ]?hours?|five[_ ]?hours?|300m|hours?)(?![a-z0-9])"#,
                    options: .regularExpression
                ) != nil {
                return "5h"
            }
        }
        if let resetDate {
            let remaining = resetDate.timeIntervalSince(now)
            if remaining > 36 * 3600 {
                return "weekly"
            }
            if remaining > 6 * 3600 {
                return "daily"
            }
            return "5h"
        }
        if let firstHint = hints.first, let firstRaw = cleanString(firstHint, maxLength: 64)?.lowercased() {
            return String(firstRaw.prefix(32))
        }
        return "model"
    }

    private static func modelQuotaGroupLabel(label: String?, modelID: String?) -> String {
        let combined = "\(label ?? "") \(modelID ?? "")".lowercased()
        if combined.contains("gemini")
            || combined.contains("argon")
            || combined.contains("carbon")
            || combined.contains("neon")
            || combined.contains("hydrogen")
            || combined.contains("orchestrator") {
            return "Gemini Models"
        }
        if combined.contains("claude")
            || combined.contains("gpt")
            || combined.contains("codex")
            || combined.contains("openai") {
            return "Claude and GPT models"
        }
        return cleanString(label, maxLength: 128) ?? cleanString(modelID, maxLength: 128) ?? "Models"
    }

    private static func extractString(_ dict: [String: Any], keys: [String], maxLength: Int = 128) -> String? {
        for key in keys {
            if let value = dict[key] as? String, let cleaned = cleanString(value, maxLength: maxLength) {
                return cleaned
            }
        }
        return nil
    }

    private static func extractDouble(_ dict: [String: Any], keys: [String]) -> Double? {
        for key in keys {
            guard let raw = dict[key] else { continue }
            if let num = raw as? NSNumber {
                // Reject booleans bridged as NSNumber.
                if CFGetTypeID(num) == CFBooleanGetTypeID() { continue }
                let d = num.doubleValue
                if d.isFinite { return d }
            }
        }
        return nil
    }

    /// Parses `/exa.language_server_pb.LanguageServerService/RetrieveUserQuotaSummary` responses.
    /// Supports both camelCase and snake_case keys and common envelope wrappers (`groups`, `response.groups`,
    /// `quotaSummary.groups`, `userQuotaSummary.groups`, `quotaGroups`, `modelQuotaGroups`, `quotaInfo`).
    static func parseQuotaSummarySnapshot(from data: Data, now: Date = .now) -> AppAccountQuotaSnapshot? {
        guard let root = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else {
            return nil
        }

        let groupKeys = ["groups", "quotaGroups", "quota_groups", "modelQuotaGroups", "model_quota_groups", "quotaInfo", "quota_info"]
        let envelopeKeys = ["response", "quotaSummary", "quota_summary", "userQuotaSummary", "user_quota_summary", "summary", "userStatus", "user_status"]

        var rawGroups: [[String: Any]]?
        for key in groupKeys {
            if let list = root[key] as? [[String: Any]], !list.isEmpty {
                rawGroups = list
                break
            }
        }
        if rawGroups == nil {
            for envKey in envelopeKeys {
                if let nested = root[envKey] as? [String: Any] {
                    for key in groupKeys {
                        if let list = nested[key] as? [[String: Any]], !list.isEmpty {
                            rawGroups = list
                            break
                        }
                    }
                    if rawGroups != nil { break }
                }
            }
        }

        guard let groups = rawGroups, !groups.isEmpty else {
            return nil
        }

        var merged: [(bucket: AppAccountQuotaBucket, resetDate: Date?)] = []
        var indexByKey: [String: Int] = [:]

        for group in groups {
            let groupLabel = extractString(
                group,
                keys: ["displayName", "display_name", "name", "title", "label", "groupName", "group_name", "id", "groupId", "group_id"],
                maxLength: 128
            ) ?? "Models"

            let bucketListKeys = ["buckets", "windows", "limits", "quotas", "quotaBuckets", "quota_buckets"]
            var rawBuckets: [[String: Any]] = []
            for key in bucketListKeys {
                if let list = group[key] as? [[String: Any]] {
                    rawBuckets = list
                    break
                }
            }
            if rawBuckets.isEmpty,
               (extractDouble(group, keys: ["remainingFraction", "remaining_fraction"]) != nil
                || extractString(group, keys: ["resetTime", "reset_time"]) != nil) {
                rawBuckets = [group]
            }

            for bucket in rawBuckets {
                let rawReset = extractString(bucket, keys: ["resetTime", "reset_time"], maxLength: 64)
                let parsedReset = cleanResetTime(rawReset)
                let fraction: Double
                if let rawFrac = extractDouble(bucket, keys: ["remainingFraction", "remaining_fraction"]) {
                    fraction = min(max(rawFrac, 0.0), 1.0)
                } else if parsedReset != nil {
                    // Proto3 omits default 0.0 float values when a valid resetTime marks an exhausted window.
                    fraction = 0.0
                } else {
                    continue
                }
                let rawWindow = extractString(
                    bucket,
                    keys: ["window", "windowType", "window_type", "windowDuration", "window_duration", "period", "cadence"],
                    maxLength: 64
                )
                let rawBucketID = extractString(bucket, keys: ["bucketId", "bucket_id", "id"], maxLength: 128)
                let rawBucketName = extractString(bucket, keys: ["displayName", "display_name", "name", "label"], maxLength: 128)
                let window = normalizeWindow(
                    hints: [rawWindow, rawBucketID, rawBucketName],
                    resetDate: parsedReset?.date,
                    now: now
                )
                let rounded = (fraction * 10_000).rounded() / 10_000
                let fallbackID = "\(groupLabel.lowercased().replacingOccurrences(of: " ", with: "-"))-\(window)"
                let bucketID = rawBucketID ?? String(fallbackID.prefix(128))
                let dedupKey = "\(groupLabel)|\(window)"
                mergeBucket(
                    (
                        AppAccountQuotaBucket(
                            bucketID: bucketID,
                            label: groupLabel,
                            window: window,
                            remainingFraction: rounded,
                            resetTime: parsedReset?.raw
                        ),
                        parsedReset?.date
                    ),
                    key: dedupKey,
                    into: &merged,
                    indexByKey: &indexByKey
                )
            }
        }

        let buckets = merged.map(\.bucket)
        guard !buckets.isEmpty else { return nil }
        return AppAccountQuotaSnapshot(
            observedAt: RemoteSyncDateFormatting.iso8601Shanghai(now),
            source: "quota_summary",
            buckets: buckets
        )
    }

    private static func mergeBucket(
        _ incoming: (bucket: AppAccountQuotaBucket, resetDate: Date?),
        key: String,
        into results: inout [(bucket: AppAccountQuotaBucket, resetDate: Date?)],
        indexByKey: inout [String: Int]
    ) {
        if let idx = indexByKey[key] {
            let prev = results[idx]
            let mergedFraction = min(prev.bucket.remainingFraction, incoming.bucket.remainingFraction)
            let mergedReset: (raw: String?, date: Date?)
            switch (prev.resetDate, incoming.resetDate) {
            case let (lhs?, rhs?):
                mergedReset = lhs <= rhs
                    ? (prev.bucket.resetTime, lhs)
                    : (incoming.bucket.resetTime, rhs)
            case let (lhs?, nil):
                mergedReset = (prev.bucket.resetTime, lhs)
            case let (nil, rhs?):
                mergedReset = (incoming.bucket.resetTime, rhs)
            case (nil, nil):
                mergedReset = (nil, nil)
            }
            results[idx] = (
                AppAccountQuotaBucket(
                    bucketID: prev.bucket.bucketID,
                    label: prev.bucket.label,
                    window: prev.bucket.window,
                    remainingFraction: mergedFraction,
                    resetTime: mergedReset.raw
                ),
                mergedReset.date
            )
        } else if results.count < 64 {
            indexByKey[key] = results.count
            results.append(incoming)
        }
    }

    private static func parseQuotaBuckets(
        from container: KeyedDecodingContainer<CodingKeys>,
        now: Date
    ) -> (buckets: [AppAccountQuotaBucket], source: String) {
        var merged: [(bucket: AppAccountQuotaBucket, resetDate: Date?)] = []
        var indexByKey: [String: Int] = [:]

        // Shape A: userStatus.quotaInfo: [{ displayName, buckets: [{ bucketId, window, remainingFraction, resetTime }] }]
        if let groups = try? container.decodeIfPresent([RawQuotaGroup].self, forKey: .quotaInfo) {
            for group in groups {
                let groupLabel = cleanString(group.displayName, maxLength: 128) ?? "Models"
                for bucket in group.buckets ?? [] {
                    let parsedReset = cleanResetTime(bucket.resetTime)
                    let fraction: Double
                    if let rawFrac = bucket.remainingFraction, rawFrac.isFinite {
                        fraction = min(max(rawFrac, 0.0), 1.0)
                    } else if parsedReset != nil {
                        // Proto3 omits default 0.0 float values when a valid resetTime marks an exhausted window.
                        fraction = 0.0
                    } else {
                        continue
                    }
                    let window = normalizeWindow(
                        hints: [bucket.window, bucket.bucketId, bucket.displayName],
                        resetDate: parsedReset?.date,
                        now: now
                    )
                    let rounded = (fraction * 10_000).rounded() / 10_000
                    let fallbackID = "\(groupLabel.lowercased().replacingOccurrences(of: " ", with: "-"))-\(window)"
                    let bucketID = cleanString(bucket.bucketId, maxLength: 128)
                        ?? String(fallbackID.prefix(128))
                    let dedupKey = "\(bucketID)|\(window)"
                    mergeBucket(
                        (
                            AppAccountQuotaBucket(
                                bucketID: bucketID,
                                label: groupLabel,
                                window: window,
                                remainingFraction: rounded,
                                resetTime: parsedReset?.raw
                            ),
                            parsedReset?.date
                        ),
                        key: dedupKey,
                        into: &merged,
                        indexByKey: &indexByKey
                    )
                }
            }
        }

        if !merged.isEmpty {
            return (merged.map(\.bucket), "quota_summary")
        }

        // Shape B: userStatus.cascadeModelConfigData.clientModelConfigs[].quotaInfo.{ remainingFraction, resetTime }
        if let cascade = try? container.decodeIfPresent(RawCascadeModelConfigData.self, forKey: .cascadeModelConfigData) {
            for config in cascade.clientModelConfigs ?? [] {
                guard let q = config.quotaInfo else { continue }
                let parsedReset = cleanResetTime(q.resetTime)
                let fraction: Double
                if let rawFrac = q.remainingFraction, rawFrac.isFinite {
                    fraction = min(max(rawFrac, 0.0), 1.0)
                } else if parsedReset != nil {
                    fraction = 0.0
                } else {
                    continue
                }
                let groupLabel = modelQuotaGroupLabel(label: config.label, modelID: config.modelOrAlias?.model)
                let window = normalizeWindow(hints: [], resetDate: parsedReset?.date, now: now)
                let rounded = (fraction * 10_000).rounded() / 10_000
                let slug = groupLabel.lowercased().replacingOccurrences(of: " ", with: "-")
                let bucketID = String("\(slug)-\(window)".prefix(128))
                let dedupKey = "\(groupLabel)|\(window)"
                mergeBucket(
                    (
                        AppAccountQuotaBucket(
                            bucketID: bucketID,
                            label: groupLabel,
                            window: window,
                            remainingFraction: rounded,
                            resetTime: parsedReset?.raw
                        ),
                        parsedReset?.date
                    ),
                    key: dedupKey,
                    into: &merged,
                    indexByKey: &indexByKey
                )
            }
        }

        return (merged.map(\.bucket), "model_configs_fallback")
    }

    private struct RawUserTier: Decodable {
        let id: String?
        let name: String?
        let preferredName: String?
        let description: String?
    }

    private struct RawPlanInfo: Decodable {
        let planName: String?
        let displayName: String?
        let tier: String?
        let description: String?
    }

    private struct RawPlanStatus: Decodable {
        let planInfo: RawPlanInfo?
    }

    private struct RawQuotaBucketItem: Decodable {
        let bucketId: String?
        let displayName: String?
        let window: String?
        let remainingFraction: Double?
        let resetTime: String?
    }

    private struct RawQuotaGroup: Decodable {
        let displayName: String?
        let buckets: [RawQuotaBucketItem]?
    }

    private struct RawModelOrAlias: Decodable {
        let model: String?
    }

    private struct RawModelQuotaInfo: Decodable {
        let remainingFraction: Double?
        let resetTime: String?
    }

    private struct RawClientModelConfig: Decodable {
        let label: String?
        let modelOrAlias: RawModelOrAlias?
        let quotaInfo: RawModelQuotaInfo?
    }

    private struct RawCascadeModelConfigData: Decodable {
        let clientModelConfigs: [RawClientModelConfig]?
    }

    private enum CodingKeys: String, CodingKey {
        case name, email, tier, userTier, planStatus, quotaInfo, cascadeModelConfigData
    }
}

actor AppAccountReader {
    private static let userStatusPath = "/exa.language_server_pb.LanguageServerService/GetUserStatus"
    private static let quotaSummaryPath = "/exa.language_server_pb.LanguageServerService/RetrieveUserQuotaSummary"
    private static let quotaSummaryBody = Data(
        #"{"metadata":{"ideName":"antigravity","extensionName":"antigravity","locale":"en"}}"#.utf8
    )

    private struct Endpoint: Decodable, Sendable {
        let pid: Int32
        let httpPort: Int
        let csrfToken: String

        var isValid: Bool {
            pid > 1 && kill(pid, 0) == 0 && (1...65535).contains(httpPort)
                && !csrfToken.isEmpty && csrfToken.utf8.allSatisfy({ (0x20...0x7E).contains($0) })
        }

        func makeRequest(path: String, body: Data = Data("{}".utf8)) -> URLRequest? {
            guard isValid, let url = URL(string: "http://127.0.0.1:\(httpPort)\(path)") else {
                return nil
            }
            var request = URLRequest(url: url)
            request.httpMethod = "POST"
            request.httpBody = body
            request.timeoutInterval = 2.0
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
            request.setValue("1", forHTTPHeaderField: "Connect-Protocol-Version")
            request.setValue(csrfToken, forHTTPHeaderField: "x-codeium-csrf-token")
            return request
        }
    }

    private struct StatusResponse: Decodable {
        let userStatus: AppAccountIdentity
    }

    private final class LocalSessionDelegate: NSObject, URLSessionTaskDelegate {
        func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                        newRequest request: URLRequest, completionHandler: @escaping @Sendable (URLRequest?) -> Void) {
            // Never forward the daemon's temporary request token to another endpoint.
            completionHandler(nil)
        }
    }

    private let directory: URL
    private let session: URLSession
    private let ownsSession: Bool

    init(
        geminiRoot: URL = FileManager.default.homeDirectoryForCurrentUser.appending(path: ".gemini"),
        session: URLSession? = nil
    ) {
        directory = geminiRoot.appending(path: "antigravity/daemon", directoryHint: .isDirectory)
        if let session {
            self.session = session
            ownsSession = false
        } else {
            let configuration = URLSessionConfiguration.ephemeral
            configuration.connectionProxyDictionary = [
                "HTTPEnable": 0, "HTTPSEnable": 0, "SOCKSEnable": 0,
                "ProxyAutoConfigEnable": 0, "ProxyAutoDiscoveryEnable": 0,
            ]
            configuration.httpShouldSetCookies = false
            configuration.timeoutIntervalForRequest = 2.0
            configuration.timeoutIntervalForResource = 2.0
            self.session = URLSession(configuration: configuration, delegate: LocalSessionDelegate(), delegateQueue: nil)
            ownsSession = true
        }
    }

    deinit {
        if ownsSession {
            session.invalidateAndCancel()
        }
    }

    private enum ProbeEvent: Sendable {
        case account(AppAccountIdentity?)
        case timedOut
    }

    private final class AccountFetchDelegate: NSObject, URLSessionDataDelegate, Sendable {
        private struct State {
            var continuation: CheckedContinuation<Data?, Never>?
            var task: URLSessionDataTask?
            var buffer = Data()
            var rejected = false
            var completed = false
        }

        private let maxBytes: Int
        private let state = OSAllocatedUnfairLock(initialState: State())

        init(maxBytes: Int) {
            self.maxBytes = maxBytes
        }

        func start(task: URLSessionDataTask, continuation: CheckedContinuation<Data?, Never>) {
            let shouldCancel = state.withLock { state -> Bool in
                if state.completed {
                    return true
                }
                state.task = task
                state.continuation = continuation
                return false
            }
            if shouldCancel {
                task.cancel()
                continuation.resume(returning: nil)
            } else {
                task.resume()
            }
        }

        func cancel() {
            let (task, continuation) = state.withLock { state -> (URLSessionDataTask?, CheckedContinuation<Data?, Never>?) in
                guard !state.completed else { return (nil, nil) }
                state.completed = true
                state.rejected = true
                let t = state.task
                let c = state.continuation
                state.task = nil
                state.continuation = nil
                state.buffer.removeAll(keepingCapacity: false)
                return (t, c)
            }
            task?.cancel()
            continuation?.resume(returning: nil)
        }

        func urlSession(
            _ session: URLSession,
            task: URLSessionTask,
            willPerformHTTPRedirection response: HTTPURLResponse,
            newRequest request: URLRequest,
            completionHandler: @escaping @Sendable (URLRequest?) -> Void
        ) {
            // Never forward the daemon's temporary request token across redirects.
            completionHandler(nil)
        }

        func urlSession(
            _ session: URLSession,
            dataTask: URLSessionDataTask,
            didReceive response: URLResponse,
            completionHandler: @escaping @Sendable (URLSession.ResponseDisposition) -> Void
        ) {
            guard let http = response as? HTTPURLResponse,
                  http.statusCode == 200,
                  response.expectedContentLength <= Int64(maxBytes) else {
                let continuation = state.withLock { state -> CheckedContinuation<Data?, Never>? in
                    guard !state.completed else { return nil }
                    state.completed = true
                    state.rejected = true
                    let c = state.continuation
                    state.continuation = nil
                    state.task = nil
                    state.buffer.removeAll(keepingCapacity: false)
                    return c
                }
                completionHandler(.cancel)
                continuation?.resume(returning: nil)
                return
            }
            if response.expectedContentLength > 0 {
                state.withLock {
                    $0.buffer.reserveCapacity(min(maxBytes, Int(response.expectedContentLength)))
                }
            }
            completionHandler(.allow)
        }

        func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive data: Data) {
            let exceeded = state.withLock { state -> Bool in
                guard !state.completed, !state.rejected else { return false }
                if state.buffer.count + data.count > maxBytes {
                    state.rejected = true
                    state.buffer.removeAll(keepingCapacity: false)
                    return true
                }
                state.buffer.append(data)
                return false
            }
            if exceeded {
                dataTask.cancel()
            }
        }

        func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
            let (continuation, result) = state.withLock { state -> (CheckedContinuation<Data?, Never>?, Data?) in
                guard !state.completed else { return (nil, nil) }
                state.completed = true
                let c = state.continuation
                state.continuation = nil
                state.task = nil
                if error != nil || state.rejected {
                    state.buffer.removeAll(keepingCapacity: false)
                    return (c, nil)
                }
                let data = state.buffer
                state.buffer.removeAll(keepingCapacity: false)
                return (c, data)
            }
            continuation?.resume(returning: result)
        }
    }

    func currentAccounts() async -> [AppAccountIdentity] {
        guard FileSystemProbe.isDirectory(directory.deletingLastPathComponent()),
              FileSystemProbe.isDirectory(directory) else {
            return []
        }
        let paths = (try? FileManager.default.contentsOfDirectory(at: directory, includingPropertiesForKeys: nil)) ?? []
        let endpoints = paths.filter {
            $0.lastPathComponent.wholeMatch(of: /(?:hub|ls)_[a-f0-9-]+\.json/) != nil
        }.compactMap { readEndpoint(at: $0) }.filter(\.isValid)
        guard !endpoints.isEmpty else { return [] }

        return await withTaskGroup(of: ProbeEvent.self) { group in
            for endpoint in endpoints {
                group.addTask { [session] in .account(await Self.readAccount(endpoint, session: session)) }
            }
            group.addTask {
                try? await Task.sleep(for: .seconds(4))
                return .timedOut
            }
            var accounts: [AppAccountIdentity] = []
            var remainingEndpoints = endpoints.count
            for await event in group {
                switch event {
                case .account(let account):
                    if let account { accounts.append(account) }
                    remainingEndpoints -= 1
                    if remainingEndpoints <= 0 {
                        group.cancelAll()
                    }
                case .timedOut:
                    group.cancelAll()
                }
                if remainingEndpoints <= 0 {
                    break
                }
                if case .timedOut = event {
                    break
                }
            }
            var deduped: [AppAccountIdentity] = []
            var indexByEmail: [String: Int] = [:]
            for account in accounts.sorted(by: { ($0.name, $0.email) < ($1.name, $1.email) }) {
                let key = account.email.lowercased()
                if let existingIdx = indexByEmail[key] {
                    deduped[existingIdx] = deduped[existingIdx].mergedMetadata(with: account)
                } else {
                    indexByEmail[key] = deduped.count
                    deduped.append(account)
                }
            }
            return deduped
        }
    }

    private func readEndpoint(at url: URL) -> Endpoint? {
        let descriptor = url.withUnsafeFileSystemRepresentation { path in
            path.map { open($0, O_RDONLY | O_NOFOLLOW | O_NONBLOCK) } ?? -1
        }
        guard descriptor >= 0 else { return nil }
        let file = FileHandle(fileDescriptor: descriptor, closeOnDealloc: true)
        defer { try? file.close() }
        var info = stat()
        guard fstat(descriptor, &info) == 0, info.st_mode & S_IFMT == S_IFREG,
              info.st_uid == geteuid(), info.st_mode & 0o022 == 0,
              let data = try? file.read(upToCount: 65_537), data.count <= 65_536 else { return nil }
        return try? JSONDecoder().decode(Endpoint.self, from: data)
    }

    private static func fetchJSON(_ request: URLRequest, session: URLSession) async -> Data? {
        let limit = 1_048_576
        let task = session.dataTask(with: request)
        let delegate = AccountFetchDelegate(maxBytes: limit)
        task.delegate = delegate

        return await withTaskCancellationHandler {
            await withCheckedContinuation { continuation in
                delegate.start(task: task, continuation: continuation)
            }
        } onCancel: {
            delegate.cancel()
        }
    }

    private static func readAccount(_ endpoint: Endpoint, session: URLSession) async -> AppAccountIdentity? {
        guard let statusReq = endpoint.makeRequest(path: userStatusPath),
              let statusData = await fetchJSON(statusReq, session: session),
              let account = try? JSONDecoder().decode(StatusResponse.self, from: statusData).userStatus else {
            return nil
        }

        // Prefer RetrieveUserQuotaSummary for canonical Gemini & Claude/GPT weekly + 5h buckets;
        // fall back to GetUserStatus model-config buckets when unsupported.
        var summarySnapshot: AppAccountQuotaSnapshot?
        if let summaryReq = endpoint.makeRequest(path: quotaSummaryPath, body: quotaSummaryBody),
           let summaryData = await fetchJSON(summaryReq, session: session) {
            summarySnapshot = AppAccountIdentity.parseQuotaSummarySnapshot(from: summaryData)
        }
        if summarySnapshot == nil,
           let emptySummaryReq = endpoint.makeRequest(path: quotaSummaryPath, body: Data("{}".utf8)),
           let summaryData = await fetchJSON(emptySummaryReq, session: session) {
            summarySnapshot = AppAccountIdentity.parseQuotaSummarySnapshot(from: summaryData)
        }

        if let mergedQuota = AppAccountIdentity.mergeQuotaSnapshots(summary: summarySnapshot, fallback: account.quota) {
            return account.withQuota(mergedQuota)
        }
        return account
    }
}
