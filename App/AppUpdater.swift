import AppKit
import Foundation
import Observation

enum UpdatePhase: Equatable, Sendable {
    case idle
    case checking
    case upToDate
    case available(ReleaseInfo)
    case downloading(ReleaseInfo, progress: Double?, bytesWritten: Int64, totalBytes: Int64)
    case verifying(ReleaseInfo)
    case installing(ReleaseInfo)
    case relaunching(ReleaseInfo)
    case failed(message: String, release: ReleaseInfo?, canRetry: Bool)
}

@MainActor
@Observable
final class AppUpdater {
    static let autoCheckInterval: TimeInterval = 3600
    static let panelOpenCheckInterval: TimeInterval = 15 * 60
    private static let maxPersistedPayloadBytes = 64 * 1024

    private let client: UpdateNetworkClient
    private let defaults: UserDefaults
    private let bundleURL: URL
    private let bundleIdentifier: String
    private let terminateApp: @MainActor () -> Void

    private var backgroundLoopTask: Task<Void, Never>?
    private var activeTask: Task<Void, Never>?
    private var cachedETag: String?
    private var cachedPayload: Data?
    private var activeWorkDir: URL?

    let currentVersion: AppVersion
    let currentVersionDisplay: String

    private(set) var phase: UpdatePhase = .idle {
        didSet {
            if phase != oldValue {
                onStateChange?()
            }
        }
    }
    private(set) var lastCheckedAt: Date?
    private(set) var bannerDismissedVersion: String? {
        didSet {
            if bannerDismissedVersion != oldValue {
                onStateChange?()
            }
        }
    }
    private(set) var installEligibility: UpdateInstallEligibility
    @ObservationIgnored var onStateChange: (@MainActor () -> Void)?

    init(
        client: UpdateNetworkClient? = nil,
        defaults: UserDefaults = .standard,
        bundle: Bundle = .main,
        bundleURL: URL? = nil,
        currentVersionOverride: String? = nil,
        terminateApp: @escaping @MainActor () -> Void = { NSApplication.shared.terminate(nil) }
    ) {
        let resolvedBundleURL = bundleURL ?? bundle.bundleURL
        let resolvedBundleID = bundle.bundleIdentifier ?? "com.jixiaojian.antigravity-usage-board"
        let versionRaw = currentVersionOverride
            ?? (bundle.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String)
            ?? "0.0.0"
        let repo = (bundle.object(forInfoDictionaryKey: "AGYUpdateRepository") as? String)?
            .trimmingCharacters(in: .whitespacesAndNewlines)
        let repository = (repo?.isEmpty == false ? repo! : UpdateNetworkClient.defaultRepository)

        self.defaults = defaults
        self.bundleURL = resolvedBundleURL
        self.bundleIdentifier = resolvedBundleID
        self.terminateApp = terminateApp
        let parsedCurrentVersion = AppVersion(versionRaw) ?? AppVersion("0.0.0")!
        self.currentVersion = parsedCurrentVersion
        self.currentVersionDisplay = versionRaw
        let resolvedClient = client ?? UpdateNetworkClient(
            repository: repository,
            currentVersionString: versionRaw
        )
        self.client = resolvedClient
        self.installEligibility = UpdateInstallEligibility.evaluate(bundleURL: resolvedBundleURL)

        let storedCheck = defaults.double(forKey: UpdateDefaults.lastCheck)
        if storedCheck > 0 {
            self.lastCheckedAt = Date(timeIntervalSince1970: storedCheck)
        }
        if let dismissed = defaults.string(forKey: UpdateDefaults.dismissedVersion) {
            if let dismissedVersion = AppVersion(dismissed), dismissedVersion <= parsedCurrentVersion {
                defaults.removeObject(forKey: UpdateDefaults.dismissedVersion)
                self.bannerDismissedVersion = nil
            } else {
                self.bannerDismissedVersion = dismissed
            }
        } else {
            self.bannerDismissedVersion = nil
        }

        let storedETag = defaults.string(forKey: UpdateDefaults.cachedReleaseETag)
        let storedPayload = defaults.data(forKey: UpdateDefaults.cachedReleasePayload)
        if let storedPayload, storedPayload.count <= Self.maxPersistedPayloadBytes {
            do {
                if let cachedRelease = try resolvedClient.parseCachedRelease(data: storedPayload) {
                    self.cachedPayload = storedPayload
                    self.cachedETag = storedETag
                    if cachedRelease.version > parsedCurrentVersion {
                        self.phase = .available(cachedRelease)
                    } else {
                        self.clearPersistedReleaseCache()
                    }
                } else {
                    self.clearPersistedReleaseCache()
                }
            } catch {
                self.clearPersistedReleaseCache()
            }
        } else if storedPayload != nil || storedETag != nil {
            self.clearPersistedReleaseCache()
        }
    }

    var releasesPageURL: URL {
        client.releasesPageURL
    }

    var availableRelease: ReleaseInfo? {
        switch phase {
        case .available(let release),
             .downloading(let release, _, _, _),
             .verifying(let release),
             .installing(let release),
             .relaunching(let release):
            return release
        case .failed(_, let release, _):
            return release
        case .idle, .checking, .upToDate:
            return nil
        }
    }

    var hasPendingUpdate: Bool {
        availableRelease != nil
    }

    var isBusy: Bool {
        switch phase {
        case .checking, .downloading, .verifying, .installing, .relaunching:
            return true
        case .idle, .upToDate, .available, .failed:
            return false
        }
    }

    var shouldShowBanner: Bool {
        switch phase {
        case .available(let release):
            return bannerDismissedVersion != release.version.raw
        case .downloading, .verifying, .installing, .relaunching:
            return true
        case .failed(_, let release, _):
            return release != nil
        case .idle, .checking, .upToDate:
            return false
        }
    }

    var canInstallInPlace: Bool {
        if case .ineligible = installEligibility {
            return false
        }
        return true
    }

    var ineligibilityReason: String? {
        if case .ineligible(let reason) = installEligibility {
            return reason
        }
        return nil
    }

    func start() {
        UpdateInstaller.cleanStaleWorkDirectories(bundleIdentifier: bundleIdentifier)
        guard backgroundLoopTask == nil else { return }
        backgroundLoopTask = Task { [weak self] in
            // Delay the first background check slightly so launch stays instantaneous.
            try? await Task.sleep(for: .seconds(2))
            while let self, !Task.isCancelled {
                if self.isAutoCheckEnabled && self.shouldRunScheduledCheck() && !self.isBusy {
                    await self.performCheck(userInitiated: false)
                }
                try? await Task.sleep(for: .seconds(1800))
            }
        }
    }

    func checkIfNeededOnPanelOpen() {
        guard isAutoCheckEnabled, !isBusy else { return }
        if let lastCheckedAt, Date().timeIntervalSince(lastCheckedAt) < Self.panelOpenCheckInterval {
            return
        }
        checkForUpdates(userInitiated: false)
    }

    func checkForUpdates(userInitiated: Bool = true) {
        guard !isBusy else { return }
        activeTask?.cancel()
        activeTask = Task { [weak self] in
            await self?.performCheck(userInitiated: userInitiated)
        }
    }

    func triggerPrimaryUpdateAction() {
        guard availableRelease != nil, !isBusy else { return }
        if canInstallInPlace {
            installAvailableUpdate()
        } else {
            openReleasePage()
        }
    }

    func installAvailableUpdate() {
        guard let release = availableRelease, !isBusy else { return }
        installEligibility = UpdateInstallEligibility.evaluate(bundleURL: bundleURL)
        if case .ineligible(let reason) = installEligibility {
            phase = .failed(message: reason, release: release, canRetry: false)
            return
        }

        activeTask?.cancel()
        activeTask = Task { [weak self] in
            await self?.performInstall(release)
        }
    }

    func cancelUpdate() {
        activeTask?.cancel()
        activeTask = nil
        cleanupActiveWorkDir()

        if let release = availableRelease {
            phase = .available(release)
        } else {
            phase = .idle
        }
    }

    func dismissBanner() {
        switch phase {
        case .available(let release):
            bannerDismissedVersion = release.version.raw
            defaults.set(release.version.raw, forKey: UpdateDefaults.dismissedVersion)
        case .failed(_, let release, _):
            if let release {
                bannerDismissedVersion = release.version.raw
                defaults.set(release.version.raw, forKey: UpdateDefaults.dismissedVersion)
                phase = .available(release)
            } else {
                phase = .idle
            }
        default:
            break
        }
    }

    func openReleasePage() {
        let targetURL = availableRelease?.htmlURL ?? client.releasesPageURL
        NSWorkspace.shared.open(targetURL)
    }

    // MARK: - Internal Operations

    func performCheck(userInitiated: Bool) async {
        installEligibility = UpdateInstallEligibility.evaluate(bundleURL: bundleURL)
        let previousPhase = phase
        if userInitiated {
            phase = .checking
        }

        do {
            let result = try await client.fetchLatestRelease(
                previousETag: cachedETag,
                cachedPayload: cachedPayload
            )
            guard !Task.isCancelled else { return }

            cachedETag = result.etag
            cachedPayload = result.cachedPayload
            recordCheckTime()
            persistReleaseCache(etag: result.etag, payload: result.cachedPayload)

            if let release = result.release, release.version > currentVersion {
                if userInitiated && bannerDismissedVersion == release.version.raw {
                    bannerDismissedVersion = nil
                    defaults.removeObject(forKey: UpdateDefaults.dismissedVersion)
                }
                phase = .available(release)
            } else {
                clearPersistedReleaseCache()
                phase = .upToDate
            }
        } catch let error as UpdateError {
            guard !Task.isCancelled else { return }
            if userInitiated {
                phase = .failed(
                    message: error.localizedDescription,
                    release: previousPhaseRelease(previousPhase),
                    canRetry: true
                )
            } else {
                phase = previousPhase
            }
        } catch {
            guard !Task.isCancelled else { return }
            if userInitiated {
                phase = .failed(
                    message: error.localizedDescription,
                    release: previousPhaseRelease(previousPhase),
                    canRetry: true
                )
            } else {
                phase = previousPhase
            }
        }
    }

    private func performInstall(_ release: ReleaseInfo) async {
        phase = .downloading(release, progress: 0, bytesWritten: 0, totalBytes: release.asset.size)

        let workDir: URL
        do {
            workDir = try UpdateInstaller.makeWorkDirectory(bundleIdentifier: bundleIdentifier)
            activeWorkDir = workDir
        } catch {
            phase = .failed(message: "无法创建更新缓存目录：\(error.localizedDescription)", release: release, canRetry: true)
            return
        }

        do {
            // Fetch expected SHA-256 first so we fail fast if checksum metadata is unreachable.
            let expectedSHA256 = try await client.resolveExpectedSHA256(for: release.checksum)
            try Task.checkCancellation()

            let archiveURL = workDir.appending(path: release.asset.name)
            let expectedTotal = release.asset.size
            try await client.downloadFile(from: release.asset.downloadURL, to: archiveURL) { [weak self] written, total in
                let resolvedTotal = total > 0 ? total : expectedTotal
                let fraction: Double? = resolvedTotal > 0 ? min(max(Double(written) / Double(resolvedTotal), 0), 1) : nil
                Task { @MainActor [weak self] in
                    guard let self, case .downloading = self.phase else { return }
                    self.phase = .downloading(
                        release,
                        progress: fraction,
                        bytesWritten: written,
                        totalBytes: resolvedTotal
                    )
                }
            }
            try Task.checkCancellation()

            phase = .verifying(release)
            let actualSHA256 = try await Task.detached(priority: .userInitiated) {
                try UpdateNetworkClient.sha256Hex(of: archiveURL)
            }.value
            guard actualSHA256 == expectedSHA256 else {
                throw UpdateError.checksumMismatch
            }
            try Task.checkCancellation()

            let stagedApp = try await UpdateArchiveExtractor.extractCleanApp(
                from: archiveURL,
                format: release.asset.format,
                workDir: workDir
            )
            try Task.checkCancellation()

            try await UpdateBundleValidator.validate(
                stagedApp: stagedApp,
                expectedBundleID: bundleIdentifier,
                expectedVersion: release.version,
                currentAppURL: bundleURL
            )
            try Task.checkCancellation()

            phase = .installing(release)
            let logFile = UpdateInstaller.cacheBaseDirectory(bundleIdentifier: bundleIdentifier)
                .deletingLastPathComponent()
                .appending(path: "update.log")
            try await UpdateInstaller.launchSwapHelper(
                stagedApp: stagedApp,
                eligibility: installEligibility,
                workDir: workDir,
                logFile: logFile
            )

            // Ownership of workDir now belongs to the detached helper script.
            activeWorkDir = nil
            phase = .relaunching(release)
            try? await Task.sleep(for: .milliseconds(250))
            terminateApp()
        } catch let error as UpdateError {
            cleanupActiveWorkDir()
            switch error {
            case .cancelled:
                phase = .available(release)
            case .authorizationCanceled:
                phase = .failed(message: error.localizedDescription, release: release, canRetry: true)
            default:
                phase = .failed(message: error.localizedDescription, release: release, canRetry: true)
            }
        } catch is CancellationError {
            cleanupActiveWorkDir()
            phase = .available(release)
        } catch {
            cleanupActiveWorkDir()
            phase = .failed(message: error.localizedDescription, release: release, canRetry: true)
        }
    }

    private var isAutoCheckEnabled: Bool {
        defaults.object(forKey: UpdateDefaults.autoCheck) as? Bool ?? true
    }

    private func shouldRunScheduledCheck() -> Bool {
        guard let lastCheckedAt else { return true }
        return Date().timeIntervalSince(lastCheckedAt) >= Self.autoCheckInterval
    }

    private func recordCheckTime() {
        let now = Date()
        lastCheckedAt = now
        defaults.set(now.timeIntervalSince1970, forKey: UpdateDefaults.lastCheck)
    }

    private func previousPhaseRelease(_ phase: UpdatePhase) -> ReleaseInfo? {
        if case .available(let release) = phase { return release }
        if case .failed(_, let release, _) = phase { return release }
        return nil
    }

    private func persistReleaseCache(etag: String?, payload: Data?) {
        guard let payload, payload.count <= Self.maxPersistedPayloadBytes else {
            clearPersistedReleaseCache()
            return
        }
        defaults.set(payload, forKey: UpdateDefaults.cachedReleasePayload)
        if let etag, !etag.isEmpty {
            defaults.set(etag, forKey: UpdateDefaults.cachedReleaseETag)
        } else {
            defaults.removeObject(forKey: UpdateDefaults.cachedReleaseETag)
        }
    }

    private func clearPersistedReleaseCache() {
        cachedETag = nil
        cachedPayload = nil
        defaults.removeObject(forKey: UpdateDefaults.cachedReleasePayload)
        defaults.removeObject(forKey: UpdateDefaults.cachedReleaseETag)
    }

    private func cleanupActiveWorkDir() {
        if let workDir = activeWorkDir {
            try? FileManager.default.removeItem(at: workDir)
            activeWorkDir = nil
        }
    }
}
