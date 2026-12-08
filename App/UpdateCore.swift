import CryptoKit
import Darwin
import Foundation
import os

// MARK: - Defaults Keys

enum UpdateDefaults {
    static let autoCheck = "autoCheckUpdates"
    static let lastCheck = "lastUpdateCheck"
    static let dismissedVersion = "dismissedUpdateVersion"
    static let cachedReleasePayload = "cachedUpdateReleasePayload"
    static let cachedReleaseETag = "cachedUpdateReleaseETag"
}

// MARK: - Semantic Version

struct AppVersion: Comparable, Hashable, Sendable, CustomStringConvertible {
    enum PrereleaseIdentifier: Comparable, Hashable, Sendable {
        case numeric(Int)
        case alphanumeric(String)

        static func < (lhs: Self, rhs: Self) -> Bool {
            switch (lhs, rhs) {
            case let (.numeric(a), .numeric(b)):
                return a < b
            case (.numeric, .alphanumeric):
                // SemVer 2.0.0 §11.4.3: numeric identifiers always have lower precedence than non-numeric.
                return true
            case (.alphanumeric, .numeric):
                return false
            case let (.alphanumeric(a), .alphanumeric(b)):
                return a < b
            }
        }
    }

    let core: [Int]
    let prerelease: [PrereleaseIdentifier]
    let raw: String

    var displayString: String { "v\(raw)" }
    var description: String { raw }

    init?(_ string: String) {
        let trimmed = string.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return nil }

        var body = trimmed
        if body.hasPrefix("v") || body.hasPrefix("V") {
            body.removeFirst()
        }
        guard !body.isEmpty else { return nil }

        // Strip optional SemVer build metadata (+...) after validating it is non-empty.
        let withoutBuild: String
        if let plusIndex = body.firstIndex(of: "+") {
            let buildMeta = body[body.index(after: plusIndex)...]
            guard !buildMeta.isEmpty else { return nil }
            withoutBuild = String(body[..<plusIndex])
        } else {
            withoutBuild = body
        }

        let coreString: String
        let prereleaseString: String?
        if let dashIndex = withoutBuild.firstIndex(of: "-") {
            coreString = String(withoutBuild[..<dashIndex])
            prereleaseString = String(withoutBuild[withoutBuild.index(after: dashIndex)...])
        } else {
            coreString = withoutBuild
            prereleaseString = nil
        }

        let coreParts = coreString.split(separator: ".", omittingEmptySubsequences: false)
        guard !coreParts.isEmpty else { return nil }
        var parsedCore: [Int] = []
        parsedCore.reserveCapacity(coreParts.count)
        for part in coreParts {
            guard !part.isEmpty, part.utf8.allSatisfy({ (0x30...0x39).contains($0) }),
                  let number = Int(part) else {
                return nil
            }
            parsedCore.append(number)
        }

        var parsedPrerelease: [PrereleaseIdentifier] = []
        if let prereleaseString {
            let parts = prereleaseString.split(separator: ".", omittingEmptySubsequences: false)
            guard !parts.isEmpty else { return nil }
            for part in parts {
                guard !part.isEmpty,
                      part.utf8.allSatisfy({
                          (0x30...0x39).contains($0)
                              || (0x41...0x5A).contains($0)
                              || (0x61...0x7A).contains($0)
                              || $0 == 0x2D
                      }) else {
                    return nil
                }
                if part.utf8.allSatisfy({ (0x30...0x39).contains($0) }), let number = Int(part) {
                    parsedPrerelease.append(.numeric(number))
                } else {
                    parsedPrerelease.append(.alphanumeric(String(part)))
                }
            }
        }

        self.core = parsedCore
        self.prerelease = parsedPrerelease
        self.raw = withoutBuild
    }

    private var normalizedCore: [Int] {
        var result = core
        while result.count > 1, result.last == 0 {
            result.removeLast()
        }
        return result
    }

    static func == (lhs: Self, rhs: Self) -> Bool {
        lhs.normalizedCore == rhs.normalizedCore && lhs.prerelease == rhs.prerelease
    }

    func hash(into hasher: inout Hasher) {
        hasher.combine(normalizedCore)
        hasher.combine(prerelease)
    }

    static func < (lhs: Self, rhs: Self) -> Bool {
        let count = max(lhs.core.count, rhs.core.count)
        for idx in 0..<count {
            let left = idx < lhs.core.count ? lhs.core[idx] : 0
            let right = idx < rhs.core.count ? rhs.core[idx] : 0
            if left != right {
                return left < right
            }
        }

        switch (lhs.prerelease.isEmpty, rhs.prerelease.isEmpty) {
        case (true, true):
            return false
        case (true, false):
            // Stable release has higher precedence than a prerelease of the same core version.
            return false
        case (false, true):
            return true
        case (false, false):
            let minCount = min(lhs.prerelease.count, rhs.prerelease.count)
            for idx in 0..<minCount {
                if lhs.prerelease[idx] != rhs.prerelease[idx] {
                    return lhs.prerelease[idx] < rhs.prerelease[idx]
                }
            }
            return lhs.prerelease.count < rhs.prerelease.count
        }
    }
}

// MARK: - Models & Errors

enum UpdatePackageFormat: String, Equatable, Sendable {
    case zip
    case dmg
}

struct UpdateAsset: Equatable, Sendable {
    let name: String
    let downloadURL: URL
    let size: Int64
    let format: UpdatePackageFormat
}

enum UpdateChecksumSource: Equatable, Sendable {
    case assetURL(URL, expectedFilename: String)
    case inlineSHA256(String)
}

struct ReleaseInfo: Equatable, Sendable {
    let version: AppVersion
    let tagName: String
    let title: String
    let notes: String
    let htmlURL: URL
    let publishedAt: Date?
    let asset: UpdateAsset
    let checksum: UpdateChecksumSource
}

enum UpdateError: LocalizedError, Equatable, Sendable {
    case invalidConfiguration(String)
    case network(String)
    case rateLimited
    case httpStatus(Int)
    case invalidReleasePayload
    case noCompatibleAsset
    case missingChecksum
    case untrustedURL(String)
    case fileTooLarge
    case checksumMismatch
    case extractionFailed(String)
    case bundleValidationFailed(String)
    case notEligible(String)
    case authorizationCanceled
    case installFailed(String)
    case cancelled

    var errorDescription: String? {
        switch self {
        case .invalidConfiguration(let detail):
            return "更新配置无效：\(detail)"
        case .network(let detail):
            return "网络请求失败：\(detail)"
        case .rateLimited:
            return "GitHub 接口请求受限，请稍后再试或前往下载页。"
        case .httpStatus(let code):
            return "更新服务器返回异常状态（HTTP \(code)）。"
        case .invalidReleasePayload:
            return "无法解析最新版本的发布信息。"
        case .noCompatibleAsset:
            return "最新版本暂未提供适用于当前 Mac 的安装包。"
        case .missingChecksum:
            return "该版本缺少 SHA-256 校验信息，已取消自动更新。"
        case .untrustedURL(let host):
            return "更新下载地址不受信任（\(host)），已中止更新。"
        case .fileTooLarge:
            return "安装包体积超出安全限制，已中止下载。"
        case .checksumMismatch:
            return "安装包 SHA-256 校验未通过，请重试。"
        case .extractionFailed(let detail):
            return "解压安装包失败：\(detail)"
        case .bundleValidationFailed(let detail):
            return "新版本应用校验失败：\(detail)"
        case .notEligible(let detail):
            return detail
        case .authorizationCanceled:
            return "已取消管理员授权，未修改当前应用。"
        case .installFailed(let detail):
            return "启动更新安装失败：\(detail)"
        case .cancelled:
            return "已取消更新。"
        }
    }
}

// MARK: - Trust Policy

enum UpdateTrust {
    private static let allowedHosts: Set<String> = [
        "api.github.com",
        "github.com",
        "codeload.github.com",
        "objects.githubusercontent.com",
        "release-assets.githubusercontent.com",
        "github-releases.githubusercontent.com",
    ]

    static func isTrustedGitHubURL(_ url: URL) -> Bool {
        guard url.scheme?.lowercased() == "https",
              let host = url.host?.lowercased(),
              !host.isEmpty else {
            return false
        }
        if allowedHosts.contains(host) {
            return true
        }
        // GitHub release downloads redirect to subdomains under githubusercontent.com.
        if host.hasSuffix(".githubusercontent.com"), host.count > ".githubusercontent.com".count, !host.hasPrefix(".") {
            return true
        }
        return false
    }
}

// MARK: - GitHub Releases Parsing

enum GitHubReleaseParser {
    struct Payload: Decodable, Sendable {
        struct Asset: Decodable, Sendable {
            let name: String
            let browserDownloadURL: String
            let size: Int64
            let digest: String?

            private enum CodingKeys: String, CodingKey {
                case name
                case browserDownloadURL = "browser_download_url"
                case size
                case digest
            }
        }

        let tagName: String
        let name: String?
        let htmlURL: String
        let body: String?
        let draft: Bool?
        let prerelease: Bool?
        let publishedAt: String?
        let assets: [Asset]

        private enum CodingKeys: String, CodingKey {
            case tagName = "tag_name"
            case name
            case htmlURL = "html_url"
            case body
            case draft
            case prerelease
            case publishedAt = "published_at"
            case assets
        }
    }

    static var currentArchitecture: String {
        #if arch(arm64)
        return "arm64"
        #elseif arch(x86_64)
        return "x86_64"
        #else
        return "unknown"
        #endif
    }

    static func parse(
        data: Data,
        architecture: String = currentArchitecture,
        isTrustedURL: @Sendable (URL) -> Bool = UpdateTrust.isTrustedGitHubURL
    ) throws -> ReleaseInfo? {
        let payload: Payload
        do {
            payload = try JSONDecoder().decode(Payload.self, from: data)
        } catch {
            throw UpdateError.invalidReleasePayload
        }

        if payload.draft == true || payload.prerelease == true {
            return nil
        }

        guard let version = AppVersion(payload.tagName),
              let htmlURL = URL(string: payload.htmlURL),
              isTrustedURL(htmlURL) else {
            throw UpdateError.invalidReleasePayload
        }

        guard let selected = selectAsset(from: payload.assets, architecture: architecture) else {
            throw UpdateError.noCompatibleAsset
        }

        guard let downloadURL = URL(string: selected.raw.browserDownloadURL) else {
            throw UpdateError.invalidReleasePayload
        }
        guard isTrustedURL(downloadURL) else {
            throw UpdateError.untrustedURL(downloadURL.host ?? "unknown")
        }

        let checksum = try resolveChecksum(for: selected.raw, in: payload.assets, isTrustedURL: isTrustedURL)

        let publishedAt: Date? = payload.publishedAt.flatMap {
            try? Date.ISO8601FormatStyle().parse($0)
        }

        let title = payload.name?.trimmingCharacters(in: .whitespacesAndNewlines)
        let notes = payload.body?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        let asset = UpdateAsset(
            name: selected.raw.name,
            downloadURL: downloadURL,
            size: max(0, selected.raw.size),
            format: selected.format
        )

        return ReleaseInfo(
            version: version,
            tagName: payload.tagName,
            title: (title?.isEmpty == false ? title! : "Antigravity Usage Bar \(version.displayString)"),
            notes: notes,
            htmlURL: htmlURL,
            publishedAt: publishedAt,
            asset: asset,
            checksum: checksum
        )
    }

    /// Parses standard `shasum -a 256` output (`<64-hex>  <filename>`) or a bare 64-hex digest.
    static func parseSHA256Text(_ text: String, expectedFilename: String) throws -> String {
        let lines = text
            .split(whereSeparator: \.isNewline)
            .map { $0.trimmingCharacters(in: .whitespaces) }
            .filter { !$0.isEmpty }
        guard !lines.isEmpty else {
            throw UpdateError.checksumMismatch
        }

        for line in lines {
            let parts = line.split(maxSplits: 1, whereSeparator: \.isWhitespace)
            guard let hashPart = parts.first else { continue }
            let hash = String(hashPart).lowercased()
            guard isValidSHA256Hex(hash) else { continue }

            if parts.count == 2 {
                var filePart = String(parts[1]).trimmingCharacters(in: .whitespaces)
                if filePart.hasPrefix("*") {
                    filePart.removeFirst()
                }
                let basename = URL(fileURLWithPath: filePart).lastPathComponent
                if basename == expectedFilename {
                    return hash
                }
            } else if lines.count == 1 {
                return hash
            }
        }

        throw UpdateError.checksumMismatch
    }

    static func isValidSHA256Hex(_ value: String) -> Bool {
        value.count == 64 && value.utf8.allSatisfy {
            (0x30...0x39).contains($0) || (0x61...0x66).contains($0) || (0x41...0x46).contains($0)
        }
    }

    private static func selectAsset(
        from assets: [Payload.Asset],
        architecture: String
    ) -> (raw: Payload.Asset, format: UpdatePackageFormat)? {
        let arch = architecture.lowercased()
        let candidates: [(priority: Int, asset: Payload.Asset, format: UpdatePackageFormat)] = assets.compactMap { asset in
            let lower = asset.name.lowercased()
            if lower.hasSuffix("-macos.zip") || lower.hasSuffix("-macos-universal.zip") {
                return (0, asset, .zip)
            }
            if lower.hasSuffix("-macos-\(arch).zip") {
                return (1, asset, .zip)
            }
            if lower.hasSuffix("-macos.dmg") || lower.hasSuffix("-macos-universal.dmg") {
                return (2, asset, .dmg)
            }
            if lower.hasSuffix("-macos-\(arch).dmg") {
                return (3, asset, .dmg)
            }
            return nil
        }

        guard let best = candidates.min(by: { lhs, rhs in
            if lhs.priority != rhs.priority {
                return lhs.priority < rhs.priority
            }
            return lhs.asset.name < rhs.asset.name
        }) else {
            return nil
        }
        return (best.asset, best.format)
    }

    private static func resolveChecksum(
        for asset: Payload.Asset,
        in assets: [Payload.Asset],
        isTrustedURL: @Sendable (URL) -> Bool
    ) throws -> UpdateChecksumSource {
        let sidecarName = "\(asset.name).sha256"
        if let sidecar = assets.first(where: { $0.name == sidecarName }),
           let url = URL(string: sidecar.browserDownloadURL) {
            guard isTrustedURL(url) else {
                throw UpdateError.untrustedURL(url.host ?? "unknown")
            }
            return .assetURL(url, expectedFilename: asset.name)
        }

        if let digest = asset.digest?.trimmingCharacters(in: .whitespacesAndNewlines),
           digest.lowercased().hasPrefix("sha256:") {
            let hex = String(digest.dropFirst("sha256:".count)).lowercased()
            if isValidSHA256Hex(hex) {
                return .inlineSHA256(hex)
            }
        }

        throw UpdateError.missingChecksum
    }
}

// MARK: - Install Eligibility

enum UpdateInstallEligibility: Equatable, Sendable {
    case writableDirect(targetApp: URL)
    case requiresAdminAuthorization(targetApp: URL)
    case ineligible(reason: String)

    static func evaluate(bundleURL: URL) -> Self {
        let standardized = bundleURL.standardizedFileURL
        let path = standardized.path(percentEncoded: false)

        guard standardized.pathExtension.lowercased() == "app" else {
            return .ineligible(reason: "当前运行路径不是标准的 .app 应用包，无法执行应用内更新。")
        }

        var isDir: ObjCBool = false
        guard FileManager.default.fileExists(atPath: path, isDirectory: &isDir), isDir.boolValue else {
            return .ineligible(reason: "未找到当前运行的应用包，无法执行应用内更新。")
        }

        if path.contains("/AppTranslocation/") {
            return .ineligible(reason: "当前应用正运行在系统临时隔离目录中，请先将其移入「应用程序」文件夹后再更新。")
        }

        if let values = try? standardized.resourceValues(forKeys: [.volumeIsReadOnlyKey]),
           values.volumeIsReadOnly == true {
            return .ineligible(reason: "当前应用正从只读磁盘映像运行，请先将其拖入「应用程序」文件夹后再更新。")
        }

        let parentPath = standardized.deletingLastPathComponent().path(percentEncoded: false)
        let targetWritable = access(path, W_OK) == 0
        let parentWritable = access(parentPath, W_OK) == 0
        if targetWritable && parentWritable {
            return .writableDirect(targetApp: standardized)
        }
        return .requiresAdminAuthorization(targetApp: standardized)
    }
}

// MARK: - Network Client & Downloader

struct UpdateCheckResult: Equatable, Sendable {
    let release: ReleaseInfo?
    let etag: String?
    let cachedPayload: Data?
}

final class UpdateNetworkClient: Sendable {
    static let defaultRepository = "JidaDiao/antigravity-usage-bar"
    static let maxReleasePayloadBytes = 2 * 1024 * 1024
    static let maxChecksumBytes = 8 * 1024
    static let maxArchiveBytes: Int64 = 150 * 1024 * 1024

    private let repository: String
    private let currentVersionString: String
    private let sessionConfiguration: URLSessionConfiguration
    private let isTrustedURL: @Sendable (URL) -> Bool
    private let architecture: String

    init(
        repository: String = defaultRepository,
        currentVersionString: String = "0.0.0",
        sessionConfiguration: URLSessionConfiguration? = nil,
        architecture: String = GitHubReleaseParser.currentArchitecture,
        isTrustedURL: @Sendable @escaping (URL) -> Bool = UpdateTrust.isTrustedGitHubURL
    ) {
        self.repository = repository
        self.currentVersionString = currentVersionString
        self.architecture = architecture
        self.isTrustedURL = isTrustedURL

        if let sessionConfiguration {
            self.sessionConfiguration = sessionConfiguration
        } else {
            let config = URLSessionConfiguration.ephemeral
            config.httpShouldSetCookies = false
            config.timeoutIntervalForRequest = 20
            config.timeoutIntervalForResource = 300
            config.tlsMinimumSupportedProtocolVersion = .TLSv12
            self.sessionConfiguration = config
        }
    }

    var releasesPageURL: URL {
        URL(string: "https://github.com/\(repository)/releases/latest")
            ?? URL(string: "https://github.com")!
    }

    func parseCachedRelease(data: Data) throws -> ReleaseInfo? {
        try GitHubReleaseParser.parse(
            data: data,
            architecture: architecture,
            isTrustedURL: isTrustedURL
        )
    }

    func fetchLatestRelease(
        previousETag: String? = nil,
        cachedPayload: Data? = nil
    ) async throws -> UpdateCheckResult {
        guard Self.isValidRepositorySlug(repository),
              let url = URL(string: "https://api.github.com/repos/\(repository)/releases/latest") else {
            throw UpdateError.invalidConfiguration("无效的仓库标识 \(repository)")
        }

        var request = URLRequest(url: url)
        request.httpMethod = "GET"
        request.setValue("application/vnd.github+json", forHTTPHeaderField: "Accept")
        request.setValue("2022-11-28", forHTTPHeaderField: "X-GitHub-Api-Version")
        request.setValue("AntigravityUsageBar/\(currentVersionString)", forHTTPHeaderField: "User-Agent")
        if let previousETag, !previousETag.isEmpty, cachedPayload != nil {
            request.setValue(previousETag, forHTTPHeaderField: "If-None-Match")
        }

        let (data, response) = try await performDataRequest(request, maxBytes: Self.maxReleasePayloadBytes)

        switch response.statusCode {
        case 200:
            let release = try GitHubReleaseParser.parse(
                data: data,
                architecture: architecture,
                isTrustedURL: isTrustedURL
            )
            let etag = response.value(forHTTPHeaderField: "ETag")
            return UpdateCheckResult(release: release, etag: etag, cachedPayload: data)
        case 304:
            if let cachedPayload {
                let release = try GitHubReleaseParser.parse(
                    data: cachedPayload,
                    architecture: architecture,
                    isTrustedURL: isTrustedURL
                )
                return UpdateCheckResult(release: release, etag: previousETag, cachedPayload: cachedPayload)
            }
            return UpdateCheckResult(release: nil, etag: previousETag, cachedPayload: nil)
        case 404:
            // Repository has no published stable releases yet.
            return UpdateCheckResult(release: nil, etag: nil, cachedPayload: nil)
        case 403, 429:
            let remaining = response.value(forHTTPHeaderField: "X-RateLimit-Remaining")
            if response.statusCode == 429 || remaining == "0" {
                throw UpdateError.rateLimited
            }
            throw UpdateError.httpStatus(response.statusCode)
        default:
            throw UpdateError.httpStatus(response.statusCode)
        }
    }

    func resolveExpectedSHA256(for checksum: UpdateChecksumSource) async throws -> String {
        switch checksum {
        case .inlineSHA256(let hex):
            let normalized = hex.lowercased()
            guard GitHubReleaseParser.isValidSHA256Hex(normalized) else {
                throw UpdateError.checksumMismatch
            }
            return normalized
        case .assetURL(let url, let expectedFilename):
            guard isTrustedURL(url) else {
                throw UpdateError.untrustedURL(url.host ?? "unknown")
            }
            var request = URLRequest(url: url)
            request.httpMethod = "GET"
            request.setValue("AntigravityUsageBar/\(currentVersionString)", forHTTPHeaderField: "User-Agent")
            let (data, response) = try await performDataRequest(request, maxBytes: Self.maxChecksumBytes)
            guard response.statusCode == 200 else {
                throw UpdateError.httpStatus(response.statusCode)
            }
            guard let text = String(data: data, encoding: .utf8) else {
                throw UpdateError.checksumMismatch
            }
            return try GitHubReleaseParser.parseSHA256Text(text, expectedFilename: expectedFilename)
        }
    }

    func downloadFile(
        from url: URL,
        to destination: URL,
        maxBytes: Int64 = maxArchiveBytes,
        onProgress: @escaping @Sendable (Int64, Int64) -> Void
    ) async throws {
        guard isTrustedURL(url) else {
            throw UpdateError.untrustedURL(url.host ?? "unknown")
        }

        var request = URLRequest(url: url)
        request.httpMethod = "GET"
        request.setValue("AntigravityUsageBar/\(currentVersionString)", forHTTPHeaderField: "User-Agent")

        let delegate = DownloadTaskDelegate(
            destination: destination,
            maxBytes: maxBytes,
            isTrustedURL: isTrustedURL,
            onProgress: onProgress
        )
        let session = URLSession(configuration: sessionConfiguration, delegate: delegate, delegateQueue: nil)
        defer { session.finishTasksAndInvalidate() }

        let task = session.downloadTask(with: request)
        try await withTaskCancellationHandler {
            try await withCheckedThrowingContinuation { (continuation: CheckedContinuation<Void, Error>) in
                delegate.attach(continuation: continuation, task: task)
                task.resume()
            }
        } onCancel: {
            task.cancel()
        }
    }

    static func sha256Hex(of fileURL: URL) throws -> String {
        let handle = try FileHandle(forReadingFrom: fileURL)
        defer { try? handle.close() }
        var hasher = SHA256()
        while true {
            let chunk = try handle.read(upToCount: 64 * 1024) ?? Data()
            if chunk.isEmpty { break }
            hasher.update(data: chunk)
        }
        return hasher.finalize().map { String(format: "%02x", $0) }.joined()
    }

    static func isValidRepositorySlug(_ slug: String) -> Bool {
        let parts = slug.split(separator: "/", omittingEmptySubsequences: false)
        guard parts.count == 2 else { return false }
        return parts.allSatisfy { segment in
            !segment.isEmpty && segment.utf8.allSatisfy {
                (0x30...0x39).contains($0)
                    || (0x41...0x5A).contains($0)
                    || (0x61...0x7A).contains($0)
                    || $0 == 0x2D || $0 == 0x5F || $0 == 0x2E
            }
        }
    }

    private func performDataRequest(_ request: URLRequest, maxBytes: Int) async throws -> (Data, HTTPURLResponse) {
        let delegate = RedirectGuardDelegate(isTrustedURL: isTrustedURL)
        let session = URLSession(configuration: sessionConfiguration, delegate: delegate, delegateQueue: nil)
        defer { session.finishTasksAndInvalidate() }

        do {
            let (data, response) = try await session.data(for: request)
            if let blockedHost = delegate.takeBlockedHost() {
                throw UpdateError.untrustedURL(blockedHost)
            }
            guard let http = response as? HTTPURLResponse else {
                throw UpdateError.invalidReleasePayload
            }
            if data.count > maxBytes {
                throw UpdateError.fileTooLarge
            }
            return (data, http)
        } catch let error as UpdateError {
            throw error
        } catch let error as URLError where error.code == .cancelled {
            if let blockedHost = delegate.takeBlockedHost() {
                throw UpdateError.untrustedURL(blockedHost)
            }
            throw UpdateError.cancelled
        } catch is CancellationError {
            throw UpdateError.cancelled
        } catch {
            if let blockedHost = delegate.takeBlockedHost() {
                throw UpdateError.untrustedURL(blockedHost)
            }
            throw UpdateError.network(error.localizedDescription)
        }
    }
}

private final class RedirectGuardDelegate: NSObject, URLSessionTaskDelegate, Sendable {
    private let isTrustedURL: @Sendable (URL) -> Bool
    private let blockedHost = OSAllocatedUnfairLock<String?>(initialState: nil)

    init(isTrustedURL: @escaping @Sendable (URL) -> Bool) {
        self.isTrustedURL = isTrustedURL
    }

    func takeBlockedHost() -> String? {
        blockedHost.withLock { $0 }
    }

    func urlSession(
        _ session: URLSession,
        task: URLSessionTask,
        willPerformHTTPRedirection response: HTTPURLResponse,
        newRequest request: URLRequest,
        completionHandler: @escaping @Sendable (URLRequest?) -> Void
    ) {
        guard let url = request.url, isTrustedURL(url) else {
            let host = request.url?.host ?? "unknown"
            blockedHost.withLock { $0 = host }
            task.cancel()
            completionHandler(nil)
            return
        }
        completionHandler(request)
    }
}

private final class DownloadTaskDelegate: NSObject, URLSessionDownloadDelegate, Sendable {
    private struct State {
        var continuation: CheckedContinuation<Void, Error>?
        var task: URLSessionDownloadTask?
        var terminalError: UpdateError?
        var completed = false
    }

    private let destination: URL
    private let maxBytes: Int64
    private let isTrustedURL: @Sendable (URL) -> Bool
    private let onProgress: @Sendable (Int64, Int64) -> Void
    private let state = OSAllocatedUnfairLock(initialState: State())

    init(
        destination: URL,
        maxBytes: Int64,
        isTrustedURL: @escaping @Sendable (URL) -> Bool,
        onProgress: @escaping @Sendable (Int64, Int64) -> Void
    ) {
        self.destination = destination
        self.maxBytes = maxBytes
        self.isTrustedURL = isTrustedURL
        self.onProgress = onProgress
    }

    func attach(continuation: CheckedContinuation<Void, Error>, task: URLSessionDownloadTask) {
        state.withLock {
            $0.continuation = continuation
            $0.task = task
        }
    }

    private func finish(with result: Result<Void, Error>) {
        let continuation: CheckedContinuation<Void, Error>? = state.withLock {
            guard !$0.completed else { return nil }
            $0.completed = true
            let cont = $0.continuation
            $0.continuation = nil
            $0.task = nil
            return cont
        }
        continuation?.resume(with: result)
    }

    private func failAndCancel(_ error: UpdateError, task: URLSessionTask) {
        state.withLock {
            if $0.terminalError == nil {
                $0.terminalError = error
            }
        }
        task.cancel()
    }

    func urlSession(
        _ session: URLSession,
        task: URLSessionTask,
        willPerformHTTPRedirection response: HTTPURLResponse,
        newRequest request: URLRequest,
        completionHandler: @escaping @Sendable (URLRequest?) -> Void
    ) {
        guard let url = request.url, isTrustedURL(url) else {
            failAndCancel(.untrustedURL(request.url?.host ?? "unknown"), task: task)
            completionHandler(nil)
            return
        }
        completionHandler(request)
    }

    func urlSession(
        _ session: URLSession,
        downloadTask: URLSessionDownloadTask,
        didWriteData bytesWritten: Int64,
        totalBytesWritten: Int64,
        totalBytesExpectedToWrite: Int64
    ) {
        if totalBytesWritten > maxBytes || (totalBytesExpectedToWrite > 0 && totalBytesExpectedToWrite > maxBytes) {
            failAndCancel(.fileTooLarge, task: downloadTask)
            return
        }
        onProgress(totalBytesWritten, totalBytesExpectedToWrite)
    }

    func urlSession(
        _ session: URLSession,
        downloadTask: URLSessionDownloadTask,
        didFinishDownloadingTo location: URL
    ) {
        guard let http = downloadTask.response as? HTTPURLResponse else {
            finish(with: .failure(UpdateError.invalidReleasePayload))
            return
        }
        guard http.statusCode == 200 else {
            finish(with: .failure(UpdateError.httpStatus(http.statusCode)))
            return
        }

        do {
            let attrs = try FileManager.default.attributesOfItem(atPath: location.path(percentEncoded: false))
            if let fileSize = (attrs[.size] as? NSNumber)?.int64Value, fileSize > maxBytes {
                finish(with: .failure(UpdateError.fileTooLarge))
                return
            }

            let fm = FileManager.default
            if fm.fileExists(atPath: destination.path(percentEncoded: false)) {
                try fm.removeItem(at: destination)
            }
            try fm.moveItem(at: location, to: destination)
            finish(with: .success(()))
        } catch {
            finish(with: .failure(UpdateError.network(error.localizedDescription)))
        }
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
        guard let error else {
            finish(with: .success(()))
            return
        }
        let recorded = state.withLock { $0.terminalError }
        if let recorded {
            finish(with: .failure(recorded))
            return
        }
        if let urlError = error as? URLError, urlError.code == .cancelled {
            finish(with: .failure(UpdateError.cancelled))
            return
        }
        finish(with: .failure(UpdateError.network(error.localizedDescription)))
    }
}

// MARK: - Subprocess Execution

struct SubprocessResult: Sendable {
    let status: Int32
    let stdout: Data
    let stderr: Data

    var stderrString: String {
        String(data: stderr, encoding: .utf8)?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
    }

    var stdoutString: String {
        String(data: stdout, encoding: .utf8)?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
    }
}

enum SubprocessRunner {
    static func run(executable: String, arguments: [String]) async throws -> SubprocessResult {
        try await withCheckedThrowingContinuation { continuation in
            // Execute blocking subprocess I/O on a GCD queue so the Swift cooperative pool is never blocked.
            DispatchQueue.global(qos: .userInitiated).async {
                do {
                    continuation.resume(returning: try runSync(executable: executable, arguments: arguments))
                } catch {
                    continuation.resume(throwing: error)
                }
            }
        }
    }

    private static func runSync(executable: String, arguments: [String]) throws -> SubprocessResult {
        let process = Process()
        process.executableURL = URL(fileURLWithPath: executable)
        process.arguments = arguments

        let stdoutPipe = Pipe()
        let stderrPipe = Pipe()
        process.standardOutput = stdoutPipe
        process.standardError = stderrPipe
        process.standardInput = FileHandle.nullDevice

        try process.run()

        // Drain stdout and stderr concurrently to avoid pipe deadlocks on large outputs.
        let group = DispatchGroup()
        let outputBox = OSAllocatedUnfairLock<(Data, Data)>(initialState: (Data(), Data()))

        group.enter()
        DispatchQueue.global(qos: .userInitiated).async {
            let data = stdoutPipe.fileHandleForReading.readDataToEndOfFile()
            outputBox.withLock { $0.0 = data }
            group.leave()
        }

        group.enter()
        DispatchQueue.global(qos: .userInitiated).async {
            let data = stderrPipe.fileHandleForReading.readDataToEndOfFile()
            outputBox.withLock { $0.1 = data }
            group.leave()
        }

        process.waitUntilExit()
        group.wait()

        let (stdout, stderr) = outputBox.withLock { $0 }
        return SubprocessResult(status: process.terminationStatus, stdout: stdout, stderr: stderr)
    }
}

// MARK: - Archive Extraction & Bundle Validation

enum UpdateArchiveExtractor {
    static func extractCleanApp(
        from archiveURL: URL,
        format: UpdatePackageFormat,
        workDir: URL
    ) async throws -> URL {
        let fm = FileManager.default
        let stagedRoot = workDir.appending(path: "staged", directoryHint: .isDirectory)
        try fm.createDirectory(at: stagedRoot, withIntermediateDirectories: true)

        switch format {
        case .zip:
            let extractDir = workDir.appending(path: "extracted", directoryHint: .isDirectory)
            try fm.createDirectory(at: extractDir, withIntermediateDirectories: true)

            let unzip = try await SubprocessRunner.run(
                executable: "/usr/bin/ditto",
                arguments: ["-xk", archiveURL.path(percentEncoded: false), extractDir.path(percentEncoded: false)]
            )
            guard unzip.status == 0 else {
                throw UpdateError.extractionFailed(unzip.stderrString.isEmpty ? "ditto 解压失败" : unzip.stderrString)
            }
            let foundApp = try locateAppBundle(in: extractDir, maxDepth: 2)
            return try await copyCleanApp(from: foundApp, into: stagedRoot)

        case .dmg:
            let mountDir = workDir.appending(path: "mount", directoryHint: .isDirectory)
            try fm.createDirectory(at: mountDir, withIntermediateDirectories: true)

            let mountPath = mountDir.path(percentEncoded: false)
            let attach = try await SubprocessRunner.run(
                executable: "/usr/bin/hdiutil",
                arguments: [
                    "attach",
                    "-nobrowse",
                    "-readonly",
                    "-noautoopen",
                    "-mountpoint", mountPath,
                    "-plist",
                    archiveURL.path(percentEncoded: false),
                ]
            )
            guard attach.status == 0 else {
                throw UpdateError.extractionFailed(attach.stderrString.isEmpty ? "无法挂载 DMG 镜像" : attach.stderrString)
            }

            // Guarantee detach even when copying or lookup fails.
            var detachNeeded = true
            do {
                let foundApp = try locateAppBundle(in: mountDir, maxDepth: 1)
                let stagedApp = try await copyCleanApp(from: foundApp, into: stagedRoot)
                await detachVolume(at: mountPath)
                detachNeeded = false
                return stagedApp
            } catch {
                if detachNeeded {
                    await detachVolume(at: mountPath)
                }
                throw error
            }
        }
    }

    private static func detachVolume(at mountPath: String) async {
        let normal = try? await SubprocessRunner.run(
            executable: "/usr/bin/hdiutil",
            arguments: ["detach", "-quiet", mountPath]
        )
        if normal?.status != 0 {
            _ = try? await SubprocessRunner.run(
                executable: "/usr/bin/hdiutil",
                arguments: ["detach", "-force", "-quiet", mountPath]
            )
        }
    }

    private static func copyCleanApp(from sourceApp: URL, into stagedRoot: URL) async throws -> URL {
        let stagedApp = stagedRoot.appending(path: sourceApp.lastPathComponent, directoryHint: .isDirectory)
        let copy = try await SubprocessRunner.run(
            executable: "/usr/bin/ditto",
            arguments: [
                "--noextattr",
                "--norsrc",
                sourceApp.path(percentEncoded: false),
                stagedApp.path(percentEncoded: false),
            ]
        )
        guard copy.status == 0 else {
            throw UpdateError.extractionFailed(copy.stderrString.isEmpty ? "复制应用包失败" : copy.stderrString)
        }
        return stagedApp
    }

    private static func locateAppBundle(in directory: URL, maxDepth: Int) throws -> URL {
        guard maxDepth >= 1 else {
            throw UpdateError.extractionFailed("安装包内未找到 .app 应用包")
        }
        let entries = try FileManager.default.contentsOfDirectory(
            at: directory,
            includingPropertiesForKeys: [.isDirectoryKey, .isSymbolicLinkKey],
            options: [.skipsHiddenFiles]
        )

        var subdirs: [URL] = []
        for entry in entries.sorted(by: { $0.lastPathComponent < $1.lastPathComponent }) {
            let values = try entry.resourceValues(forKeys: [.isDirectoryKey, .isSymbolicLinkKey])
            guard values.isSymbolicLink != true, values.isDirectory == true else { continue }
            if entry.pathExtension.lowercased() == "app" {
                return entry
            }
            if entry.lastPathComponent != "__MACOSX" {
                subdirs.append(entry)
            }
        }

        if maxDepth > 1 {
            for subdir in subdirs {
                if let nested = try? locateAppBundle(in: subdir, maxDepth: maxDepth - 1) {
                    return nested
                }
            }
        }

        throw UpdateError.extractionFailed("安装包内未找到 .app 应用包")
    }
}

enum UpdateBundleValidator {
    static func validate(
        stagedApp: URL,
        expectedBundleID: String,
        expectedVersion: AppVersion,
        currentAppURL: URL? = nil
    ) async throws {
        let values = try? stagedApp.resourceValues(forKeys: [.isDirectoryKey, .isSymbolicLinkKey])
        guard values?.isSymbolicLink != true, values?.isDirectory == true else {
            throw UpdateError.bundleValidationFailed("更新包不是有效的应用目录")
        }

        let plistURL = stagedApp.appending(path: "Contents/Info.plist")
        guard let plistData = try? Data(contentsOf: plistURL),
              let plist = try? PropertyListSerialization.propertyList(from: plistData, format: nil) as? [String: Any] else {
            throw UpdateError.bundleValidationFailed("缺少或无法读取 Info.plist")
        }

        guard let bundleID = plist["CFBundleIdentifier"] as? String, bundleID == expectedBundleID else {
            throw UpdateError.bundleValidationFailed("Bundle Identifier 与当前应用不匹配")
        }

        guard let versionString = plist["CFBundleShortVersionString"] as? String,
              let bundleVersion = AppVersion(versionString),
              bundleVersion == expectedVersion else {
            throw UpdateError.bundleValidationFailed("应用版本号与目标发布版本不一致")
        }

        guard let executableName = plist["CFBundleExecutable"] as? String,
              !executableName.isEmpty,
              !executableName.contains("/") else {
            throw UpdateError.bundleValidationFailed("Info.plist 缺少有效的可执行文件配置")
        }

        let executableURL = stagedApp.appending(path: "Contents/MacOS/\(executableName)")
        let execValues = try? executableURL.resourceValues(forKeys: [.isRegularFileKey, .isSymbolicLinkKey])
        guard execValues?.isSymbolicLink != true,
              execValues?.isRegularFile == true,
              access(executableURL.path(percentEncoded: false), X_OK) == 0 else {
            throw UpdateError.bundleValidationFailed("缺少可执行主程序文件")
        }

        let verify = try await SubprocessRunner.run(
            executable: "/usr/bin/codesign",
            arguments: ["--verify", "--deep", "--strict", stagedApp.path(percentEncoded: false)]
        )
        guard verify.status == 0 else {
            throw UpdateError.bundleValidationFailed("代码签名完整性验证失败")
        }

        // Prevent a Developer ID signed installation from being downgraded to ad-hoc or another team.
        if let currentAppURL,
           let currentTeam = await teamIdentifier(for: currentAppURL) {
            let stagedTeam = await teamIdentifier(for: stagedApp)
            guard stagedTeam == currentTeam else {
                throw UpdateError.bundleValidationFailed("新版本签名团队与当前应用不一致")
            }
        }
    }

    static func teamIdentifier(for appURL: URL) async -> String? {
        guard let result = try? await SubprocessRunner.run(
            executable: "/usr/bin/codesign",
            arguments: ["-dvv", appURL.path(percentEncoded: false)]
        ), result.status == 0 else {
            return nil
        }
        // `codesign -dvv` prints signing metadata to stderr.
        let combined = result.stderrString + "\n" + result.stdoutString
        for line in combined.split(whereSeparator: \.isNewline) {
            if line.hasPrefix("TeamIdentifier=") {
                let team = String(line.dropFirst("TeamIdentifier=".count)).trimmingCharacters(in: .whitespaces)
                if !team.isEmpty, team.lowercased() != "not set" {
                    return team
                }
            }
        }
        return nil
    }
}

// MARK: - Atomic Swap & Relaunch Installer

enum UpdateInstaller {
    static let helperScriptBody = """
    #!/bin/sh
    set -eu

    OLD_PID="$1"
    STAGED_APP="$2"
    TARGET_APP="$3"
    WORK_DIR="$4"
    TARGET_UID="$5"
    LOG_FILE="$6"
    RELAUNCH_MODE="${7:-open}"
    BACKUP_APP="$WORK_DIR/backup.app"

    LOG_DIR="$(dirname "$LOG_FILE")"
    if [ -n "$LOG_FILE" ] && [ ! -L "$LOG_FILE" ] && [ ! -L "$LOG_DIR" ]; then
      mkdir -p "$LOG_DIR" 2>/dev/null || true
      if [ ! -L "$LOG_FILE" ]; then
        exec >>"$LOG_FILE" 2>&1
      fi
    fi
    echo "[$(date -u '+%Y-%m-%dT%H:%M:%SZ')] Starting update install pid=$OLD_PID target=$TARGET_APP"

    relaunch() {
      if [ "$RELAUNCH_MODE" != "open" ]; then
        return 0
      fi
      if [ "$(id -u)" -eq 0 ] && [ -n "$TARGET_UID" ]; then
        launchctl asuser "$TARGET_UID" open "$TARGET_APP" >/dev/null 2>&1 || true
      else
        open "$TARGET_APP" >/dev/null 2>&1 || true
      fi
    }

    # Wait up to 15s for the old process to exit cleanly before replacing the bundle.
    i=0
    while [ "$OLD_PID" -gt 1 ] 2>/dev/null && kill -0 "$OLD_PID" 2>/dev/null && [ "$i" -lt 150 ]; do
      sleep 0.1
      i=$((i + 1))
    done
    if [ "$OLD_PID" -gt 1 ] 2>/dev/null && kill -0 "$OLD_PID" 2>/dev/null; then
      kill -TERM "$OLD_PID" 2>/dev/null || true
      sleep 0.5
    fi

    rm -rf "$BACKUP_APP"
    if [ -e "$TARGET_APP" ]; then
      if ! mv "$TARGET_APP" "$BACKUP_APP"; then
        echo "Failed to back up existing app; aborting without changes."
        relaunch
        exit 1
      fi
    fi

    if ! mv "$STAGED_APP" "$TARGET_APP"; then
      echo "Swap failed; attempting rollback."
      if [ -e "$BACKUP_APP" ]; then
        rm -rf "$TARGET_APP"
        mv "$BACKUP_APP" "$TARGET_APP" || true
      fi
      relaunch
      exit 1
    fi

    xattr -cr "$TARGET_APP" 2>/dev/null || true
    relaunch

    echo "Update swap succeeded; removing staging work directory."
    rm -rf "$WORK_DIR"
    """

    static let elevatedHelperScriptBody = """
    set -eu

    OLD_PID="$1"
    STAGED_APP="$2"
    TARGET_APP="$3"
    WORK_DIR="$4"
    TARGET_UID="$5"
    RELAUNCH_MODE="${6:-open}"

    ROOT_WORK="$(mktemp -d /tmp/agy-update.XXXXXX)"
    chmod 700 "$ROOT_WORK"
    chown 0:0 "$ROOT_WORK" 2>/dev/null || true
    cleanup_root() {
      rm -rf "$ROOT_WORK"
    }
    trap cleanup_root EXIT

    if [ ! -d "$STAGED_APP" ] || [ -L "$STAGED_APP" ]; then
      exit 1
    fi

    ROOT_STAGED_APP="$ROOT_WORK/staged.app"
    BACKUP_APP="$ROOT_WORK/backup.app"
    /usr/bin/ditto --noextattr --norsrc "$STAGED_APP" "$ROOT_STAGED_APP"

    if [ ! -f "$ROOT_STAGED_APP/Contents/Info.plist" ] || ! /usr/bin/codesign --verify --deep --strict "$ROOT_STAGED_APP" >/dev/null 2>&1; then
      exit 1
    fi

    relaunch() {
      if [ "$RELAUNCH_MODE" != "open" ]; then
        return 0
      fi
      if [ "$(id -u)" -eq 0 ] && [ -n "$TARGET_UID" ]; then
        launchctl asuser "$TARGET_UID" open "$TARGET_APP" >/dev/null 2>&1 || true
      else
        open "$TARGET_APP" >/dev/null 2>&1 || true
      fi
    }

    # Wait up to 15s for the old process to exit cleanly before replacing the bundle.
    i=0
    while [ "$OLD_PID" -gt 1 ] 2>/dev/null && kill -0 "$OLD_PID" 2>/dev/null && [ "$i" -lt 150 ]; do
      sleep 0.1
      i=$((i + 1))
    done
    if [ "$OLD_PID" -gt 1 ] 2>/dev/null && kill -0 "$OLD_PID" 2>/dev/null; then
      kill -TERM "$OLD_PID" 2>/dev/null || true
      sleep 0.5
    fi

    if [ -e "$TARGET_APP" ]; then
      if ! mv "$TARGET_APP" "$BACKUP_APP"; then
        relaunch
        exit 1
      fi
    fi

    if ! mv "$ROOT_STAGED_APP" "$TARGET_APP"; then
      if [ -e "$BACKUP_APP" ]; then
        rm -rf "$TARGET_APP"
        mv "$BACKUP_APP" "$TARGET_APP" || true
      fi
      relaunch
      exit 1
    fi

    xattr -cr "$TARGET_APP" 2>/dev/null || true
    relaunch

    if [ -n "$WORK_DIR" ] && [ ! -L "$WORK_DIR" ]; then
      if [ "$(id -u)" -eq 0 ] && [ -n "$TARGET_UID" ]; then
        launchctl asuser "$TARGET_UID" /bin/rm -rf "$WORK_DIR" >/dev/null 2>&1 || true
      else
        rm -rf "$WORK_DIR"
      fi
    fi
    """

    static func writeHelperScript(in workDir: URL) throws -> URL {
        let scriptURL = workDir.appending(path: "install-update.sh")
        try Data(helperScriptBody.utf8).write(to: scriptURL, options: .atomic)
        guard chmod(scriptURL.path(percentEncoded: false), 0o700) == 0 else {
            throw UpdateError.installFailed("无法设置更新脚本权限")
        }
        return scriptURL
    }

    static func cacheBaseDirectory(bundleIdentifier: String) -> URL {
        let caches = FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask).first
            ?? FileManager.default.temporaryDirectory
        return caches.appending(path: "\(bundleIdentifier)/Updates", directoryHint: .isDirectory)
    }

    static func makeWorkDirectory(bundleIdentifier: String) throws -> URL {
        let base = cacheBaseDirectory(bundleIdentifier: bundleIdentifier)
        let workDir = base.appending(path: UUID().uuidString, directoryHint: .isDirectory)
        try FileManager.default.createDirectory(at: workDir, withIntermediateDirectories: true)
        _ = chmod(workDir.path(percentEncoded: false), 0o700)
        return workDir
    }

    static func cleanStaleWorkDirectories(bundleIdentifier: String, maxAge: TimeInterval = 3600) {
        let base = cacheBaseDirectory(bundleIdentifier: bundleIdentifier)
        let fm = FileManager.default
        guard let entries = try? fm.contentsOfDirectory(
            at: base,
            includingPropertiesForKeys: [.contentModificationDateKey, .isDirectoryKey],
            options: [.skipsHiddenFiles]
        ) else {
            return
        }
        let cutoff = Date().addingTimeInterval(-maxAge)
        for entry in entries {
            guard let values = try? entry.resourceValues(forKeys: [.contentModificationDateKey, .isDirectoryKey]),
                  values.isDirectory == true else {
                continue
            }
            if let modified = values.contentModificationDate, modified < cutoff {
                try? fm.removeItem(at: entry)
            }
        }
    }

    static func launchSwapHelper(
        stagedApp: URL,
        eligibility: UpdateInstallEligibility,
        workDir: URL,
        logFile: URL,
        currentPID: pid_t = getpid(),
        currentUID: uid_t = getuid()
    ) async throws {
        let targetApp: URL
        let needsElevation: Bool
        switch eligibility {
        case .writableDirect(let url):
            targetApp = url
            needsElevation = false
        case .requiresAdminAuthorization(let url):
            targetApp = url
            needsElevation = true
        case .ineligible(let reason):
            throw UpdateError.notEligible(reason)
        }

        if needsElevation {
            // Pass a self-contained inline script and arguments as AppleScript argv so root never executes
            // a mutable script from the user-writable cache directory or writes to user-owned log paths.
            let elevatedArgs = [
                elevatedHelperScriptBody,
                String(currentPID),
                stagedApp.path(percentEncoded: false),
                targetApp.path(percentEncoded: false),
                workDir.path(percentEncoded: false),
                String(currentUID),
                "open",
            ]
            let appleScript = """
            on run argv
                set inlineScript to item 1 of argv
                set cmd to "/usr/bin/nohup /bin/sh -c " & quoted form of inlineScript & " agy-update-installer"
                repeat with idx from 2 to count of argv
                    set cmd to cmd & " " & quoted form of ((item idx of argv) as text)
                end repeat
                set cmd to cmd & " >/dev/null 2>&1 &"
                do shell script cmd with administrator privileges
            end run
            """
            let result = try await SubprocessRunner.run(
                executable: "/usr/bin/osascript",
                arguments: ["-e", appleScript, "--"] + elevatedArgs
            )
            guard result.status == 0 else {
                let stderr = result.stderrString
                if stderr.contains("-128") || stderr.localizedCaseInsensitiveContains("cancel") {
                    throw UpdateError.authorizationCanceled
                }
                throw UpdateError.installFailed(stderr.isEmpty ? "管理员授权失败" : stderr)
            }
        } else {
            let scriptURL = try writeHelperScript(in: workDir)
            let helperArgs = [
                scriptURL.path(percentEncoded: false),
                String(currentPID),
                stagedApp.path(percentEncoded: false),
                targetApp.path(percentEncoded: false),
                workDir.path(percentEncoded: false),
                String(currentUID),
                logFile.path(percentEncoded: false),
                "open",
            ]
            let process = Process()
            process.executableURL = URL(fileURLWithPath: "/usr/bin/nohup")
            process.arguments = ["/bin/sh"] + helperArgs
            process.standardInput = FileHandle.nullDevice
            process.standardOutput = FileHandle.nullDevice
            process.standardError = FileHandle.nullDevice
            do {
                try process.run()
            } catch {
                throw UpdateError.installFailed(error.localizedDescription)
            }
        }
    }
}
