import Foundation
import Observation

enum RemoteSyncPhase: Equatable, Sendable {
    case idle
    case pushing
    case succeeded(at: Date, statusCode: Int)
    case failed(message: String, at: Date, isAuthError: Bool)
}

@MainActor
@Observable
final class RemoteSyncManager {
    private let configStore: RemoteSyncConfigStore
    private let client: RemoteSyncClient
    private let deviceInfo: RemoteDeviceInfo
    private let nowProvider: @Sendable () -> Date

    private var scheduleTask: Task<Void, Never>?
    private var activePushTask: Task<Void, Never>?
    private var isPushInFlight = false
    private var hasCompletedStartupPush = false
    private var hasLocalSnapshot = false
    private var hasConfigLoadError = false
    private var lastPersistedAccountTimestamp: Date?
    private var latestLiveAccounts: [RemoteSyncAccount]?
    private var latestLiveObservedAt: Date?

    var refreshBeforePush: (@MainActor (_ forceAccount: Bool) async -> Void)?
    var usageProvider: (@MainActor (_ now: Date) async -> RemoteUsageData)?

    private(set) var config: RemoteSyncConfig
    private(set) var phase: RemoteSyncPhase = .idle
    private(set) var lastSuccessAt: Date?
    private(set) var consecutiveFailures = 0
    private(set) var lastLoadError: String?
    private(set) var lastSaveError: String?
    private(set) var pendingExternalImport: RemoteSyncImportConfig?
    private(set) var pendingExternalImportError: String?

    init(
        configStore: RemoteSyncConfigStore = RemoteSyncConfigStore(),
        client: RemoteSyncClient = RemoteSyncClient(),
        deviceInfo: RemoteDeviceInfo = .current(),
        nowProvider: @escaping @Sendable () -> Date = { .now }
    ) {
        self.configStore = configStore
        self.client = client
        self.deviceInfo = deviceInfo
        self.nowProvider = nowProvider
        let loaded = configStore.loadResult()
        self.config = loaded.config
        self.lastLoadError = loaded.loadError
        self.hasConfigLoadError = loaded.loadError != nil
        self.lastPersistedAccountTimestamp = loaded.config.accountObservedAt
    }

    var hostname: String { deviceInfo.hostname }

    var urlValidation: RemoteSyncURLValidationResult {
        RemoteSyncURLValidator.validate(config.trimmedEndpointURL)
    }

    var tokenValidationError: String? {
        RemoteSyncTokenValidator.validate(config.trimmedToken)
    }

    var canPush: Bool {
        urlValidation.url != nil && tokenValidationError == nil
    }

    var isPushing: Bool {
        if isPushInFlight { return true }
        if case .pushing = phase { return true }
        return false
    }

    func start() {
        restartScheduler()
    }

    func stop() {
        scheduleTask?.cancel()
        scheduleTask = nil
        activePushTask?.cancel()
        activePushTask = nil
    }

    /// Called by `UsageStore` whenever a scan or account check updates local data.
    /// `accounts` must only be non-nil when `AppAccountReader` actually ran a fresh probe.
    func updateObservedData(snapshot: UsageSnapshot?, accounts: [AppAccountIdentity]?) {
        let now = nowProvider()
        if snapshot != nil {
            hasLocalSnapshot = true
        }
        if let accounts {
            let mapped = RemoteSyncAccount.normalized(accounts.map(RemoteSyncAccount.init))
            latestLiveAccounts = mapped
            if !mapped.isEmpty {
                latestLiveObservedAt = now
                persistAccountCacheIfNeeded(mapped, observedAt: now)
            } else {
                latestLiveObservedAt = nil
            }
        }

        if config.enabled, canPush, !hasCompletedStartupPush, hasLocalSnapshot, !isPushInFlight {
            hasCompletedStartupPush = true
            launchPushTask(trigger: .startup, refreshLocal: false)
        }
    }

    func updateConfig(_ mutate: (inout RemoteSyncConfig) -> Void) {
        var next = config
        mutate(&next)
        next.intervalMinutes = next.effectiveIntervalMinutes
        guard next != config || hasConfigLoadError else { return }

        let wasReady = config.enabled && canPush
        config = next
        let isReady = next.enabled && canPush
        let becameReady = isReady && !wasReady
        consecutiveFailures = 0
        lastSaveError = nil
        do {
            try configStore.save(next)
            lastLoadError = nil
            hasConfigLoadError = false
        } catch {
            lastSaveError = "配置保存失败：\(error.localizedDescription)"
        }

        if !isReady {
            hasCompletedStartupPush = false
            scheduleTask?.cancel()
            scheduleTask = nil
            if !next.enabled, case .failed = phase {
                phase = .idle
            }
        } else {
            restartScheduler()
            if becameReady, hasLocalSnapshot, !hasCompletedStartupPush, !isPushInFlight {
                hasCompletedStartupPush = true
                launchPushTask(trigger: .startup, refreshLocal: false)
            }
        }
    }

    func pushNow(trigger: RemoteSyncTrigger = .manual) {
        launchPushTask(trigger: trigger, refreshLocal: true)
    }

    /// Stages an incoming `agy-sync://` URL for explicit user confirmation in the Settings UI.
    func receiveExternalImportURL(_ url: URL) {
        do {
            pendingExternalImport = try RemoteSyncImportParser.parse(url.absoluteString)
            pendingExternalImportError = nil
        } catch {
            pendingExternalImport = nil
            pendingExternalImportError = error.localizedDescription
        }
    }

    func clearPendingExternalImport() {
        pendingExternalImport = nil
        pendingExternalImportError = nil
    }

    /// Applies an imported sync configuration while preserving this machine's unique `device_id` and cached accounts.
    func applyImport(_ imported: RemoteSyncImportConfig, triggerPush: Bool = true) {
        pendingExternalImport = nil
        pendingExternalImportError = nil
        updateConfig { next in
            next.endpointURL = imported.endpointURL
            next.token = imported.token
            next.enabled = imported.enabled
            if let interval = imported.intervalMinutes {
                next.intervalMinutes = interval
            }
            if let member = imported.memberDisplayName {
                next.memberDisplayName = member
            }
            if let device = imported.deviceLabel {
                next.deviceLabel = device
            }
        }
        if triggerPush, config.enabled, canPush, !isPushInFlight {
            pushNow(trigger: .manual)
        }
    }

    @discardableResult
    func performPush(trigger: RemoteSyncTrigger, refreshLocal: Bool) async -> Bool {
        guard !isPushInFlight else { return false }

        if let validationError = currentValidationError() {
            phase = .failed(message: validationError, at: nowProvider(), isAuthError: false)
            return false
        }

        let previousPhase = phase
        let startedEnabled = config.enabled
        isPushInFlight = true
        phase = .pushing
        if startedEnabled {
            hasCompletedStartupPush = true
        }
        defer {
            isPushInFlight = false
        }

        if trigger == .manual || trigger == .test {
            consecutiveFailures = 0
        }

        if refreshLocal, let refreshBeforePush {
            // Always probe live accounts before pushing so background live/cached transitions stay accurate.
            await refreshBeforePush(true)
        }

        if Task.isCancelled {
            phase = previousPhase == .pushing ? .idle : previousPhase
            return false
        }

        if startedEnabled, !config.enabled, (trigger == .startup || trigger == .scheduled) {
            phase = previousPhase == .pushing ? .idle : previousPhase
            return false
        }

        if let validationError = currentValidationError() {
            phase = .failed(message: validationError, at: nowProvider(), isAuthError: false)
            return false
        }

        let now = nowProvider()
        let usage: RemoteUsageData
        if let usageProvider {
            usage = await usageProvider(now)
        } else {
            usage = RemoteUsageData.empty(now: now)
        }

        if Task.isCancelled {
            phase = previousPhase == .pushing ? .idle : previousPhase
            return false
        }

        let payload = buildPayload(trigger: trigger, now: now, usage: usage)
        let hadFailures = consecutiveFailures > 0

        do {
            let result = try await client.push(
                payload: payload,
                to: config.trimmedEndpointURL,
                token: config.trimmedToken,
                now: now
            )
            consecutiveFailures = 0
            lastSuccessAt = result.sentAt
            phase = .succeeded(at: result.sentAt, statusCode: result.statusCode)
            if hadFailures || trigger == .manual || trigger == .test {
                restartScheduler()
            }
            return true
        } catch is CancellationError {
            phase = previousPhase == .pushing ? .idle : previousPhase
            return false
        } catch let error as RemoteSyncError {
            consecutiveFailures += 1
            phase = .failed(
                message: error.localizedDescription,
                at: nowProvider(),
                isAuthError: error.isAuthError
            )
            return false
        } catch {
            consecutiveFailures += 1
            phase = .failed(
                message: error.localizedDescription,
                at: nowProvider(),
                isAuthError: false
            )
            return false
        }
    }

    func buildPayload(
        trigger: RemoteSyncTrigger,
        now: Date? = nil,
        usage: RemoteUsageData? = nil
    ) -> RemoteSyncPayload {
        let timestamp = now ?? nowProvider()
        let resolvedUsage = usage ?? RemoteUsageData.empty(now: timestamp)
        return RemoteSyncPayload.make(
            config: config,
            deviceInfo: deviceInfo,
            liveAccounts: latestLiveAccounts,
            liveObservedAt: latestLiveObservedAt,
            usage: resolvedUsage,
            trigger: trigger,
            now: timestamp
        )
    }

    func previewPayloadJSON(usage: RemoteUsageData? = nil) -> String? {
        let payload = buildPayload(trigger: .test, usage: usage)
        guard let data = try? payload.encodedJSON(prettyPrinted: true) else { return nil }
        return String(data: data, encoding: .utf8)
    }

    func makePreviewPayloadJSON() async -> String? {
        let now = nowProvider()
        let usage = if let usageProvider {
            await usageProvider(now)
        } else {
            RemoteUsageData.empty(now: now)
        }
        return previewPayloadJSON(usage: usage)
    }

    // MARK: - Private

    private func currentValidationError() -> String? {
        switch urlValidation {
        case .empty:
            return "请先填写服务器地址"
        case .invalid(let reason):
            return reason
        case .valid:
            return tokenValidationError
        }
    }

    private func launchPushTask(trigger: RemoteSyncTrigger, refreshLocal: Bool) {
        guard !isPushInFlight else { return }
        activePushTask = Task { [weak self] in
            await self?.performPush(trigger: trigger, refreshLocal: refreshLocal)
        }
    }

    private func restartScheduler() {
        scheduleTask?.cancel()
        scheduleTask = nil
        guard config.enabled, canPush else { return }

        scheduleTask = Task { [weak self] in
            while let self, !Task.isCancelled {
                let delay = RemoteSyncBackoff.delaySeconds(
                    intervalMinutes: self.config.effectiveIntervalMinutes,
                    consecutiveFailures: self.consecutiveFailures
                )
                try? await Task.sleep(for: .seconds(delay))
                guard !Task.isCancelled, self.config.enabled, self.canPush else { break }
                await self.performPush(trigger: .scheduled, refreshLocal: true)
            }
        }
    }

    private func persistAccountCacheIfNeeded(_ accounts: [RemoteSyncAccount], observedAt: Date) {
        // Never overwrite a corrupted or unreadable config file during background account cache updates.
        guard !hasConfigLoadError else { return }

        let cacheable = RemoteSyncAccount.normalized(accounts, keepQuota: false)
        let accountsChanged = cacheable != config.cachedAccounts
        let shouldRefreshTimestamp = lastPersistedAccountTimestamp.map {
            observedAt.timeIntervalSince($0) >= 3600
        } ?? true

        guard accountsChanged || shouldRefreshTimestamp else { return }
        config.cachedAccounts = cacheable
        config.accountObservedAt = observedAt
        lastPersistedAccountTimestamp = observedAt
        try? configStore.save(config)
    }
}
