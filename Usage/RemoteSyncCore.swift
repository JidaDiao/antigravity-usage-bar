import Darwin
import Foundation
import os
import SystemConfiguration

// MARK: - Protocol Constants & Enums

enum RemoteSyncProtocol {
    static let schemaVersion = 1
    static let timezoneIdentifier = "Asia/Shanghai"
    static let hourlyWindowHours = 192
    static let dailyWindowDays = 90
    static let requestTimeoutSeconds: TimeInterval = 10
    static let maxErrorBodyBytes = 16_384
    static let maxSuccessBodyBytes = 524_288
    static let maxErrorDetailLength = 200
    static let maxBackoffMinutes = 60

    static func quotaCheckURL(from pushURL: URL, deviceID: String) -> URL? {
        let trimmedDeviceID = deviceID.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmedDeviceID.isEmpty,
              var components = URLComponents(url: pushURL, resolvingAgainstBaseURL: false) else {
            return nil
        }
        var path = components.path
        while path.count > 1 && path.hasSuffix("/") {
            path.removeLast()
        }
        if path == "/" {
            path = ""
        }
        if path.hasSuffix("/api/v1/usage/push") {
            components.path = String(path.dropLast("/api/v1/usage/push".count)) + "/api/v1/quota/check"
        } else if path.hasSuffix("/usage/push") {
            components.path = String(path.dropLast("/usage/push".count)) + "/quota/check"
        } else if path.hasSuffix("/push") {
            components.path = String(path.dropLast("/push".count)) + "/quota/check"
        } else if let range = path.range(of: "/api/v1/") {
            components.path = String(path[..<range.lowerBound]) + "/api/v1/quota/check"
        } else if path.hasSuffix("/api/v1") {
            components.path = path + "/quota/check"
        } else {
            components.path = "/api/v1/quota/check"
        }
        var items = components.queryItems ?? []
        items.removeAll { $0.name == "device_id" }
        items.append(URLQueryItem(name: "device_id", value: trimmedDeviceID))
        components.queryItems = items
        return components.url
    }

    static func cycleSummaryURL(from pushURL: URL, deviceID: String) -> URL? {
        let trimmedDeviceID = deviceID.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmedDeviceID.isEmpty,
              var components = URLComponents(url: pushURL, resolvingAgainstBaseURL: false) else {
            return nil
        }
        var path = components.path
        while path.count > 1 && path.hasSuffix("/") { path.removeLast() }
        if path == "/" { path = "" }
        if path.hasSuffix("/api/v1/usage/push") {
            components.path = String(path.dropLast("/api/v1/usage/push".count)) + "/api/v1/cycle/summary"
        } else if path.hasSuffix("/usage/push") {
            components.path = String(path.dropLast("/usage/push".count)) + "/cycle/summary"
        } else if path.hasSuffix("/push") {
            components.path = String(path.dropLast("/push".count)) + "/cycle/summary"
        } else if let range = path.range(of: "/api/v1/") {
            components.path = String(path[..<range.lowerBound]) + "/api/v1/cycle/summary"
        } else if path.hasSuffix("/api/v1") {
            components.path = path + "/cycle/summary"
        } else {
            components.path = "/api/v1/cycle/summary"
        }
        var items = components.queryItems ?? []
        items.removeAll { $0.name == "device_id" }
        items.append(URLQueryItem(name: "device_id", value: trimmedDeviceID))
        components.queryItems = items
        return components.url
    }
}

enum CycleState: String, Codable, Sendable {
    case active, exhausted
    case resetIdle = "reset_idle"
    case calendarWeek = "calendar_week"
}

struct RemoteCyclePrevious: Codable, Equatable, Sendable {
    let cycleStart: String?
    let cycleEnd: String?
    let cycleTokens: Int?
    let cycleAPICostUSD: Double?
    let usedFraction: Double?
    let exhaustedAt: String?

    private enum CodingKeys: String, CodingKey {
        case cycleStart = "cycle_start"
        case cycleEnd = "cycle_end"
        case cycleTokens = "cycle_tokens"
        case cycleAPICostUSD = "cycle_api_cost_usd"
        case usedFraction = "used_fraction"
        case exhaustedAt = "exhausted_at"
    }
}

struct RemoteCycleParticipantFamily: Codable, Equatable, Sendable {
    let tokens: Int
    let apiCostUSD: Double
    let shareOfUsed: Double
    let shareOfQuota: Double?

    private enum CodingKeys: String, CodingKey {
        case tokens
        case apiCostUSD = "api_cost_usd"
        case shareOfUsed = "share_of_used"
        case shareOfQuota = "share_of_quota"
    }
}

struct RemoteCycleParticipant: Codable, Equatable, Sendable, Identifiable {
    let userID: Int?
    let userName: String
    let userColor: String?
    let isSelf: Bool
    var cycleTokens: Int
    var shareOfUsed: Double
    let shareOfWeeklyQuota: Double?
    let cycleAPICostUSD: Double?
    var byFamily: [String: RemoteCycleParticipantFamily]

    var id: String { userID.map(String.init) ?? "unassigned:\(userName):\(userColor ?? "slate")" }

    private enum CodingKeys: String, CodingKey {
        case userID = "user_id"
        case userName = "user_name"
        case userColor = "user_color"
        case isSelf = "is_self"
        case cycleTokens = "cycle_tokens"
        case shareOfUsed = "share_of_used"
        case shareOfWeeklyQuota = "share_of_weekly_quota"
        case cycleAPICostUSD = "cycle_api_cost_usd"
        case byFamily = "by_family"
    }

    init(from decoder: Decoder) throws {
        let values = try decoder.container(keyedBy: CodingKeys.self)
        userID = try values.decodeIfPresent(Int.self, forKey: .userID)
        userName = try values.decode(String.self, forKey: .userName)
        userColor = try values.decodeIfPresent(String.self, forKey: .userColor)
        isSelf = try values.decodeIfPresent(Bool.self, forKey: .isSelf) ?? false
        cycleTokens = try values.decode(Int.self, forKey: .cycleTokens)
        shareOfUsed = try values.decode(Double.self, forKey: .shareOfUsed)
        shareOfWeeklyQuota = try values.decodeIfPresent(Double.self, forKey: .shareOfWeeklyQuota)
        cycleAPICostUSD = try values.decodeIfPresent(Double.self, forKey: .cycleAPICostUSD)
        byFamily = try values.decodeIfPresent([String: RemoteCycleParticipantFamily].self, forKey: .byFamily) ?? [:]
    }
}

struct RemoteCycleBucket: Codable, Equatable, Sendable, Identifiable {
    let bucketID: String
    let label: String
    let family: String
    let remainingFraction: Double?
    let usedFraction: Double?
    let resetTime: String?
    let isExpired: Bool
    let resetInSeconds: Int?
    let cycleStart: String?
    let cycleResetAt: String?
    let cycleSource: String?
    let cycleTokens: Int?
    let estimatedFullWeekTokens: Int?
    let segments: [RemoteCycleBucketSegment]
    let cycleAPICostUSD: Double?
    let estimatedFullWeekAPICostUSD: Double?
    let lowConfidence: Bool
    let cycleState: String?
    let isExhausted: Bool
    let exhaustedAt: String?
    let previousCycle: RemoteCyclePrevious?

    var id: String { bucketID }

    private enum CodingKeys: String, CodingKey {
        case bucketID = "bucket_id"
        case label
        case family
        case remainingFraction = "remaining_fraction"
        case usedFraction = "used_fraction"
        case resetTime = "reset_time"
        case isExpired = "is_expired"
        case resetInSeconds = "reset_in_seconds"
        case cycleStart = "cycle_start"
        case cycleResetAt = "cycle_reset_at"
        case cycleSource = "cycle_source"
        case cycleTokens = "cycle_tokens"
        case estimatedFullWeekTokens = "estimated_full_week_tokens"
        case segments
        case cycleAPICostUSD = "cycle_api_cost_usd"
        case estimatedFullWeekAPICostUSD = "estimated_full_week_api_cost_usd"
        case lowConfidence = "low_confidence"
        case cycleState = "cycle_state"
        case isExhausted = "is_exhausted"
        case exhaustedAt = "exhausted_at"
        case previousCycle = "previous_cycle"
    }

    init(from decoder: Decoder) throws {
        let values = try decoder.container(keyedBy: CodingKeys.self)
        bucketID = try values.decode(String.self, forKey: .bucketID)
        label = try values.decode(String.self, forKey: .label)
        family = try values.decode(String.self, forKey: .family)
        remainingFraction = try values.decodeIfPresent(Double.self, forKey: .remainingFraction)
        usedFraction = try values.decodeIfPresent(Double.self, forKey: .usedFraction)
        resetTime = try values.decodeIfPresent(String.self, forKey: .resetTime)
        isExpired = try values.decodeIfPresent(Bool.self, forKey: .isExpired) ?? false
        resetInSeconds = try values.decodeIfPresent(Int.self, forKey: .resetInSeconds)
        cycleStart = try values.decodeIfPresent(String.self, forKey: .cycleStart)
        cycleResetAt = try values.decodeIfPresent(String.self, forKey: .cycleResetAt)
        cycleSource = try values.decodeIfPresent(String.self, forKey: .cycleSource)
        cycleTokens = try values.decodeIfPresent(Int.self, forKey: .cycleTokens)
        estimatedFullWeekTokens = try values.decodeIfPresent(Int.self, forKey: .estimatedFullWeekTokens)
        segments = try values.decodeIfPresent([RemoteCycleBucketSegment].self, forKey: .segments) ?? []
        cycleAPICostUSD = try values.decodeIfPresent(Double.self, forKey: .cycleAPICostUSD)
        estimatedFullWeekAPICostUSD = try values.decodeIfPresent(Double.self, forKey: .estimatedFullWeekAPICostUSD)
        lowConfidence = try values.decodeIfPresent(Bool.self, forKey: .lowConfidence) ?? false
        cycleState = try values.decodeIfPresent(String.self, forKey: .cycleState)
        isExhausted = try values.decodeIfPresent(Bool.self, forKey: .isExhausted) ?? false
        exhaustedAt = try values.decodeIfPresent(String.self, forKey: .exhaustedAt)
        previousCycle = try values.decodeIfPresent(RemoteCyclePrevious.self, forKey: .previousCycle)
    }
}

struct RemoteCycleBucketSegment: Codable, Equatable, Sendable, Identifiable {
    let userID: Int?
    let userName: String?
    let userColor: String?
    let isSelf: Bool
    let tokens: Int
    let apiCostUSD: Double
    let shareOfUsed: Double
    let shareOfQuota: Double

    var id: String { userID.map(String.init) ?? "unassigned:\(userName ?? "待分配设备"):\(userColor ?? "slate")" }

    private enum CodingKeys: String, CodingKey {
        case userID = "user_id"
        case userName = "user_name"
        case userColor = "user_color"
        case isSelf = "is_self"
        case tokens
        case apiCostUSD = "api_cost_usd"
        case shareOfUsed = "share_of_used"
        case shareOfQuota = "share_of_quota"
    }
}

struct RemoteCyclePool: Codable, Equatable, Sendable, Identifiable {
    let poolID: Int
    let poolName: String
    let poolColor: String?
    let planType: String?
    let isCurrentDevicePool: Bool
    let hasWeeklyQuota: Bool
    let cycleSource: String?
    let cycleStart: String?
    let cycleEnd: String?
    let cycleResetAt: String?
    let resetInSeconds: Int?
    let cycleTotalTokens: Int
    let overallUsedFraction: Double?
    let overallRemainingFraction: Double?
    let observedAt: String?
    let participantCount: Int
    let buckets: [RemoteCycleBucket]
    let participants: [RemoteCycleParticipant]
    let cycleAPICostUSD: Double?
    let estimatedFullWeekAPICostUSD: Double?
    let lowConfidence: Bool
    let estimatedFullWeekTokens: Int?
    let isPartialEstimate: Bool

    var id: Int { poolID }

    private enum CodingKeys: String, CodingKey {
        case poolID = "pool_id"
        case poolName = "pool_name"
        case poolColor = "pool_color"
        case planType = "plan_type"
        case isCurrentDevicePool = "is_current_device_pool"
        case hasWeeklyQuota = "has_weekly_quota"
        case cycleSource = "cycle_source"
        case cycleStart = "cycle_start"
        case cycleEnd = "cycle_end"
        case cycleResetAt = "cycle_reset_at"
        case resetInSeconds = "reset_in_seconds"
        case cycleTotalTokens = "cycle_total_tokens"
        case overallUsedFraction = "overall_used_fraction"
        case overallRemainingFraction = "overall_remaining_fraction"
        case observedAt = "observed_at"
        case participantCount = "participant_count"
        case buckets
        case participants
        case cycleAPICostUSD = "cycle_api_cost_usd"
        case estimatedFullWeekAPICostUSD = "estimated_full_week_api_cost_usd"
        case lowConfidence = "low_confidence"
        case estimatedFullWeekTokens = "estimated_full_week_tokens"
        case isPartialEstimate = "is_partial_estimate"
    }

    init(from decoder: Decoder) throws {
        let values = try decoder.container(keyedBy: CodingKeys.self)
        poolID = try values.decode(Int.self, forKey: .poolID)
        poolName = try values.decode(String.self, forKey: .poolName)
        poolColor = try values.decodeIfPresent(String.self, forKey: .poolColor)
        planType = try values.decodeIfPresent(String.self, forKey: .planType)
        isCurrentDevicePool = try values.decodeIfPresent(Bool.self, forKey: .isCurrentDevicePool) ?? false
        hasWeeklyQuota = try values.decodeIfPresent(Bool.self, forKey: .hasWeeklyQuota) ?? false
        cycleSource = try values.decodeIfPresent(String.self, forKey: .cycleSource)
        cycleStart = try values.decodeIfPresent(String.self, forKey: .cycleStart)
        cycleEnd = try values.decodeIfPresent(String.self, forKey: .cycleEnd)
        cycleResetAt = try values.decodeIfPresent(String.self, forKey: .cycleResetAt)
        resetInSeconds = try values.decodeIfPresent(Int.self, forKey: .resetInSeconds)
        cycleTotalTokens = try values.decode(Int.self, forKey: .cycleTotalTokens)
        overallUsedFraction = try values.decodeIfPresent(Double.self, forKey: .overallUsedFraction)
        overallRemainingFraction = try values.decodeIfPresent(Double.self, forKey: .overallRemainingFraction)
        observedAt = try values.decodeIfPresent(String.self, forKey: .observedAt)
        participantCount = try values.decode(Int.self, forKey: .participantCount)
        buckets = try values.decodeIfPresent([RemoteCycleBucket].self, forKey: .buckets) ?? []
        participants = try values.decodeIfPresent([RemoteCycleParticipant].self, forKey: .participants) ?? []
        cycleAPICostUSD = try values.decodeIfPresent(Double.self, forKey: .cycleAPICostUSD)
        estimatedFullWeekAPICostUSD = try values.decodeIfPresent(Double.self, forKey: .estimatedFullWeekAPICostUSD)
        lowConfidence = try values.decodeIfPresent(Bool.self, forKey: .lowConfidence) ?? false
        estimatedFullWeekTokens = try values.decodeIfPresent(Int.self, forKey: .estimatedFullWeekTokens)
        isPartialEstimate = try values.decodeIfPresent(Bool.self, forKey: .isPartialEstimate) ?? false
    }
}

struct RemoteCycleFallbackGroup: Codable, Equatable, Sendable {
    let cycleStart: String?
    let cycleEnd: String?
    let cycleResetAt: String?
    let cycleSource: String?
    let cycleTotalTokens: Int
    let participantCount: Int
    let participants: [RemoteCycleParticipant]

    private enum CodingKeys: String, CodingKey {
        case cycleStart = "cycle_start"
        case cycleEnd = "cycle_end"
        case cycleResetAt = "cycle_reset_at"
        case cycleSource = "cycle_source"
        case cycleTotalTokens = "cycle_total_tokens"
        case participantCount = "participant_count"
        case participants
    }
}

struct RemoteCycleSummary: Codable, Equatable, Sendable {
    let ok: Bool
    let schemaVersion: Int
    let generatedAt: String
    let timezone: String
    let groupName: String
    let deviceID: String
    let currentUserID: Int?
    let currentUserName: String?
    let defaultPoolID: Int?
    let canSwitchPools: Bool
    let pools: [RemoteCyclePool]
    let fallbackGroup: RemoteCycleFallbackGroup?

    var selectedPool: RemoteCyclePool? {
        if let defaultPoolID, let pool = pools.first(where: { $0.poolID == defaultPoolID }) { return pool }
        return pools.first
    }

    private enum CodingKeys: String, CodingKey {
        case ok
        case schemaVersion = "schema_version"
        case generatedAt = "generated_at"
        case timezone
        case groupName = "group_name"
        case deviceID = "device_id"
        case currentUserID = "current_user_id"
        case currentUserName = "current_user_name"
        case defaultPoolID = "default_pool_id"
        case canSwitchPools = "can_switch_pools"
        case pools
        case fallbackGroup = "fallback_group"
    }
}

struct CycleSummaryStore: Sendable {
    let fileURL: URL

    init(fileURL: URL? = nil) {
        self.fileURL = fileURL ?? FileManager.default.homeDirectoryForCurrentUser
            .appending(path: ".gemini/antigravity-usage/cycle-summary.json")
    }

    func load() -> RemoteCycleSummary? {
        guard let data = try? PrivateAtomicFileWriter.readRegularFile(at: fileURL) else { return nil }
        return try? JSONDecoder().decode(RemoteCycleSummary.self, from: data)
    }

    func save(_ summary: RemoteCycleSummary) throws {
        let data = try JSONEncoder().encode(summary)
        try PrivateAtomicFileWriter.write(data: data, to: fileURL, fileMode: 0o600, restrictDirectoryPermissions: true)
    }
}

extension RemoteCycleBucket {
    var resetDate: Date? {
        resetTime.flatMap(RemoteSyncDateFormatting.parseISO8601)
            ?? cycleResetAt.flatMap(RemoteSyncDateFormatting.parseISO8601)
    }

    func state(at now: Date) -> CycleState {
        let explicit = cycleState.flatMap(CycleState.init(rawValue:))
        if explicit == .calendarWeek || (explicit == nil && cycleSource == "calendar_week") {
            return .calendarWeek
        }
        if let resetDate, now >= resetDate { return .resetIdle }
        if let explicit { return explicit }
        if isExpired || (resetDate == nil && (remainingFraction ?? 0) >= 0.9999) { return .resetIdle }
        return isExhausted || remainingFraction == 0 ? .exhausted : .active
    }

    func previous(at now: Date) -> RemoteCyclePrevious? {
        guard state(at: now) == .resetIdle, let resetDate, now >= resetDate,
              cycleState != CycleState.resetIdle.rawValue else { return previousCycle }
        return RemoteCyclePrevious(
            cycleStart: cycleStart, cycleEnd: resetTime ?? cycleResetAt,
            cycleTokens: cycleTokens, cycleAPICostUSD: cycleAPICostUSD,
            usedFraction: usedFraction, exhaustedAt: exhaustedAt
        )
    }
}

/// Reconcile a cached summary at the reset boundary, including old servers that
/// returned member segments without by_family. Preserve unbucketed usage.
extension RemoteCyclePool {
    func currentUsage(at now: Date) -> (total: Int, members: [RemoteCycleParticipant]) {
        let expired = buckets.isEmpty && cycleSource == "live_quota"
            && (cycleResetAt.flatMap(RemoteSyncDateFormatting.parseISO8601).map { $0 <= now } ?? false)
        var total = expired ? 0 : cycleTotalTokens
        var members = participants
        for bucket in buckets {
            let isIdle = bucket.state(at: now) == .resetIdle
            var removed = 0
            for index in members.indices {
                let id = members[index].userID
                if members[index].byFamily[bucket.family] == nil,
                   let segment = bucket.segments.first(where: { $0.userID == id }) {
                    members[index].byFamily[bucket.family] = RemoteCycleParticipantFamily(
                        tokens: segment.tokens, apiCostUSD: segment.apiCostUSD,
                        shareOfUsed: segment.shareOfUsed, shareOfQuota: segment.shareOfQuota
                    )
                }
                if isIdle {
                    let stale = members[index].byFamily.removeValue(forKey: bucket.family)?.tokens ?? 0
                    members[index].cycleTokens = max(0, members[index].cycleTokens - stale)
                    removed += stale
                }
            }
            if isIdle { total = max(0, total - (bucket.cycleTokens ?? removed)) }
        }
        if total != cycleTotalTokens {
            for index in members.indices {
                if total == 0 { members[index].cycleTokens = 0 }
                members[index].shareOfUsed = total > 0 ? Double(members[index].cycleTokens) / Double(total) : 0
            }
        }
        return (total, members)
    }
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

    static func isLoopbackEndpoint(_ raw: String) -> Bool {
        guard let url = validate(raw).url,
              let rawHost = URLComponents(url: url, resolvingAgainstBaseURL: false)?.host ?? url.host() else {
            return false
        }
        var host = rawHost.lowercased()
        if host.hasPrefix("[") && host.hasSuffix("]") && host.count >= 2 {
            host = String(host.dropFirst().dropLast())
        }
        if host == "localhost" || host == "::1" || host.hasSuffix(".localhost") {
            return true
        }
        let octets = host.split(separator: ".", omittingEmptySubsequences: false)
        if octets.count == 4, octets.allSatisfy({ UInt8($0) != nil }), octets[0] == "127" {
            return true
        }
        return false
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
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.prettyPrinted, .sortedKeys, .withoutEscapingSlashes]
        var data = try encoder.encode(config)
        data.append(0x0A)
        try PrivateAtomicFileWriter.write(data: data, to: fileURL, fileMode: 0o600)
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

enum RemoteSyncFailureKind: Equatable, Sendable {
    case transient
    case permanent
}

enum RemoteSyncBackoff {
    static let transientRetryDelaysSeconds: [TimeInterval] = [15, 30, 60, 120, 300, 600, 900]

    static func delaySeconds(
        intervalMinutes: Int,
        consecutiveFailures: Int,
        failureKind: RemoteSyncFailureKind = .permanent
    ) -> TimeInterval {
        let baseMinutes = min(max(intervalMinutes, 1), 1440)
        guard consecutiveFailures > 0 else {
            return TimeInterval(baseMinutes * 60)
        }
        if failureKind == .transient {
            let index = min(consecutiveFailures - 1, transientRetryDelaysSeconds.count - 1)
            return transientRetryDelaysSeconds[index]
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
    let stale: Bool
    let policy: RemoteQuotaPolicy?
    let policyDecodeWarning: String?

    init(
        statusCode: Int,
        sentAt: Date,
        eventID: String,
        stale: Bool = false,
        policy: RemoteQuotaPolicy? = nil,
        policyDecodeWarning: String? = nil
    ) {
        self.statusCode = statusCode
        self.sentAt = sentAt
        self.eventID = eventID
        self.stale = stale
        self.policy = policy
        self.policyDecodeWarning = policyDecodeWarning
    }
}

struct RemoteQuotaMatchedRule: Codable, Equatable, Sendable {
    let id: Int
    let name: String
    let scopeType: String
    let deviceID: String?
    let userID: Int?
    let accountID: Int?
    let poolID: Int?
    let windowKind: String
    let windowLabel: String?
    let metric: String
    let metricLabel: String?
    let action: String
    let warnRatio: Double?
    let used: Int64
    let limit: Int64
    let ratio: Double
    let status: String
    let resetAt: String?

    init(
        id: Int,
        name: String,
        scopeType: String,
        deviceID: String? = nil,
        userID: Int? = nil,
        accountID: Int? = nil,
        poolID: Int? = nil,
        windowKind: String,
        windowLabel: String? = nil,
        metric: String,
        metricLabel: String? = nil,
        action: String,
        warnRatio: Double? = nil,
        used: Int64,
        limit: Int64,
        ratio: Double,
        status: String,
        resetAt: String? = nil
    ) {
        self.id = id
        self.name = name
        self.scopeType = scopeType
        self.deviceID = deviceID
        self.userID = userID
        self.accountID = accountID
        self.poolID = poolID
        self.windowKind = windowKind
        self.windowLabel = windowLabel
        self.metric = metric
        self.metricLabel = metricLabel
        self.action = action
        self.warnRatio = warnRatio
        self.used = used
        self.limit = limit
        self.ratio = ratio
        self.status = status
        self.resetAt = resetAt
    }

    enum CodingKeys: String, CodingKey {
        case id
        case name
        case scopeType = "scope_type"
        case deviceID = "device_id"
        case userID = "user_id"
        case accountID = "account_id"
        case poolID = "pool_id"
        case windowKind = "window_kind"
        case windowLabel = "window_label"
        case metric
        case metricLabel = "metric_label"
        case action
        case warnRatio = "warn_ratio"
        case used
        case limit
        case ratio
        case status
        case resetAt = "reset_at"
    }
}

struct RemoteQuotaPolicy: Codable, Equatable, Sendable {
    let policySchemaVersion: Int
    let policyID: String
    let deviceID: String
    let guardEnabled: Bool
    let allowed: Bool
    let decision: String
    let failMode: String
    let scopeNote: String?
    let highestRatio: Double
    let suggestedSyncIntervalSeconds: Int?
    let issuedAt: String
    let expiresAt: String
    let ttlSeconds: Int
    let userMessage: String?
    let matchedRule: RemoteQuotaMatchedRule?
    let evaluations: [RemoteQuotaMatchedRule]?
    var rawJSONData: Data? = nil

    init(
        policySchemaVersion: Int,
        policyID: String,
        deviceID: String,
        guardEnabled: Bool,
        allowed: Bool,
        decision: String,
        failMode: String,
        scopeNote: String?,
        highestRatio: Double,
        suggestedSyncIntervalSeconds: Int?,
        issuedAt: String,
        expiresAt: String,
        ttlSeconds: Int,
        userMessage: String?,
        matchedRule: RemoteQuotaMatchedRule?,
        evaluations: [RemoteQuotaMatchedRule]?,
        rawJSONData: Data? = nil
    ) {
        self.policySchemaVersion = policySchemaVersion
        self.policyID = policyID
        self.deviceID = deviceID
        self.guardEnabled = guardEnabled
        self.allowed = allowed
        self.decision = decision
        self.failMode = failMode
        self.scopeNote = scopeNote
        self.highestRatio = highestRatio
        self.suggestedSyncIntervalSeconds = suggestedSyncIntervalSeconds
        self.issuedAt = issuedAt
        self.expiresAt = expiresAt
        self.ttlSeconds = ttlSeconds
        self.userMessage = userMessage
        self.matchedRule = matchedRule
        self.evaluations = evaluations
        self.rawJSONData = rawJSONData
    }

    enum CodingKeys: String, CodingKey {
        case policySchemaVersion = "policy_schema_version"
        case policyID = "policy_id"
        case deviceID = "device_id"
        case guardEnabled = "guard_enabled"
        case allowed
        case decision
        case failMode = "fail_mode"
        case scopeNote = "scope_note"
        case highestRatio = "highest_ratio"
        case suggestedSyncIntervalSeconds = "suggested_sync_interval_seconds"
        case issuedAt = "issued_at"
        case expiresAt = "expires_at"
        case ttlSeconds = "ttl_seconds"
        case userMessage = "user_message"
        case matchedRule = "matched_rule"
        case evaluations
    }

    static func == (lhs: RemoteQuotaPolicy, rhs: RemoteQuotaPolicy) -> Bool {
        lhs.policySchemaVersion == rhs.policySchemaVersion
            && lhs.policyID == rhs.policyID
            && lhs.deviceID == rhs.deviceID
            && lhs.guardEnabled == rhs.guardEnabled
            && lhs.allowed == rhs.allowed
            && lhs.decision == rhs.decision
            && lhs.failMode == rhs.failMode
            && lhs.scopeNote == rhs.scopeNote
            && lhs.highestRatio == rhs.highestRatio
            && lhs.suggestedSyncIntervalSeconds == rhs.suggestedSyncIntervalSeconds
            && lhs.issuedAt == rhs.issuedAt
            && lhs.expiresAt == rhs.expiresAt
            && lhs.ttlSeconds == rhs.ttlSeconds
            && lhs.userMessage == rhs.userMessage
            && lhs.matchedRule == rhs.matchedRule
            && lhs.evaluations == rhs.evaluations
    }

    func isExpired(at date: Date) -> Bool {
        guard let exp = RemoteSyncDateFormatting.parseISO8601(expiresAt) else { return true }
        return date > exp
    }

    var isExpiredNow: Bool {
        isExpired(at: Date())
    }
}

enum QuotaGuardFailMode: String, Codable, CaseIterable, Identifiable, Sendable {
    case open
    case closed

    var id: String { rawValue }

    var title: String {
        switch self {
        case .open: "放行并提醒"
        case .closed: "过期保守拦截"
        }
    }
}

struct QuotaGuardConfig: Codable, Equatable, Sendable {
    var enabled: Bool
    var failMode: QuotaGuardFailMode

    enum CodingKeys: String, CodingKey {
        case enabled
        case failMode = "fail_mode"
    }
}

struct QuotaGuardLoopWarning: Codable, Equatable, Sendable {
    let detectedAt: String
    let conversationID: String
    let count10s: Int
    let message: String

    enum CodingKeys: String, CodingKey {
        case detectedAt = "detected_at"
        case conversationID = "conversation_id"
        case count10s = "count_10s"
        case message
    }
}

struct QuotaGuardRuntimeState: Codable, Equatable, Sendable {
    let updatedAt: String?
    let lastDecision: String?
    let lastReason: String?
    let lastBlockAt: String?
    let lastBlockMessage: String?
    let staleWarning: String?
    let loopWarning: QuotaGuardLoopWarning?

    enum CodingKeys: String, CodingKey {
        case updatedAt = "updated_at"
        case lastDecision = "last_decision"
        case lastReason = "last_reason"
        case lastBlockAt = "last_block_at"
        case lastBlockMessage = "last_block_message"
        case staleWarning = "stale_warning"
        case loopWarning = "loop_warning"
    }
}

struct QuotaGuardStatus: Equatable, Sendable {
    let hookInstalled: Bool
    let scriptInstalled: Bool
    let localEnabled: Bool
    let failMode: QuotaGuardFailMode
    let runtimeState: QuotaGuardRuntimeState?
    let hooksError: String?
    let configError: String?

    init(
        hookInstalled: Bool,
        scriptInstalled: Bool,
        localEnabled: Bool,
        failMode: QuotaGuardFailMode,
        runtimeState: QuotaGuardRuntimeState?,
        hooksError: String?,
        configError: String? = nil
    ) {
        self.hookInstalled = hookInstalled
        self.scriptInstalled = scriptInstalled
        self.localEnabled = localEnabled
        self.failMode = failMode
        self.runtimeState = runtimeState
        self.hooksError = hooksError
        self.configError = configError
    }

    static let empty = QuotaGuardStatus(
        hookInstalled: false,
        scriptInstalled: false,
        localEnabled: false,
        failMode: .open,
        runtimeState: nil,
        hooksError: nil,
        configError: nil
    )

    var isActive: Bool {
        hookInstalled && scriptInstalled && localEnabled
    }
}

struct QuotaGuardPaths: Sendable {
    let guardDir: URL
    let hooksFileURL: URL

    init(guardDir: URL? = nil, hooksFileURL: URL? = nil) {
        let home = FileManager.default.homeDirectoryForCurrentUser
        let gemini = home.appending(path: ".gemini", directoryHint: .isDirectory)
        self.guardDir = guardDir ?? gemini.appending(path: "antigravity-usage", directoryHint: .isDirectory)
        self.hooksFileURL = hooksFileURL ?? gemini
            .appending(path: "config", directoryHint: .isDirectory)
            .appending(path: "hooks.json")
    }

    var policyFileURL: URL { guardDir.appending(path: "quota-policy.json") }
    var configFileURL: URL { guardDir.appending(path: "guard-config.json") }
    var stateFileURL: URL { guardDir.appending(path: "guard-state.json") }
    var scriptFileURL: URL { guardDir.appending(path: "agy-quota-guard.py") }
    var triggerFileURL: URL { guardDir.appending(path: "sync-now.trigger") }
}

enum PrivateAtomicFileWriter {
    static func write(
        data: Data,
        to fileURL: URL,
        fileMode: mode_t = 0o600,
        restrictDirectoryPermissions: Bool = true
    ) throws {
        let directory = fileURL.deletingLastPathComponent()
        if restrictDirectoryPermissions {
            try FileManager.default.createDirectory(
                at: directory,
                withIntermediateDirectories: true,
                attributes: [.posixPermissions: 0o700]
            )
            _ = directory.withUnsafeFileSystemRepresentation { path in
                path.map { chmod($0, 0o700) }
            }
        } else {
            try FileManager.default.createDirectory(
                at: directory,
                withIntermediateDirectories: true,
                attributes: nil
            )
        }

        let tempURL = directory.appending(path: ".\(fileURL.lastPathComponent).\(UUID().uuidString).tmp")
        var openErrno: Int32 = 0
        let fd = tempURL.withUnsafeFileSystemRepresentation { path -> Int32 in
            guard let path else {
                openErrno = EINVAL
                return -1
            }
            let descriptor = open(path, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW, fileMode)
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
            if fchmod(fd, fileMode) != 0 {
                let err = errno
                try? handle.close()
                throw POSIXError(POSIXErrorCode(rawValue: err) ?? .EIO)
            }
            if fsync(fd) != 0 {
                let err = errno
                try? handle.close()
                throw POSIXError(POSIXErrorCode(rawValue: err) ?? .EIO)
            }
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

    static func readRegularFile(at fileURL: URL, maxBytes: Int64 = 1_048_576) throws -> Data {
        var openErrno: Int32 = 0
        let fd = fileURL.withUnsafeFileSystemRepresentation { path -> Int32 in
            guard let path else {
                openErrno = EINVAL
                return -1
            }
            let descriptor = open(path, O_RDONLY | O_NOFOLLOW)
            if descriptor < 0 {
                openErrno = errno
            }
            return descriptor
        }
        guard fd >= 0 else {
            throw POSIXError(POSIXErrorCode(rawValue: openErrno) ?? .EIO)
        }
        let handle = FileHandle(fileDescriptor: fd, closeOnDealloc: true)
        defer { try? handle.close() }
        var info = stat()
        guard fstat(fd, &info) == 0,
              (info.st_mode & S_IFMT) == S_IFREG,
              info.st_size <= maxBytes else {
            throw POSIXError(.EINVAL)
        }
        return (try handle.readToEnd()) ?? Data()
    }
}

struct QuotaPolicyStore: Sendable {
    let paths: QuotaGuardPaths

    init(paths: QuotaGuardPaths = QuotaGuardPaths()) {
        self.paths = paths
    }

    func load() -> RemoteQuotaPolicy? {
        guard let data = try? PrivateAtomicFileWriter.readRegularFile(at: paths.policyFileURL),
              !data.isEmpty,
              var decoded = try? JSONDecoder().decode(RemoteQuotaPolicy.self, from: data) else {
            return nil
        }
        decoded.rawJSONData = data
        return decoded
    }

    func save(_ policy: RemoteQuotaPolicy) throws {
        var data: Data
        if let raw = policy.rawJSONData,
           (try? JSONSerialization.jsonObject(with: raw)) as? [String: Any] != nil,
           (try? JSONDecoder().decode(RemoteQuotaPolicy.self, from: raw)) != nil {
            data = raw
            if data.last != 0x0A {
                data.append(0x0A)
            }
        } else {
            let encoder = JSONEncoder()
            encoder.outputFormatting = [.prettyPrinted, .sortedKeys, .withoutEscapingSlashes]
            data = try encoder.encode(policy)
            data.append(0x0A)
        }
        try PrivateAtomicFileWriter.write(
            data: data,
            to: paths.policyFileURL,
            fileMode: 0o600,
            restrictDirectoryPermissions: true
        )
    }
}

struct QuotaGuardInstaller: Sendable {
    static let hookNamespace = "antigravity-usage-guard"

    static let scriptSource: String = #"""
#!/usr/bin/env python3
"""Antigravity Usage Guard - Local PreInvocation/Stop Hook (Python stdlib only)."""

from __future__ import annotations

from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import stat
import sys
import time


POLICY_FILENAME = "quota-policy.json"
CONFIG_FILENAME = "guard-config.json"
STATE_FILENAME = "guard-state.json"
RATE_FILENAME = "guard-rate.json"
EVENTS_FILENAME = "guard-events.ndjson"
TRIGGER_FILENAME = "sync-now.trigger"
LOCK_FILENAME = "guard.lock"
MAX_EVENT_LINES = 200
MAX_EVENT_BYTES = 64 * 1024
MAX_JSON_BYTES = 1024 * 1024
MAX_STDIN_BYTES = 262144
LOOP_WINDOW_SECONDS = 10.0
LOOP_THRESHOLD = 5
FAST_TRIGGER_RATIO = 0.85
LOCK_WAIT_BUDGET_SECONDS = 0.1
STEADY_ALLOW_SKIP_SECONDS = 60.0


def _parse_cli_args(args: list[str]) -> tuple[str, str | None]:
    mode: str | None = None
    guard_dir_arg: str | None = None
    idx = 0
    while idx < len(args):
        arg = args[idx]
        if arg == "--guard-dir":
            if idx + 1 < len(args):
                guard_dir_arg = args[idx + 1]
                idx += 2
                continue
            idx += 1
            continue
        if arg.startswith("--guard-dir="):
            guard_dir_arg = arg[len("--guard-dir="):]
            idx += 1
            continue
        if not arg.startswith("-") and mode is None:
            mode = arg
        idx += 1
    return mode or "PreInvocation", guard_dir_arg


def _guard_dir(cli_guard_dir: str | None = None) -> Path:
    if isinstance(cli_guard_dir, str) and cli_guard_dir.strip():
        return Path(cli_guard_dir.strip()).expanduser()
    override = os.environ.get("AGY_USAGE_GUARD_DIR", "").strip()
    if override:
        return Path(override).expanduser()
    try:
        script_dir = Path(__file__).resolve().parent
        if (script_dir / CONFIG_FILENAME).exists() or (script_dir / POLICY_FILENAME).exists():
            return script_dir
    except (NameError, OSError, RuntimeError):
        pass
    return Path.home() / ".gemini" / "antigravity-usage"


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _parse_iso(raw: object) -> datetime | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        dt = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=datetime.now().astimezone().tzinfo)
    return dt.astimezone(timezone.utc)


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    tmp = path.with_name(f".{path.name}.tmp.{os.getpid()}.{time.monotonic_ns()}")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    replaced = False
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            try:
                os.fchmod(fh.fileno(), 0o600)
            except OSError:
                pass
        os.replace(tmp, path)
        replaced = True
    finally:
        if not replaced:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass


def _atomic_write_json(path: Path, data: object) -> None:
    _atomic_write_text(path, json.dumps(data, ensure_ascii=False, separators=(",", ":")))


def _read_json_dict(path: Path) -> tuple[dict | None, str | None]:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return None, "missing"
    except OSError:
        return None, "corrupt"
    try:
        with os.fdopen(fd, "rb") as fh:
            info = os.fstat(fh.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_JSON_BYTES:
                return None, "corrupt"
            parsed = json.loads(fh.read().decode("utf-8"))
    except (OSError, ValueError, TypeError):
        return None, "corrupt"
    if not isinstance(parsed, dict):
        return None, "invalid_type"
    return parsed, None


def _append_event(events_path: Path, event: dict) -> None:
    try:
        events_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            os.chmod(events_path.parent, 0o700)
        except OSError:
            pass
        line_bytes = (json.dumps(event, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
        fd = os.open(events_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
        size = 0
        with os.fdopen(fd, "ab") as fh:
            info = os.fstat(fh.fileno())
            if not stat.S_ISREG(info.st_mode):
                return
            try:
                os.fchmod(fh.fileno(), 0o600)
            except OSError:
                pass
            fh.write(line_bytes)
            fh.flush()
            size = os.fstat(fh.fileno()).st_size
        if size > MAX_EVENT_BYTES:
            rfd = os.open(events_path, os.O_RDONLY | os.O_NOFOLLOW)
            with os.fdopen(rfd, "r", encoding="utf-8", errors="replace") as fh:
                if stat.S_ISREG(os.fstat(fh.fileno()).st_mode):
                    lines = fh.read().splitlines()
                    if len(lines) > MAX_EVENT_LINES:
                        lines = lines[-MAX_EVENT_LINES:]
                    _atomic_write_text(events_path, "\n".join(lines) + "\n")
    except OSError:
        pass


def _make_terminate_reply(message: str) -> dict:
    return {
        "injectSteps": [
            {
                "errorMessage": {
                    "userMessage": message,
                }
            }
        ],
        "terminationBehavior": "terminate",
    }


def _evaluate_pre_invocation(guard_dir: Path, hook_payload: dict, now_utc: datetime | None = None) -> tuple[dict, dict]:
    now_dt = now_utc or _now_utc()
    config, _ = _read_json_dict(guard_dir / CONFIG_FILENAME)
    config = config or {}

    if config.get("enabled") is False:
        return {}, {
            "decision": "allow",
            "reason": "local_disabled",
            "stale_warning": None,
            "loop_warning": None,
        }

    policy, policy_err = _read_json_dict(guard_dir / POLICY_FILENAME)

    if policy_err is None and isinstance(policy, dict) and (
        policy.get("guard_enabled") is False or policy.get("decision") == "disabled"
    ):
        return {}, {
            "decision": "allow",
            "reason": "panel_guard_disabled",
            "stale_warning": None,
        }

    cfg_fail = config.get("fail_mode")
    pol_fail = policy.get("fail_mode") if isinstance(policy, dict) else None
    fail_mode = cfg_fail if cfg_fail in ("open", "closed") else (pol_fail if pol_fail in ("open", "closed") else "open")

    stale_reason: str | None = None
    if policy_err is not None or policy is None:
        stale_reason = f"policy_{policy_err or 'missing'}"
    else:
        exp_dt = _parse_iso(policy.get("expires_at"))
        if exp_dt is None:
            stale_reason = "policy_invalid_expiry"
        elif now_dt > exp_dt:
            stale_reason = "policy_expired"

    if stale_reason is not None:
        if fail_mode == "closed":
            msg = (
                "本地预算策略缺失或已过期，当前为保守拦截模式（Fail-Closed）。"
                "请检查 Antigravity Usage Bar / agy-usage 同步状态并刷新策略。"
            )
            return _make_terminate_reply(msg), {
                "decision": "block",
                "reason": stale_reason,
                "message": msg,
                "stale_warning": stale_reason,
            }
        return {}, {
            "decision": "allow",
            "reason": stale_reason,
            "stale_warning": f"预算策略状态异常（{stale_reason}），已按 Fail-Open 放行",
        }

    assert policy is not None

    if policy.get("allowed") is False or policy.get("decision") == "block":
        msg = str(
            policy.get("user_message")
            or "已达到拼车预算上限，已自动暂停本机普通会话调用。"
        )
        return _make_terminate_reply(msg), {
            "decision": "block",
            "reason": "quota_exceeded",
            "message": msg,
            "policy_id": policy.get("policy_id"),
            "stale_warning": None,
        }

    return {}, {
        "decision": "allow",
        "reason": str(policy.get("decision") or "allow"),
        "policy_id": policy.get("policy_id"),
        "stale_warning": None,
    }


def _should_skip_steady_allow_write(state_path: Path, reason: str, now_mono: float) -> bool:
    try:
        st = os.lstat(state_path)
    except OSError:
        return False
    if not stat.S_ISREG(st.st_mode):
        return False
    prev_state, err = _read_json_dict(state_path)
    if err is not None or prev_state is None:
        return False
    if prev_state.get("last_decision") != "allow":
        return False
    if prev_state.get("last_reason") != reason:
        return False
    if prev_state.get("stale_warning") is not None or prev_state.get("loop_warning") is not None:
        return False
    prev_mono = prev_state.get("updated_at_mono")
    if isinstance(prev_mono, (int, float)) and not isinstance(prev_mono, bool):
        elapsed = now_mono - float(prev_mono)
        return 0.0 <= elapsed < STEADY_ALLOW_SKIP_SECONDS
    elapsed_wall = time.time() - st.st_mtime
    return 0.0 <= elapsed_wall < STEADY_ALLOW_SKIP_SECONDS


def _record_pre_invocation_outcome(guard_dir: Path, hook_payload: dict, meta: dict) -> None:
    conv_id = str(hook_payload.get("conversationId") or "").strip()
    now_mono = time.monotonic()
    decision = meta.get("decision", "allow")
    reason = meta.get("reason", "")

    if (
        decision == "allow"
        and not meta.get("stale_warning")
        and not meta.get("loop_warning")
        and _should_skip_steady_allow_write(guard_dir / STATE_FILENAME, reason, now_mono)
    ):
        return

    now_iso = _now_iso()
    lock_path = guard_dir / LOCK_FILENAME
    try:
        guard_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            os.chmod(guard_dir, 0o700)
        except OSError:
            pass
        lock_fd = os.open(lock_path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        with os.fdopen(lock_fd, "r+", encoding="utf-8") as lock_fh:
            deadline = time.monotonic() + LOCK_WAIT_BUDGET_SECONDS
            locked = False
            while True:
                try:
                    fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    locked = True
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        return
                    time.sleep(0.005)
                except OSError:
                    return
            try:
                prev_state, _ = _read_json_dict(guard_dir / STATE_FILENAME)
                loop_warning = prev_state.get("loop_warning") if isinstance(prev_state, dict) else None
                should_log_event = decision == "block" or bool(meta.get("stale_warning"))
                denial_count_10s = 0

                if decision == "block" and conv_id:
                    rate_data, _ = _read_json_dict(guard_dir / RATE_FILENAME)
                    rate_data = rate_data if isinstance(rate_data, dict) else {}
                    cleaned_rates: dict[str, list[float]] = {}
                    for k, ts_list in rate_data.items():
                        if isinstance(ts_list, list):
                            kept = [
                                float(t)
                                for t in ts_list
                                if isinstance(t, (int, float))
                                and not isinstance(t, bool)
                                and 0.0 <= (now_mono - float(t)) <= LOOP_WINDOW_SECONDS
                            ]
                            if kept:
                                cleaned_rates[str(k)] = kept[-200:]
                    conv_list = cleaned_rates.get(conv_id, [])
                    conv_list.append(now_mono)
                    cleaned_rates[conv_id] = conv_list
                    denial_count_10s = len(conv_list)
                    _atomic_write_json(guard_dir / RATE_FILENAME, cleaned_rates)

                    if denial_count_10s >= LOOP_THRESHOLD:
                        loop_warning = {
                            "detected_at": now_iso,
                            "conversation_id": conv_id,
                            "count_10s": denial_count_10s,
                            "message": "检测到疑似子代理在超额后连续重复触发拦截，请在 Antigravity 中手动停止子代理。",
                        }
                        # Throttle NDJSON logging during subagent retry storms.
                        if denial_count_10s > LOOP_THRESHOLD and denial_count_10s % 20 != 0:
                            should_log_event = False
                elif decision == "allow":
                    loop_warning = None

                state_payload = {
                    "updated_at": now_iso,
                    "updated_at_mono": now_mono,
                    "last_decision": decision,
                    "last_reason": reason,
                    "last_conversation_id": conv_id or None,
                    "last_block_at": now_iso if decision == "block" else (prev_state.get("last_block_at") if isinstance(prev_state, dict) else None),
                    "last_block_message": meta.get("message") if decision == "block" else (prev_state.get("last_block_message") if isinstance(prev_state, dict) else None),
                    "stale_warning": meta.get("stale_warning"),
                    "loop_warning": loop_warning,
                }
                _atomic_write_json(guard_dir / STATE_FILENAME, state_payload)

                if should_log_event:
                    event_row = {
                        "at": now_iso,
                        "event": "PreInvocation",
                        "decision": decision,
                        "reason": reason,
                        "conversation_id": conv_id or None,
                    }
                    if denial_count_10s >= LOOP_THRESHOLD:
                        event_row["loop_count_10s"] = denial_count_10s
                    _append_event(guard_dir / EVENTS_FILENAME, event_row)
            finally:
                if locked:
                    try:
                        fcntl.flock(lock_fh.fileno(), fcntl.LOCK_UN)
                    except OSError:
                        pass
    except OSError:
        pass


def _handle_stop(guard_dir: Path) -> dict:
    config, _ = _read_json_dict(guard_dir / CONFIG_FILENAME)
    if isinstance(config, dict) and config.get("enabled") is False:
        return {}

    policy, err = _read_json_dict(guard_dir / POLICY_FILENAME)
    if err is None and policy is not None and policy.get("guard_enabled") is True:
        exp_dt = _parse_iso(policy.get("expires_at"))
        is_expired = exp_dt is None or _now_utc() > exp_dt
        should_trigger = policy.get("decision") == "block" or is_expired
        if not should_trigger:
            if "suggested_sync_interval_seconds" in policy:
                should_trigger = policy.get("suggested_sync_interval_seconds") is not None
            else:
                try:
                    ratio = float(policy.get("highest_ratio") or 0.0)
                except (TypeError, ValueError):
                    ratio = 0.0
                should_trigger = ratio >= FAST_TRIGGER_RATIO
        if should_trigger:
            try:
                guard_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
                try:
                    os.chmod(guard_dir, 0o700)
                except OSError:
                    pass
                trigger_path = guard_dir / TRIGGER_FILENAME
                fd = os.open(
                    trigger_path,
                    os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW,
                    0o600,
                )
                try:
                    os.fchmod(fd, 0o600)
                except OSError:
                    pass
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(f"{time.time():.3f}\n")
            except OSError:
                pass
    return {}


def _read_stdin_json() -> dict:
    try:
        if sys.stdin is None or sys.stdin.isatty():
            return {}
        raw = sys.stdin.read(MAX_STDIN_BYTES)
        if not raw.strip():
            return {}
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except Exception:
        return {}


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    mode, cli_guard_dir = _parse_cli_args(args)

    if mode == "verify":
        try:
            guard_dir = _guard_dir(cli_guard_dir)
            t0 = time.perf_counter()
            reply, meta = _evaluate_pre_invocation(guard_dir, {})
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            print(json.dumps({"ok": True, "elapsed_ms": elapsed_ms, "reply": reply, "meta": meta}, ensure_ascii=False))
        except BaseException as exc:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 0

    try:
        guard_dir = _guard_dir(cli_guard_dir)
        payload = _read_stdin_json()
        if mode == "Stop":
            reply = _handle_stop(guard_dir)
            print(json.dumps(reply, ensure_ascii=False))
            return 0

        reply, meta = _evaluate_pre_invocation(guard_dir, payload)
        try:
            _record_pre_invocation_outcome(guard_dir, payload, meta)
        except Exception:
            pass
        print(json.dumps(reply, ensure_ascii=False))
        return 0
    except BaseException:
        # Never fail-open silently with invalid stdout; always emit valid JSON.
        print("{}")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
"""# + "\n"

    let paths: QuotaGuardPaths

    init(paths: QuotaGuardPaths = QuotaGuardPaths()) {
        self.paths = paths
    }

    static func shellQuote(_ value: String) -> String {
        "'" + value.replacingOccurrences(of: "'", with: "'\\''") + "'"
    }

    static func resolvePython3Path(
        candidates: [String] = ["/opt/homebrew/bin/python3", "/usr/local/bin/python3", "/usr/bin/python3"],
        isExecutable: (String) -> Bool = { FileManager.default.isExecutableFile(atPath: $0) }
    ) -> String {
        for candidate in candidates {
            if isExecutable(candidate) {
                return candidate
            }
        }
        return "/usr/bin/python3"
    }

    private static func isSymlink(at url: URL) -> Bool {
        var info = stat()
        return url.withUnsafeFileSystemRepresentation { path in
            guard let path else { return false }
            return lstat(path, &info) == 0 && (info.st_mode & S_IFMT) == S_IFLNK
        }
    }

    private static func pathExistsIncludingSymlink(at url: URL) -> Bool {
        var info = stat()
        return url.withUnsafeFileSystemRepresentation { path in
            guard let path else { return false }
            return lstat(path, &info) == 0
        }
    }

    func loadStatus() -> QuotaGuardStatus {
        let scriptExists = FileSystemProbe.regularFileStamp(at: paths.scriptFileURL) != nil

        var hookInstalled = false
        var hooksError: String?
        if Self.isSymlink(at: paths.hooksFileURL) {
            hooksError = "hooks.json 是符号链接，无法自动修改"
        } else if Self.pathExistsIncludingSymlink(at: paths.hooksFileURL) {
            if let data = try? PrivateAtomicFileWriter.readRegularFile(at: paths.hooksFileURL),
               !data.isEmpty,
               let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any] {
                if let ns = obj[Self.hookNamespace] as? [String: Any] {
                    let pre = ns["PreInvocation"] as? [[String: Any]]
                    let stop = ns["Stop"] as? [[String: Any]]
                    hookInstalled = (pre?.isEmpty == false) || (stop?.isEmpty == false)
                }
            } else {
                hooksError = "hooks.json 格式无效，无法自动修改"
            }
        }

        var configError: String?
        let config: QuotaGuardConfig
        if Self.pathExistsIncludingSymlink(at: paths.configFileURL) {
            if let data = try? PrivateAtomicFileWriter.readRegularFile(at: paths.configFileURL),
               let decoded = try? JSONDecoder().decode(QuotaGuardConfig.self, from: data) {
                config = decoded
            } else {
                config = QuotaGuardConfig(enabled: true, failMode: .open)
                configError = "guard-config.json 格式无效或损坏"
            }
        } else {
            config = QuotaGuardConfig(enabled: true, failMode: .open)
        }

        let runtimeState: QuotaGuardRuntimeState?
        if let data = try? PrivateAtomicFileWriter.readRegularFile(at: paths.stateFileURL),
           let decoded = try? JSONDecoder().decode(QuotaGuardRuntimeState.self, from: data) {
            runtimeState = decoded
        } else {
            runtimeState = nil
        }

        return QuotaGuardStatus(
            hookInstalled: hookInstalled,
            scriptInstalled: scriptExists,
            localEnabled: config.enabled,
            failMode: config.failMode,
            runtimeState: runtimeState,
            hooksError: hooksError,
            configError: configError
        )
    }

    func install(failMode: QuotaGuardFailMode = .open, pythonPath: String? = nil) throws -> QuotaGuardStatus {
        try withHooksLock {
            guard !Self.isSymlink(at: paths.hooksFileURL) else {
                throw RemoteSyncError.network("hooks.json 是符号链接，已拒绝覆写")
            }
            var hooksObject = try loadHooksDictionary()
            guard let scriptData = Self.scriptSource.data(using: .utf8) else {
                throw RemoteSyncError.encoding("无法编码 Guard 脚本")
            }

            try backupHooksIfNeeded()
            try PrivateAtomicFileWriter.write(
                data: scriptData,
                to: paths.scriptFileURL,
                fileMode: 0o700,
                restrictDirectoryPermissions: true
            )
            try saveConfig(QuotaGuardConfig(enabled: true, failMode: failMode))

            let resolvedPython = pythonPath ?? Self.resolvePython3Path()
            let qPython = Self.shellQuote(resolvedPython)
            let qScript = Self.shellQuote(paths.scriptFileURL.path)
            let qGuardDir = Self.shellQuote(paths.guardDir.path)
            hooksObject[Self.hookNamespace] = [
                "PreInvocation": [
                    [
                        "type": "command",
                        "command": "\(qPython) \(qScript) PreInvocation --guard-dir \(qGuardDir)",
                        "timeout": 2,
                    ]
                ],
                "Stop": [
                    [
                        "type": "command",
                        "command": "\(qPython) \(qScript) Stop --guard-dir \(qGuardDir)",
                        "timeout": 2,
                    ]
                ],
            ]
            try writeHooksDictionary(hooksObject)
            return loadStatus()
        }
    }

    func updateFailMode(_ failMode: QuotaGuardFailMode) throws -> QuotaGuardStatus {
        try withHooksLock {
            let current = loadStatus()
            try saveConfig(QuotaGuardConfig(enabled: current.localEnabled, failMode: failMode))
            return loadStatus()
        }
    }

    func uninstall() throws -> QuotaGuardStatus {
        try withHooksLock {
            guard !Self.isSymlink(at: paths.hooksFileURL) else {
                throw RemoteSyncError.network("hooks.json 是符号链接，已拒绝修改")
            }
            if Self.pathExistsIncludingSymlink(at: paths.hooksFileURL) {
                var hooksObject = try loadHooksDictionary()
                if hooksObject[Self.hookNamespace] != nil {
                    try backupHooksIfNeeded()
                    hooksObject.removeValue(forKey: Self.hookNamespace)
                    try writeHooksDictionary(hooksObject)
                }
            }

            let current = loadStatus()
            if Self.pathExistsIncludingSymlink(at: paths.configFileURL) {
                try saveConfig(QuotaGuardConfig(enabled: false, failMode: current.failMode))
            }

            if Self.pathExistsIncludingSymlink(at: paths.stateFileURL),
               let stateData = try? PrivateAtomicFileWriter.readRegularFile(at: paths.stateFileURL),
               var stateObj = (try? JSONSerialization.jsonObject(with: stateData)) as? [String: Any] {
                if stateObj["loop_warning"] != nil || stateObj["stale_warning"] != nil {
                    stateObj["loop_warning"] = NSNull()
                    stateObj["stale_warning"] = NSNull()
                    if var cleaned = try? JSONSerialization.data(withJSONObject: stateObj, options: [.sortedKeys, .withoutEscapingSlashes]) {
                        cleaned.append(0x0A)
                        try? PrivateAtomicFileWriter.write(
                            data: cleaned,
                            to: paths.stateFileURL,
                            fileMode: 0o600,
                            restrictDirectoryPermissions: true
                        )
                    }
                }
            }
            try? FileManager.default.removeItem(at: paths.triggerFileURL)
            return loadStatus()
        }
    }

    private func withHooksLock<T>(_ body: () throws -> T) throws -> T {
        let lockDir = paths.hooksFileURL.deletingLastPathComponent()
        try FileManager.default.createDirectory(at: lockDir, withIntermediateDirectories: true)
        let lockURL = lockDir.appending(path: ".hooks.json.lock")
        var openErrno: Int32 = 0
        let fd = lockURL.withUnsafeFileSystemRepresentation { path -> Int32 in
            guard let path else {
                openErrno = EINVAL
                return -1
            }
            let descriptor = open(path, O_CREAT | O_RDWR | O_NOFOLLOW, 0o600)
            if descriptor < 0 {
                openErrno = errno
            }
            return descriptor
        }
        guard fd >= 0 else {
            throw POSIXError(POSIXErrorCode(rawValue: openErrno) ?? .EIO)
        }
        defer {
            _ = flock(fd, LOCK_UN)
            close(fd)
        }
        while flock(fd, LOCK_EX) != 0 {
            if errno == EINTR { continue }
            throw POSIXError(POSIXErrorCode(rawValue: errno) ?? .EIO)
        }
        return try body()
    }

    private func saveConfig(_ config: QuotaGuardConfig) throws {
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.prettyPrinted, .sortedKeys, .withoutEscapingSlashes]
        var data = try encoder.encode(config)
        data.append(0x0A)
        try PrivateAtomicFileWriter.write(
            data: data,
            to: paths.configFileURL,
            fileMode: 0o600,
            restrictDirectoryPermissions: true
        )
    }

    private func loadHooksDictionary() throws -> [String: Any] {
        guard !Self.isSymlink(at: paths.hooksFileURL) else {
            throw RemoteSyncError.network("hooks.json 是符号链接，已拒绝修改")
        }
        guard Self.pathExistsIncludingSymlink(at: paths.hooksFileURL) else {
            return [:]
        }
        let data = try PrivateAtomicFileWriter.readRegularFile(at: paths.hooksFileURL)
        guard !data.isEmpty,
              let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else {
            throw RemoteSyncError.network("现有 hooks.json 不是有效的 JSON 对象，已中止以防覆盖")
        }
        return obj
    }

    private func backupHooksIfNeeded() throws {
        guard !Self.isSymlink(at: paths.hooksFileURL) else {
            throw RemoteSyncError.network("hooks.json 是符号链接，已拒绝备份")
        }
        guard Self.pathExistsIncludingSymlink(at: paths.hooksFileURL) else { return }
        let data = try PrivateAtomicFileWriter.readRegularFile(at: paths.hooksFileURL)
        let now = Date()
        let formatter = DateFormatter()
        formatter.calendar = Calendar(identifier: .gregorian)
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.timeZone = TimeZone(secondsFromGMT: 0)
        formatter.dateFormat = "yyyyMMdd'T'HHmmssSSS'Z'"
        let suffix = String(UUID().uuidString.prefix(4)).lowercased()
        let stamp = "\(formatter.string(from: now))-\(suffix)"
        let backupURL = paths.hooksFileURL.deletingLastPathComponent()
            .appending(path: "hooks.json.bak.\(stamp)")
        try PrivateAtomicFileWriter.write(
            data: data,
            to: backupURL,
            fileMode: 0o600,
            restrictDirectoryPermissions: false
        )
        pruneHooksBackups(keep: 5)
    }

    private func pruneHooksBackups(keep: Int) {
        let dir = paths.hooksFileURL.deletingLastPathComponent()
        guard let entries = try? FileManager.default.contentsOfDirectory(
            at: dir,
            includingPropertiesForKeys: [.contentModificationDateKey, .isSymbolicLinkKey],
            options: []
        ) else {
            return
        }
        let backups = entries.filter { url in
            url.lastPathComponent.hasPrefix("hooks.json.bak.") && !Self.isSymlink(at: url)
        }
        let sorted = backups.sorted { lhs, rhs in
            let lDate = (try? lhs.resourceValues(forKeys: [.contentModificationDateKey]).contentModificationDate) ?? .distantPast
            let rDate = (try? rhs.resourceValues(forKeys: [.contentModificationDateKey]).contentModificationDate) ?? .distantPast
            if lDate != rDate {
                return lDate > rDate
            }
            return lhs.lastPathComponent > rhs.lastPathComponent
        }
        for old in sorted.dropFirst(keep) {
            try? FileManager.default.removeItem(at: old)
        }
    }

    private func writeHooksDictionary(_ dict: [String: Any]) throws {
        var data = try JSONSerialization.data(withJSONObject: dict, options: [.prettyPrinted, .sortedKeys, .withoutEscapingSlashes])
        data.append(0x0A)
        try PrivateAtomicFileWriter.write(
            data: data,
            to: paths.hooksFileURL,
            fileMode: 0o600,
            restrictDirectoryPermissions: false
        )
    }
}

enum RemoteSyncError: Error, Equatable, Sendable, LocalizedError {
    case invalidEndpoint(String)
    case invalidToken(String)
    case redirectBlocked(statusCode: Int)
    case unauthorized(statusCode: Int, detail: String?)
    case httpError(statusCode: Int, detail: String?)
    case cycleDeviceNotFound
    case network(String)
    case encoding(String)

    var isAuthError: Bool {
        if case .unauthorized = self { return true }
        return false
    }

    var failureKind: RemoteSyncFailureKind {
        switch self {
        case .network:
            return .transient
        case .httpError(let statusCode, _):
            return (statusCode >= 500 || statusCode == 408 || statusCode == 429) ? .transient : .permanent
        case .invalidEndpoint, .invalidToken, .redirectBlocked, .unauthorized, .encoding, .cycleDeviceNotFound:
            return .permanent
        }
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
        case .cycleDeviceNotFound:
            return "等待本机首次推送后获取团队本期数据"
        case .network(let message):
            return message
        case .encoding(let message):
            return "数据序列化失败：\(message)"
        }
    }
}

final class RemoteSyncClient: Sendable {
    private final class LimitedResponseDelegate: NSObject, URLSessionDataDelegate, Sendable {
        private struct State {
            var continuation: CheckedContinuation<(HTTPURLResponse, Data), Error>?
            var task: URLSessionDataTask?
            var httpResponse: HTTPURLResponse?
            var maxBytes = 0
            var buffer = Data()
            var truncatedByLimit = false
            var cancelledByCaller = false
            var completed = false
        }

        private let maxBytesForStatus: @Sendable (Int) -> Int
        private let state = OSAllocatedUnfairLock(initialState: State())

        init(maxBytesForStatus: @escaping @Sendable (Int) -> Int) {
            self.maxBytesForStatus = maxBytesForStatus
        }

        func start(task: URLSessionDataTask, continuation: CheckedContinuation<(HTTPURLResponse, Data), Error>) {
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
                continuation.resume(throwing: CancellationError())
            } else {
                task.resume()
            }
        }

        func cancelByCaller() {
            let (task, continuation) = state.withLock { state -> (URLSessionDataTask?, CheckedContinuation<(HTTPURLResponse, Data), Error>?) in
                guard !state.completed else { return (nil, nil) }
                state.completed = true
                state.cancelledByCaller = true
                let t = state.task
                let c = state.continuation
                state.task = nil
                state.continuation = nil
                state.buffer.removeAll(keepingCapacity: false)
                return (t, c)
            }
            task?.cancel()
            continuation?.resume(throwing: CancellationError())
        }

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

        func urlSession(
            _ session: URLSession,
            dataTask: URLSessionDataTask,
            didReceive response: URLResponse,
            completionHandler: @escaping @Sendable (URLSession.ResponseDisposition) -> Void
        ) {
            guard let http = response as? HTTPURLResponse else {
                let continuation = state.withLock { state -> CheckedContinuation<(HTTPURLResponse, Data), Error>? in
                    guard !state.completed else { return nil }
                    state.completed = true
                    let c = state.continuation
                    state.continuation = nil
                    state.task = nil
                    return c
                }
                completionHandler(.cancel)
                continuation?.resume(throwing: RemoteSyncError.network("未收到有效的 HTTP 响应"))
                return
            }

            let limit = maxBytesForStatus(http.statusCode)
            if (300...399).contains(http.statusCode) || limit <= 0 {
                let continuation = state.withLock { state -> CheckedContinuation<(HTTPURLResponse, Data), Error>? in
                    guard !state.completed else { return nil }
                    state.completed = true
                    state.httpResponse = http
                    let c = state.continuation
                    state.continuation = nil
                    state.task = nil
                    return c
                }
                completionHandler(.cancel)
                continuation?.resume(returning: (http, Data()))
                return
            }

            state.withLock { state in
                state.httpResponse = http
                state.maxBytes = limit
                state.buffer.reserveCapacity(min(limit, 4096))
            }
            completionHandler(.allow)
        }

        func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive data: Data) {
            let shouldCancel = state.withLock { state -> Bool in
                guard !state.completed, !state.truncatedByLimit else { return false }
                let remaining = state.maxBytes - state.buffer.count
                if remaining > 0 {
                    state.buffer.append(contentsOf: data.prefix(remaining))
                }
                if state.buffer.count >= state.maxBytes {
                    state.truncatedByLimit = true
                    return true
                }
                return false
            }
            if shouldCancel {
                dataTask.cancel()
            }
        }

        func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
            let outcome = state.withLock { state -> (CheckedContinuation<(HTTPURLResponse, Data), Error>?, Result<(HTTPURLResponse, Data), Error>) in
                guard !state.completed else { return (nil, .failure(CancellationError())) }
                state.completed = true
                let c = state.continuation
                state.continuation = nil
                state.task = nil

                if state.cancelledByCaller || Task.isCancelled {
                    state.buffer.removeAll(keepingCapacity: false)
                    return (c, .failure(CancellationError()))
                }
                if let http = state.httpResponse {
                    let data = state.buffer
                    state.buffer.removeAll(keepingCapacity: false)
                    return (c, .success((http, data)))
                }
                state.buffer.removeAll(keepingCapacity: false)
                if let urlError = error as? URLError {
                    return (c, .failure(RemoteSyncError.network(RemoteSyncClient.describe(urlError))))
                }
                if let error {
                    return (c, .failure(RemoteSyncError.network("网络请求失败：\(error.localizedDescription)")))
                }
                return (c, .failure(RemoteSyncError.network("未收到有效的 HTTP 响应")))
            }
            outcome.0?.resume(with: outcome.1)
        }
    }

    private func performLimitedRequest(
        _ request: URLRequest,
        maxBytesForStatus: @escaping @Sendable (Int) -> Int
    ) async throws -> (HTTPURLResponse, Data) {
        let task = session.dataTask(with: request)
        let delegate = LimitedResponseDelegate(maxBytesForStatus: maxBytesForStatus)
        task.delegate = delegate

        return try await withTaskCancellationHandler {
            try await withCheckedThrowingContinuation { continuation in
                delegate.start(task: task, continuation: continuation)
            }
        } onCancel: {
            delegate.cancelByCaller()
        }
    }

    private static func maxBodyBytes(forStatus statusCode: Int) -> Int {
        switch statusCode {
        case 200...299:
            return RemoteSyncProtocol.maxSuccessBodyBytes
        case 300...399:
            return 0
        default:
            return RemoteSyncProtocol.maxErrorBodyBytes
        }
    }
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

    func resetConnections() async {
        guard ownsSession else { return }
        await session.reset()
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

        let (http, responseData) = try await performLimitedRequest(
            request,
            maxBytesForStatus: Self.maxBodyBytes(forStatus:)
        )

        switch http.statusCode {
        case 200...299:
            let parsed = Self.parsePushResponseBody(responseData)
            return RemoteSyncPushResult(
                statusCode: http.statusCode,
                sentAt: now,
                eventID: payload.eventID,
                stale: parsed.stale,
                policy: parsed.policy,
                policyDecodeWarning: parsed.policyDecodeWarning
            )
        case 300...399:
            throw RemoteSyncError.redirectBlocked(statusCode: http.statusCode)
        case 401, 403:
            throw RemoteSyncError.unauthorized(statusCode: http.statusCode, detail: Self.extractErrorDetail(from: responseData))
        default:
            throw RemoteSyncError.httpError(statusCode: http.statusCode, detail: Self.extractErrorDetail(from: responseData))
        }
    }

    func fetchQuotaPolicy(
        from pushEndpointURL: String,
        deviceID: String,
        token: String
    ) async throws -> RemoteQuotaPolicy {
        let validPushURL: URL
        switch RemoteSyncURLValidator.validate(pushEndpointURL) {
        case .empty:
            throw RemoteSyncError.invalidEndpoint("请先填写服务器地址")
        case .invalid(let reason):
            throw RemoteSyncError.invalidEndpoint(reason)
        case .valid(let url):
            validPushURL = url
        }
        guard let checkURL = RemoteSyncProtocol.quotaCheckURL(from: validPushURL, deviceID: deviceID) else {
            throw RemoteSyncError.invalidEndpoint("无法解析策略检查地址")
        }
        if let tokenError = RemoteSyncTokenValidator.validate(token) {
            throw RemoteSyncError.invalidToken(tokenError)
        }

        var request = URLRequest(url: checkURL)
        request.httpMethod = "GET"
        request.timeoutInterval = RemoteSyncProtocol.requestTimeoutSeconds
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        request.setValue(deviceID, forHTTPHeaderField: "X-Device-Id")
        let trimmedToken = token.trimmingCharacters(in: .whitespacesAndNewlines)
        if !trimmedToken.isEmpty {
            request.setValue("Bearer \(trimmedToken)", forHTTPHeaderField: "Authorization")
        }

        let (http, responseData) = try await performLimitedRequest(
            request,
            maxBytesForStatus: Self.maxBodyBytes(forStatus:)
        )

        switch http.statusCode {
        case 200...299:
            let parsed = Self.parsePushResponseBody(responseData)
            guard let policy = parsed.policy else {
                throw RemoteSyncError.network(parsed.policyDecodeWarning ?? "服务端未返回有效策略")
            }
            return policy
        case 300...399:
            throw RemoteSyncError.redirectBlocked(statusCode: http.statusCode)
        case 401, 403:
            throw RemoteSyncError.unauthorized(statusCode: http.statusCode, detail: Self.extractErrorDetail(from: responseData))
        default:
            throw RemoteSyncError.httpError(statusCode: http.statusCode, detail: Self.extractErrorDetail(from: responseData))
        }
    }

    func fetchCycleSummary(
        from pushEndpointURL: String,
        deviceID: String,
        token: String
    ) async throws -> RemoteCycleSummary? {
        let validPushURL: URL
        switch RemoteSyncURLValidator.validate(pushEndpointURL) {
        case .empty:
            throw RemoteSyncError.invalidEndpoint("请先填写服务器地址")
        case .invalid(let reason):
            throw RemoteSyncError.invalidEndpoint(reason)
        case .valid(let url):
            validPushURL = url
        }
        guard let summaryURL = RemoteSyncProtocol.cycleSummaryURL(from: validPushURL, deviceID: deviceID) else {
            throw RemoteSyncError.invalidEndpoint("无法解析本期汇总地址")
        }
        if let tokenError = RemoteSyncTokenValidator.validate(token) {
            throw RemoteSyncError.invalidToken(tokenError)
        }

        var request = URLRequest(url: summaryURL)
        request.httpMethod = "GET"
        request.timeoutInterval = RemoteSyncProtocol.requestTimeoutSeconds
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        request.setValue(deviceID, forHTTPHeaderField: "X-Device-Id")
        let trimmedToken = token.trimmingCharacters(in: .whitespacesAndNewlines)
        if !trimmedToken.isEmpty {
            request.setValue("Bearer \(trimmedToken)", forHTTPHeaderField: "Authorization")
        }
        let (http, responseData) = try await performLimitedRequest(
            request,
            maxBytesForStatus: Self.maxBodyBytes(forStatus:)
        )
        switch http.statusCode {
        case 200...299:
            do {
                return try JSONDecoder().decode(RemoteCycleSummary.self, from: responseData)
            } catch {
                throw RemoteSyncError.network("本期汇总响应格式无效：\(error.localizedDescription)")
            }
        case 404:
            let detail = Self.extractErrorDetail(from: responseData)?.lowercased()
            if detail == "device not found" || detail == "设备不存在" {
                throw RemoteSyncError.cycleDeviceNotFound
            }
            return nil
        case 300...399:
            throw RemoteSyncError.redirectBlocked(statusCode: http.statusCode)
        case 401, 403:
            throw RemoteSyncError.unauthorized(statusCode: http.statusCode, detail: Self.extractErrorDetail(from: responseData))
        default:
            throw RemoteSyncError.httpError(statusCode: http.statusCode, detail: Self.extractErrorDetail(from: responseData))
        }
    }

    static func parsePushResponseBody(
        _ data: Data
    ) -> (stale: Bool, policy: RemoteQuotaPolicy?, policyDecodeWarning: String?) {
        guard !data.isEmpty,
              let top = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] else {
            return (false, nil, nil)
        }
        let stale = (top["stale"] as? Bool) ?? false
        guard let rawPolicyValue = top["policy"], !(rawPolicyValue is NSNull) else {
            return (stale, nil, nil)
        }
        guard let policyDict = rawPolicyValue as? [String: Any],
              let policyData = try? JSONSerialization.data(
                withJSONObject: policyDict,
                options: [.prettyPrinted, .sortedKeys, .withoutEscapingSlashes]
              ) else {
            return (stale, nil, "服务端返回的策略格式无效，已保留本地旧策略")
        }
        do {
            var decoded = try JSONDecoder().decode(RemoteQuotaPolicy.self, from: policyData)
            decoded.rawJSONData = policyData
            return (stale, decoded, nil)
        } catch {
            return (stale, nil, "服务端策略解码失败：\(error.localizedDescription)")
        }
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
