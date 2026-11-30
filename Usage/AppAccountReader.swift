import Darwin
import Foundation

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

        self.tierID = Self.cleanString(userTier?.id) ?? topTier
        self.tierName = Self.cleanString(userTier?.name)
            ?? Self.cleanString(planStatus?.planInfo?.planName)
            ?? topTier

        let parsedBuckets = Self.parseQuotaBuckets(from: container, now: now)
        if !parsedBuckets.isEmpty {
            self.quota = AppAccountQuotaSnapshot(
                observedAt: RemoteSyncDateFormatting.iso8601Shanghai(now),
                source: "live",
                buckets: parsedBuckets
            )
        } else {
            self.quota = nil
        }
    }

    func mergedMetadata(with other: AppAccountIdentity) -> AppAccountIdentity {
        AppAccountIdentity(
            name: name,
            email: email,
            tierID: tierID ?? other.tierID,
            tierName: tierName ?? other.tierName,
            quota: quota ?? other.quota
        )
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

    private static func cleanResetTime(_ value: String?) -> (raw: String, date: Date)? {
        guard let cleaned = cleanString(value, maxLength: 64),
              let parsed = RemoteSyncDateFormatting.parseISO8601(cleaned) else {
            return nil
        }
        return (cleaned, parsed)
    }

    private static func normalizeWindow(_ raw: String?, resetDate: Date?, now: Date) -> String {
        if let cleaned = cleanString(raw, maxLength: 64)?.lowercased() {
            if cleaned.contains("24h") || cleaned.contains("24_hour") || cleaned.contains("day") || cleaned.contains("daily") {
                return "daily"
            }
            if cleaned.contains("week") || cleaned.contains("7d") {
                return "weekly"
            }
            if cleaned.contains("5h") || cleaned.contains("5_hour") || cleaned.contains("hour") {
                return "5h"
            }
            return String(cleaned.prefix(32))
        }
        if let resetDate {
            let delta = resetDate.timeIntervalSince(now)
            if delta >= -60 && delta <= 6 * 3600 {
                return "5h"
            }
            if delta > 6 * 3600 {
                return "weekly"
            }
        }
        return "model"
    }

    private static func modelQuotaGroupLabel(label: String?, modelID: String?) -> String {
        let combined = "\(label ?? "") \(modelID ?? "")".lowercased()
        if combined.contains("gemini") {
            if combined.contains("flash") { return "Gemini Flash" }
            return "Gemini Pro"
        }
        if combined.contains("claude") {
            return "Claude"
        }
        if combined.contains("gpt") || combined.contains("codex") || combined.contains("openai") {
            return "GPT"
        }
        return cleanString(label, maxLength: 128) ?? cleanString(modelID, maxLength: 128) ?? "Models"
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
    ) -> [AppAccountQuotaBucket] {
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
                    let window = normalizeWindow(bucket.window, resetDate: parsedReset?.date, now: now)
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
            return merged.map(\.bucket)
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
                let window = normalizeWindow(nil, resetDate: parsedReset?.date, now: now)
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

        return merged.map(\.bucket)
    }

    private struct RawUserTier: Decodable {
        let id: String?
        let name: String?
    }

    private struct RawPlanInfo: Decodable {
        let planName: String?
    }

    private struct RawPlanStatus: Decodable {
        let planInfo: RawPlanInfo?
    }

    private struct RawQuotaBucketItem: Decodable {
        let bucketId: String?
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
    private struct Endpoint: Decodable, Sendable {
        let pid: Int32
        let httpPort: Int
        let csrfToken: String

        var request: URLRequest? {
            guard pid > 1, kill(pid, 0) == 0, (1...65535).contains(httpPort),
                  !csrfToken.isEmpty, csrfToken.utf8.allSatisfy({ (0x20...0x7E).contains($0) }),
                  let url = URL(string: "http://127.0.0.1:\(httpPort)/exa.language_server_pb.LanguageServerService/GetUserStatus") else {
                return nil
            }
            var request = URLRequest(url: url)
            request.httpMethod = "POST"
            request.httpBody = Data("{}".utf8)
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
            configuration.timeoutIntervalForRequest = 2
            configuration.timeoutIntervalForResource = 3
            self.session = URLSession(configuration: configuration, delegate: LocalSessionDelegate(), delegateQueue: nil)
            ownsSession = true
        }
    }

    deinit {
        if ownsSession {
            session.invalidateAndCancel()
        }
    }

    func currentAccounts() async -> [AppAccountIdentity] {
        guard FileSystemProbe.isDirectory(directory.deletingLastPathComponent()),
              FileSystemProbe.isDirectory(directory) else {
            return []
        }
        let paths = (try? FileManager.default.contentsOfDirectory(at: directory, includingPropertiesForKeys: nil)) ?? []
        let requests = paths.filter {
            $0.lastPathComponent.wholeMatch(of: /(?:hub|ls)_[a-f0-9-]+\.json/) != nil
        }.compactMap { readEndpoint(at: $0)?.request }

        return await withTaskGroup(of: AppAccountIdentity?.self) { group in
            for request in requests {
                group.addTask { [session] in await Self.readAccount(request, session: session) }
            }
            var accounts: [AppAccountIdentity] = []
            for await account in group {
                if let account { accounts.append(account) }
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

    private static func readAccount(_ request: URLRequest, session: URLSession) async -> AppAccountIdentity? {
        do {
            let (bytes, response) = try await session.bytes(for: request)
            let limit = 1_048_576
            guard (response as? HTTPURLResponse)?.statusCode == 200, response.expectedContentLength <= limit else {
                return nil
            }
            var data = Data()
            if response.expectedContentLength > 0 {
                data.reserveCapacity(Int(response.expectedContentLength))
            }
            for try await byte in bytes {
                guard data.count < limit else { return nil }
                data.append(byte)
            }
            return try JSONDecoder().decode(StatusResponse.self, from: data).userStatus
        } catch {
            return nil
        }
    }
}
