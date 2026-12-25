import AppKit
import Darwin
import Foundation
import Network
import Observation

enum RemoteSyncPhase: Equatable, Sendable {
    case idle
    case pushing
    case succeeded(at: Date, statusCode: Int)
    case waitingForNetwork(lastError: String?, since: Date)
    case failed(message: String, at: Date, isAuthError: Bool)
}

struct RemoteSyncNetworkSnapshot: Equatable, Sendable {
    let isReachable: Bool
    let isConstrained: Bool
    let isExpensive: Bool
    let fingerprint: String

    nonisolated static func from(path: NWPath) -> RemoteSyncNetworkSnapshot {
        let interfaces = path.availableInterfaces
            .map { "\($0.name):\(interfaceTypeName($0.type))" }
            .sorted()
            .joined(separator: ",")
        let gateways = path.gateways
            .map { String(describing: $0) }
            .sorted()
            .joined(separator: ",")
        let statusName: String
        switch path.status {
        case .satisfied:
            statusName = "satisfied"
        case .unsatisfied:
            statusName = "unsatisfied"
        case .requiresConnection:
            statusName = "requiresConnection"
        @unknown default:
            statusName = "unknown"
        }
        let fingerprint = "\(statusName)|if=\(interfaces)|gw=\(gateways)|v4=\(path.supportsIPv4)|v6=\(path.supportsIPv6)|dns=\(path.supportsDNS)"
        return RemoteSyncNetworkSnapshot(
            isReachable: path.status == .satisfied,
            isConstrained: path.isConstrained,
            isExpensive: path.isExpensive,
            fingerprint: fingerprint
        )
    }

    nonisolated private static func interfaceTypeName(_ type: NWInterface.InterfaceType) -> String {
        switch type {
        case .wifi: return "wifi"
        case .wiredEthernet: return "ethernet"
        case .cellular: return "cellular"
        case .loopback: return "loopback"
        case .other: return "other"
        @unknown default: return "unknown"
        }
    }
}

@MainActor
protocol RemoteSyncConnectivityMonitoring: AnyObject {
    func start(
        onNetworkChange: @escaping @MainActor (RemoteSyncNetworkSnapshot) -> Void,
        onSystemWake: @escaping @MainActor () -> Void
    )
    func stop()
}

@MainActor
final class SystemRemoteSyncConnectivityMonitor: RemoteSyncConnectivityMonitoring {
    private let queue = DispatchQueue(label: "com.antigravity.usagebar.network-monitor", qos: .utility)
    private var monitor: NWPathMonitor?
    private var wakeObserver: NSObjectProtocol?

    func start(
        onNetworkChange: @escaping @MainActor (RemoteSyncNetworkSnapshot) -> Void,
        onSystemWake: @escaping @MainActor () -> Void
    ) {
        stop()

        let monitor = NWPathMonitor()
        monitor.pathUpdateHandler = { path in
            let snapshot = RemoteSyncNetworkSnapshot.from(path: path)
            Task { @MainActor in
                onNetworkChange(snapshot)
            }
        }
        monitor.start(queue: queue)
        self.monitor = monitor

        wakeObserver = NSWorkspace.shared.notificationCenter.addObserver(
            forName: NSWorkspace.didWakeNotification,
            object: nil,
            queue: .main
        ) { _ in
            Task { @MainActor in
                onSystemWake()
            }
        }
    }

    func stop() {
        monitor?.cancel()
        monitor = nil
        if let wakeObserver {
            NSWorkspace.shared.notificationCenter.removeObserver(wakeObserver)
            self.wakeObserver = nil
        }
    }
}

@MainActor
@Observable
final class RemoteSyncManager {
    private let configStore: RemoteSyncConfigStore
    private let client: RemoteSyncClient
    private let deviceInfo: RemoteDeviceInfo
    private let policyStore: QuotaPolicyStore
    private let guardInstaller: QuotaGuardInstaller
    private let cycleSummaryStore: CycleSummaryStore
    private let nowProvider: @Sendable () -> Date

    private struct TriggerFileStamp: Comparable, Equatable, Sendable {
        let seconds: Int
        let nanoseconds: Int

        static func < (lhs: TriggerFileStamp, rhs: TriggerFileStamp) -> Bool {
            if lhs.seconds != rhs.seconds {
                return lhs.seconds < rhs.seconds
            }
            return lhs.nanoseconds < rhs.nanoseconds
        }
    }

    private var scheduleTask: Task<Void, Never>?
    private var recoveryTask: Task<Void, Never>?
    private var triggerWatchTask: Task<Void, Never>?
    private var activePushTask: Task<Bool, Never>?
    private var initialNetworkFallbackTask: Task<Void, Never>?
    private var activePolicyRefreshTask: Task<Void, Never>?
    private var guardMessageClearTask: Task<Void, Never>?
    private var connectivityMonitor: (any RemoteSyncConnectivityMonitoring)?
    private let hasExplicitConnectivityMonitor: Bool
    private let networkRecoveryDebounce: Duration
    private let wakeRecoveryDelay: Duration
    private var scheduleGeneration: UInt64 = 0
    private var isStarted = false
    private var isPushInFlight = false
    private var activePushStartedAt: ContinuousClock.Instant?
    private var hasReceivedInitialNetworkSnapshot = false
    private var hasCompletedStartupPush = false
    private var hasLocalSnapshot = false
    private var hasConfigLoadError = false
    private var lastPersistedAccountTimestamp: Date?
    private var lastHandledTriggerStamp: TriggerFileStamp?
    private var lastPushCompletedAt: ContinuousClock.Instant?
    private var latestLiveAccounts: [RemoteSyncAccount]?
    private var latestLiveObservedAt: Date?
    private var cycleRefreshTask: Task<Void, Never>?
    private var lastCycleRefreshAt: Date?
    private var isPanelVisible = false

    var refreshBeforePush: (@MainActor (_ forceAccount: Bool) async -> Void)?
    var usageProvider: (@MainActor (_ now: Date) async -> RemoteUsageData)?
    var onCycleStartChange: (@MainActor (_ start: Date?) -> Void)?

    private(set) var config: RemoteSyncConfig
    private(set) var phase: RemoteSyncPhase = .idle
    private(set) var lastSuccessAt: Date?
    private(set) var consecutiveFailures = 0
    private(set) var lastFailureKind: RemoteSyncFailureKind = .transient
    private(set) var networkSnapshot: RemoteSyncNetworkSnapshot?
    private(set) var nextRetryAt: Date?
    private(set) var lastLoadError: String?
    private(set) var lastSaveError: String?
    private(set) var pendingExternalImport: RemoteSyncImportConfig?
    private(set) var pendingExternalImportError: String?
    private(set) var latestPolicy: RemoteQuotaPolicy?
    private(set) var guardStatus: QuotaGuardStatus = .empty
    private(set) var guardActionMessage: String?
    private(set) var guardActionIsError = false
    private(set) var isRefreshingPolicy = false
    private(set) var latestCycleSummary: RemoteCycleSummary?
    private(set) var selectedCyclePoolID: Int?
    private(set) var isRefreshingCycleSummary = false
    private(set) var cycleSummaryError: String?
    private(set) var cycleEndpointUnsupported = false

    init(
        configStore: RemoteSyncConfigStore = RemoteSyncConfigStore(),
        client: RemoteSyncClient = RemoteSyncClient(),
        deviceInfo: RemoteDeviceInfo = .current(),
        policyStore: QuotaPolicyStore = QuotaPolicyStore(),
        guardInstaller: QuotaGuardInstaller = QuotaGuardInstaller(),
        cycleSummaryStore: CycleSummaryStore = CycleSummaryStore(),
        connectivityMonitor: (any RemoteSyncConnectivityMonitoring)? = nil,
        networkRecoveryDebounce: Duration = .seconds(2),
        wakeRecoveryDelay: Duration = .seconds(3),
        nowProvider: @escaping @Sendable () -> Date = { .now }
    ) {
        self.configStore = configStore
        self.client = client
        self.deviceInfo = deviceInfo
        self.policyStore = policyStore
        self.guardInstaller = guardInstaller
        self.cycleSummaryStore = cycleSummaryStore
        self.connectivityMonitor = connectivityMonitor
        self.hasExplicitConnectivityMonitor = connectivityMonitor != nil
        self.networkRecoveryDebounce = networkRecoveryDebounce
        self.wakeRecoveryDelay = wakeRecoveryDelay
        self.nowProvider = nowProvider
        let loaded = configStore.loadResult()
        self.config = loaded.config
        self.lastLoadError = loaded.loadError
        self.hasConfigLoadError = loaded.loadError != nil
        self.lastPersistedAccountTimestamp = loaded.config.accountObservedAt
        self.latestPolicy = policyStore.load()
        self.guardStatus = guardInstaller.loadStatus()
        self.latestCycleSummary = cycleSummaryStore.load()
        self.selectedCyclePoolID = self.latestCycleSummary?.selectedPool?.poolID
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

    var shouldPreferCycle: Bool {
        config.enabled && canPush
    }

    var selectedCycleStart: Date? {
        let pool = latestCycleSummary?.pools.first { $0.poolID == selectedCyclePoolID } ?? latestCycleSummary?.selectedPool
        return RemoteSyncDateFormatting.parseISO8601(pool?.cycleStart ?? "")
    }

    func setPanelVisible(_ visible: Bool) {
        isPanelVisible = visible
        if visible {
            refreshCycleSummary()
        }
    }

    func selectCyclePool(_ poolID: Int) {
        guard latestCycleSummary?.pools.contains(where: { $0.poolID == poolID }) == true else { return }
        selectedCyclePoolID = poolID
        let pool = latestCycleSummary?.pools.first { $0.poolID == poolID }
        onCycleStartChange?(RemoteSyncDateFormatting.parseISO8601(pool?.cycleStart ?? ""))
    }

    func refreshCycleSummary(force: Bool = false) {
        guard config.enabled, canPush, !config.deviceID.isEmpty else { return }
        if !force, let last = lastCycleRefreshAt, nowProvider().timeIntervalSince(last) < 30 {
            return
        }
        if isRefreshingCycleSummary { return }
        lastCycleRefreshAt = nowProvider()
        isRefreshingCycleSummary = true
        cycleSummaryError = nil
        cycleRefreshTask?.cancel()
        cycleRefreshTask = Task { @MainActor [weak self] in
            guard let self else { return }
            defer {
                self.isRefreshingCycleSummary = false
                self.cycleRefreshTask = nil
            }
            do {
                let summary = try await self.client.fetchCycleSummary(
                    from: self.config.trimmedEndpointURL,
                    deviceID: self.config.deviceID,
                    token: self.config.trimmedToken
                )
                if let summary {
                    self.latestCycleSummary = summary
                    self.selectedCyclePoolID = summary.pools.first(where: { $0.poolID == self.selectedCyclePoolID })?.poolID
                        ?? summary.defaultPoolID
                        ?? summary.pools.first?.poolID
                    try? self.cycleSummaryStore.save(summary)
                    self.cycleEndpointUnsupported = false
                    self.cycleSummaryError = nil
                    let pool = summary.pools.first { $0.poolID == self.selectedCyclePoolID } ?? summary.selectedPool
                    self.onCycleStartChange?(RemoteSyncDateFormatting.parseISO8601(pool?.cycleStart ?? ""))
                } else {
                    self.cycleEndpointUnsupported = true
                    self.cycleSummaryError = nil
                    let cached = self.latestCycleSummary ?? self.cycleSummaryStore.load()
                    self.latestCycleSummary = cached
                    let pool = cached?.selectedPool
                    self.onCycleStartChange?(RemoteSyncDateFormatting.parseISO8601(pool?.cycleStart ?? ""))
                }
            } catch is CancellationError {
            } catch RemoteSyncError.cycleDeviceNotFound {
                self.cycleEndpointUnsupported = false
                self.cycleSummaryError = "等待本机首次推送后获取团队本期数据"
                if self.latestCycleSummary == nil {
                    self.latestCycleSummary = self.cycleSummaryStore.load()
                }
            } catch {
                self.cycleSummaryError = error.localizedDescription
                if self.latestCycleSummary == nil {
                    self.latestCycleSummary = self.cycleSummaryStore.load()
                }
                let pool = self.latestCycleSummary?.selectedPool
                self.onCycleStartChange?(RemoteSyncDateFormatting.parseISO8601(pool?.cycleStart ?? ""))
            }
        }
    }

    var isPushing: Bool {
        if isPushInFlight { return true }
        if case .pushing = phase { return true }
        return false
    }

    var isEffectiveNetworkReachable: Bool {
        if RemoteSyncURLValidator.isLoopbackEndpoint(config.trimmedEndpointURL) {
            return true
        }
        return networkSnapshot?.isReachable ?? true
    }

    var isInRetryOrOfflineState: Bool {
        switch phase {
        case .waitingForNetwork, .failed:
            return true
        case .idle, .pushing, .succeeded:
            return false
        }
    }

    func start() {
        isStarted = true
        hasReceivedInitialNetworkSnapshot = false
        initialNetworkFallbackTask?.cancel()
        initialNetworkFallbackTask = nil
        if connectivityMonitor == nil && !hasExplicitConnectivityMonitor {
            connectivityMonitor = SystemRemoteSyncConnectivityMonitor()
        }
        connectivityMonitor?.start(
            onNetworkChange: { [weak self] snapshot in
                self?.handleNetworkChange(snapshot)
            },
            onSystemWake: { [weak self] in
                self?.handleSystemWake()
            }
        )
        if connectivityMonitor != nil && !hasReceivedInitialNetworkSnapshot {
            initialNetworkFallbackTask = Task { [weak self] in
                try? await Task.sleep(for: .milliseconds(500))
                guard !Task.isCancelled, let self else { return }
                self.initialNetworkFallbackTask = nil
                guard !self.hasReceivedInitialNetworkSnapshot else { return }
                self.hasReceivedInitialNetworkSnapshot = true
                self.triggerDeferredStartupPushIfNeeded()
            }
        }
        restartScheduler()
        syncTriggerWatcherState()
    }

    func stop() {
        isStarted = false
        hasReceivedInitialNetworkSnapshot = false
        initialNetworkFallbackTask?.cancel()
        initialNetworkFallbackTask = nil
        connectivityMonitor?.stop()
        recoveryTask?.cancel()
        recoveryTask = nil
        scheduleGeneration &+= 1
        scheduleTask?.cancel()
        scheduleTask = nil
        nextRetryAt = nil
        triggerWatchTask?.cancel()
        triggerWatchTask = nil
        activePushTask?.cancel()
        activePushTask = nil
        activePushStartedAt = nil
        activePolicyRefreshTask?.cancel()
        activePolicyRefreshTask = nil
        cycleRefreshTask?.cancel()
        cycleRefreshTask = nil
        guardMessageClearTask?.cancel()
        guardMessageClearTask = nil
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
            let shouldWaitForInitialNetwork = isStarted && connectivityMonitor != nil && !hasReceivedInitialNetworkSnapshot
            if !shouldWaitForInitialNetwork {
                if isEffectiveNetworkReachable {
                    hasCompletedStartupPush = true
                    launchPushTask(trigger: .startup, refreshLocal: false)
                } else {
                    phase = .waitingForNetwork(lastError: preservedErrorFromCurrentPhase(), since: now)
                }
            }
        }
    }

    func updateConfig(_ mutate: (inout RemoteSyncConfig) -> Void) {
        var next = config
        mutate(&next)
        next.intervalMinutes = next.effectiveIntervalMinutes
        guard next != config || hasConfigLoadError else { return }

        let wasReady = config.enabled && canPush
        let previousEndpoint = config.trimmedEndpointURL
        let previousToken = config.trimmedToken
        config = next
        let isReady = next.enabled && canPush
        let becameReady = isReady && !wasReady
        consecutiveFailures = 0
        lastFailureKind = .transient
        lastSaveError = nil
        do {
            try configStore.save(next)
            lastLoadError = nil
            hasConfigLoadError = false
        } catch {
            lastSaveError = "配置保存失败：\(error.localizedDescription)"
        }

        if !isReady || previousEndpoint != next.trimmedEndpointURL || previousToken != next.trimmedToken {
            latestCycleSummary = nil
            selectedCyclePoolID = nil
            cycleEndpointUnsupported = false
            cycleSummaryError = nil
            try? FileManager.default.removeItem(at: cycleSummaryStore.fileURL)
            onCycleStartChange?(nil)
        }

        if !isReady {
            hasCompletedStartupPush = false
            recoveryTask?.cancel()
            recoveryTask = nil
            scheduleGeneration &+= 1
            scheduleTask?.cancel()
            scheduleTask = nil
            nextRetryAt = nil
            syncTriggerWatcherState()
            if !next.enabled {
                switch phase {
                case .failed, .waitingForNetwork:
                    phase = .idle
                case .idle, .pushing, .succeeded:
                    break
                }
            }
        } else {
            if !isEffectiveNetworkReachable {
                recoveryTask?.cancel()
                recoveryTask = nil
                scheduleGeneration &+= 1
                scheduleTask?.cancel()
                scheduleTask = nil
                nextRetryAt = nil
                if !isPushInFlight {
                    phase = .waitingForNetwork(lastError: nil, since: nowProvider())
                }
                syncTriggerWatcherState()
            } else {
                if case .waitingForNetwork = phase {
                    phase = .idle
                }
                restartScheduler()
                syncTriggerWatcherState()
                if becameReady, hasLocalSnapshot, !hasCompletedStartupPush, !isPushInFlight {
                    let shouldWaitForInitialNetwork = isStarted && connectivityMonitor != nil && !hasReceivedInitialNetworkSnapshot
                    if !shouldWaitForInitialNetwork {
                        hasCompletedStartupPush = true
                        launchPushTask(trigger: .startup, refreshLocal: false)
                    }
                }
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

    /// Stages a parsed import configuration (e.g. from the clipboard) for explicit user confirmation.
    func stageExternalImport(_ config: RemoteSyncImportConfig) {
        pendingExternalImport = config
        pendingExternalImportError = nil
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
        guard !Task.isCancelled else {
            activePushTask = nil
            return false
        }
        guard !isPushInFlight else { return false }

        if let validationError = currentValidationError() {
            activePushTask = nil
            phase = .failed(message: validationError, at: nowProvider(), isAuthError: false)
            return false
        }

        let previousPhase = phase
        let startedEnabled = config.enabled
        isPushInFlight = true
        activePushStartedAt = ContinuousClock.now
        phase = .pushing
        if startedEnabled {
            hasCompletedStartupPush = true
        }

        let pushTask = Task<Bool, Never> { @MainActor [weak self] in
            guard let self else { return false }
            defer {
                self.isPushInFlight = false
                self.activePushStartedAt = nil
                self.activePushTask = nil
            }
            return await self.executePush(
                trigger: trigger,
                refreshLocal: refreshLocal,
                previousPhase: previousPhase,
                startedEnabled: startedEnabled
            )
        }
        activePushTask = pushTask
        return await withTaskCancellationHandler {
            await pushTask.value
        } onCancel: {
            pushTask.cancel()
        }
    }

    private func executePush(
        trigger: RemoteSyncTrigger,
        refreshLocal: Bool,
        previousPhase: RemoteSyncPhase,
        startedEnabled: Bool
    ) async -> Bool {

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
            lastFailureKind = .transient
            lastSuccessAt = result.sentAt
            lastPushCompletedAt = ContinuousClock.now
            phase = .succeeded(at: result.sentAt, statusCode: result.statusCode)
            if isPanelVisible {
                refreshCycleSummary(force: true)
            }
            let prevSuggested = latestPolicy?.suggestedSyncIntervalSeconds
            if let policy = result.policy, shouldAcceptIncomingPolicy(policy) {
                do {
                    try policyStore.save(policy)
                } catch {
                    setGuardActionMessage("保存策略缓存失败：\(error.localizedDescription)", isError: true)
                }
                latestPolicy = policy
            } else if let warning = result.policyDecodeWarning {
                setGuardActionMessage(warning, isError: true)
            }
            guardStatus = guardInstaller.loadStatus()
            syncTriggerWatcherState()
            let nextSuggested = latestPolicy?.suggestedSyncIntervalSeconds
            if trigger != .scheduled, (hadFailures || trigger == .manual || trigger == .test || prevSuggested != nextSuggested) {
                restartScheduler()
            }
            return true
        } catch is CancellationError {
            phase = previousPhase == .pushing ? .idle : previousPhase
            return false
        } catch let error as RemoteSyncError {
            handlePushFailure(
                message: error.localizedDescription,
                isAuthError: error.isAuthError,
                failureKind: error.failureKind,
                trigger: trigger
            )
            return false
        } catch {
            handlePushFailure(
                message: error.localizedDescription,
                isAuthError: false,
                failureKind: .transient,
                trigger: trigger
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

    func reloadGuardStatus() {
        guardStatus = guardInstaller.loadStatus()
        latestPolicy = policyStore.load()
        syncTriggerWatcherState()
    }

    func installQuotaGuard(failMode: QuotaGuardFailMode? = nil) {
        let resolvedFailMode = failMode ?? guardStatus.failMode
        do {
            guardStatus = try guardInstaller.install(failMode: resolvedFailMode)
            syncTriggerWatcherState()
            setGuardActionMessage(
                "已开启本机拦截（仅覆盖 App / CLI 普通会话，原有其他 Hook 已保留并自动备份）",
                isError: false
            )
        } catch {
            setGuardActionMessage("安装失败：\(error.localizedDescription)", isError: true)
        }
    }

    func uninstallQuotaGuard() {
        do {
            guardStatus = try guardInstaller.uninstall()
            syncTriggerWatcherState()
            setGuardActionMessage("已卸载本机拦截（仅移除本工具 Hook 条目）", isError: false)
        } catch {
            setGuardActionMessage("卸载失败：\(error.localizedDescription)", isError: true)
        }
    }

    func updateGuardFailMode(_ failMode: QuotaGuardFailMode) {
        do {
            guardStatus = try guardInstaller.updateFailMode(failMode)
            if guardStatus.hookInstalled {
                setGuardActionMessage("已切换断网/过期兜底为「\(failMode.title)」", isError: false)
            } else {
                setGuardActionMessage("已保存默认兜底模式「\(failMode.title)」（尚未开启本机拦截）", isError: false)
            }
        } catch {
            setGuardActionMessage("保存失败：\(error.localizedDescription)", isError: true)
        }
    }

    func refreshQuotaPolicyNow() {
        guard !isRefreshingPolicy else { return }
        if let err = currentValidationError() {
            setGuardActionMessage(err, isError: true)
            return
        }
        isRefreshingPolicy = true
        activePolicyRefreshTask?.cancel()
        activePolicyRefreshTask = Task { [weak self] in
            guard let self else { return }
            defer {
                self.isRefreshingPolicy = false
                self.activePolicyRefreshTask = nil
            }
            do {
                let policy = try await self.client.fetchQuotaPolicy(
                    from: self.config.trimmedEndpointURL,
                    deviceID: self.config.deviceID,
                    token: self.config.trimmedToken
                )
                guard !Task.isCancelled else { return }
                let prevSuggested = self.latestPolicy?.suggestedSyncIntervalSeconds
                if self.shouldAcceptIncomingPolicy(policy) {
                    do {
                        try self.policyStore.save(policy)
                    } catch {
                        self.setGuardActionMessage("保存策略缓存失败：\(error.localizedDescription)", isError: true)
                        return
                    }
                    self.latestPolicy = policy
                }
                self.guardStatus = self.guardInstaller.loadStatus()
                self.syncTriggerWatcherState()
                if prevSuggested != self.latestPolicy?.suggestedSyncIntervalSeconds {
                    self.restartScheduler()
                }
                let decisionLabel: String
                switch policy.decision {
                case "block": decisionLabel = "已达预算上限"
                case "warn": decisionLabel = "接近预算上限"
                case "disabled": decisionLabel = "全局总开关未启用"
                default: decisionLabel = "正常放行"
                }
                self.setGuardActionMessage("已刷新策略：\(decisionLabel)", isError: false)
            } catch is CancellationError {
                return
            } catch {
                self.setGuardActionMessage("刷新策略失败：\(error.localizedDescription)", isError: true)
            }
        }
    }

    func clearGuardActionMessage() {
        guardMessageClearTask?.cancel()
        guardMessageClearTask = nil
        guardActionMessage = nil
        guardActionIsError = false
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
        guard !isPushInFlight, activePushTask == nil else { return }
        activePushTask = Task<Bool, Never> { @MainActor [weak self] in
            guard let self else { return false }
            return await self.performPush(trigger: trigger, refreshLocal: refreshLocal)
        }
    }

    private func triggerDeferredStartupPushIfNeeded() {
        guard isStarted, config.enabled, canPush, !hasCompletedStartupPush, hasLocalSnapshot, !isPushInFlight else {
            return
        }
        if isEffectiveNetworkReachable {
            hasCompletedStartupPush = true
            launchPushTask(trigger: .startup, refreshLocal: false)
        } else {
            phase = .waitingForNetwork(lastError: preservedErrorFromCurrentPhase(), since: nowProvider())
        }
    }

    private var effectiveNormalIntervalSeconds: TimeInterval {
        let userSeconds = TimeInterval(config.effectiveIntervalMinutes * 60)
        let now = nowProvider()
        if let policy = latestPolicy,
           !policy.isExpired(at: now),
           let suggested = policy.suggestedSyncIntervalSeconds {
            return min(userSeconds, TimeInterval(max(15, suggested)))
        }
        return userSeconds
    }

    private func preservedErrorFromCurrentPhase() -> String? {
        switch phase {
        case .failed(let message, _, _):
            return message
        case .waitingForNetwork(let lastError, _):
            return lastError
        case .idle, .pushing, .succeeded:
            return nil
        }
    }

    private func handlePushFailure(
        message: String,
        isAuthError: Bool,
        failureKind: RemoteSyncFailureKind,
        trigger: RemoteSyncTrigger
    ) {
        if !isEffectiveNetworkReachable && trigger != .manual && trigger != .test {
            scheduleGeneration &+= 1
            scheduleTask?.cancel()
            scheduleTask = nil
            nextRetryAt = nil
            phase = .waitingForNetwork(lastError: message, since: nowProvider())
            return
        }

        lastFailureKind = failureKind
        consecutiveFailures += 1
        phase = .failed(
            message: message,
            at: nowProvider(),
            isAuthError: isAuthError
        )
        if trigger != .scheduled, isStarted, config.enabled, canPush {
            restartScheduler()
        }
    }

    private func restartScheduler() {
        scheduleGeneration &+= 1
        scheduleTask?.cancel()
        scheduleTask = nil
        nextRetryAt = nil
        guard isStarted, config.enabled, canPush else { return }

        if !isEffectiveNetworkReachable {
            if !isPushInFlight {
                if case .waitingForNetwork = phase {
                    // Preserve existing waiting state and timestamp
                } else {
                    phase = .waitingForNetwork(lastError: preservedErrorFromCurrentPhase(), since: nowProvider())
                }
            }
            return
        }

        let gen = scheduleGeneration
        scheduleTask = Task { [weak self] in
            defer {
                if let self, self.scheduleGeneration == gen {
                    self.nextRetryAt = nil
                }
            }
            while let self, !Task.isCancelled {
                guard self.scheduleGeneration == gen, self.isStarted, self.config.enabled, self.canPush else { break }
                let delay: TimeInterval
                if self.consecutiveFailures == 0 {
                    delay = self.effectiveNormalIntervalSeconds
                } else {
                    delay = RemoteSyncBackoff.delaySeconds(
                        intervalMinutes: self.config.effectiveIntervalMinutes,
                        consecutiveFailures: self.consecutiveFailures,
                        failureKind: self.lastFailureKind
                    )
                }
                self.nextRetryAt = self.nowProvider().addingTimeInterval(delay)
                try? await Task.sleep(for: .seconds(delay))
                guard !Task.isCancelled, self.scheduleGeneration == gen, self.isStarted, self.config.enabled, self.canPush else { break }
                self.nextRetryAt = nil
                if !self.isEffectiveNetworkReachable {
                    if !self.isPushInFlight {
                        self.phase = .waitingForNetwork(lastError: self.preservedErrorFromCurrentPhase(), since: self.nowProvider())
                    }
                    break
                }
                await self.performPush(trigger: .scheduled, refreshLocal: true)
            }
        }
    }

    private func handleNetworkChange(_ next: RemoteSyncNetworkSnapshot) {
        let previous = networkSnapshot
        let isInitialSnapshot = !hasReceivedInitialNetworkSnapshot
        hasReceivedInitialNetworkSnapshot = true
        initialNetworkFallbackTask?.cancel()
        initialNetworkFallbackTask = nil
        networkSnapshot = next

        guard isStarted, config.enabled, canPush else { return }

        if !isEffectiveNetworkReachable {
            recoveryTask?.cancel()
            recoveryTask = nil
            scheduleGeneration &+= 1
            scheduleTask?.cancel()
            scheduleTask = nil
            nextRetryAt = nil
            if !isPushInFlight {
                if case .waitingForNetwork = phase {
                    // Already waiting
                } else {
                    phase = .waitingForNetwork(lastError: preservedErrorFromCurrentPhase(), since: nowProvider())
                }
            }
            return
        }

        if previous?.isReachable == false {
            scheduleRecoveryPush(
                delay: networkRecoveryDebounce,
                resetTransientFailures: true,
                forceIfOverdue: true
            )
        } else if let previous, previous.isReachable, previous.fingerprint != next.fingerprint {
            scheduleRecoveryPush(
                delay: networkRecoveryDebounce,
                resetTransientFailures: true,
                forceIfOverdue: true
            )
        } else {
            if scheduleTask == nil {
                if case .waitingForNetwork = phase {
                    phase = .idle
                }
                restartScheduler()
            }
            if isInitialSnapshot {
                triggerDeferredStartupPushIfNeeded()
            }
        }
    }

    private func handleSystemWake() {
        guard isStarted, config.enabled, canPush else { return }
        scheduleRecoveryPush(
            delay: wakeRecoveryDelay,
            resetTransientFailures: true,
            forceIfOverdue: true
        )
    }

    private func scheduleRecoveryPush(
        delay: Duration,
        resetTransientFailures: Bool,
        forceIfOverdue: Bool
    ) {
        let eventAt = ContinuousClock.now
        recoveryTask?.cancel()
        recoveryTask = Task { [weak self] in
            if delay > .zero {
                try? await Task.sleep(for: delay)
            }
            guard !Task.isCancelled, let self else { return }
            guard self.isStarted, self.config.enabled, self.canPush, self.isEffectiveNetworkReachable else { return }

            let isWaiting: Bool
            if case .waitingForNetwork = self.phase {
                isWaiting = true
            } else {
                isWaiting = false
            }
            let isFailed: Bool
            if case .failed = self.phase {
                isFailed = true
            } else {
                isFailed = false
            }
            let needsStartup = !self.hasCompletedStartupPush && self.hasLocalSnapshot
            let isOverdue: Bool
            if forceIfOverdue {
                if let lastSuccessAt = self.lastSuccessAt {
                    isOverdue = self.nowProvider().timeIntervalSince(lastSuccessAt) >= self.effectiveNormalIntervalSeconds
                } else {
                    isOverdue = true
                }
            } else {
                isOverdue = false
            }

            let blockedByPermanentBackoff = self.lastFailureKind == .permanent
                && self.consecutiveFailures > 0
                && !isWaiting
            let shouldPushNow = !blockedByPermanentBackoff
                && (isWaiting || isFailed || self.consecutiveFailures > 0 || needsStartup || isOverdue)
            if shouldPushNow {
                if self.isPushInFlight,
                   let startedAt = self.activePushStartedAt,
                   startedAt < eventAt {
                    let staleTask = self.activePushTask
                    staleTask?.cancel()
                    _ = await staleTask?.value
                    let waitDeadline = ContinuousClock.now + .milliseconds(500)
                    while self.isPushInFlight && ContinuousClock.now < waitDeadline && !Task.isCancelled {
                        try? await Task.sleep(for: .milliseconds(10))
                    }
                    guard !Task.isCancelled, self.isStarted, self.config.enabled, self.canPush, self.isEffectiveNetworkReachable else {
                        return
                    }
                }
                if resetTransientFailures && self.lastFailureKind == .transient {
                    self.consecutiveFailures = 0
                }
                self.scheduleGeneration &+= 1
                self.scheduleTask?.cancel()
                self.scheduleTask = nil
                self.nextRetryAt = nil
                await self.client.resetConnections()
                guard !Task.isCancelled, self.isStarted, self.config.enabled, self.canPush, self.isEffectiveNetworkReachable else { return }
                if !self.isPushInFlight {
                    let trigger: RemoteSyncTrigger = self.hasCompletedStartupPush ? .scheduled : .startup
                    await self.performPush(trigger: trigger, refreshLocal: true)
                }
                if self.isStarted, self.config.enabled, self.canPush, self.isEffectiveNetworkReachable {
                    self.restartScheduler()
                }
            } else if self.scheduleTask == nil {
                self.restartScheduler()
            }
        }
    }

    private func syncTriggerWatcherState() {
        if isStarted, config.enabled, canPush, guardStatus.isActive {
            if triggerWatchTask == nil {
                startTriggerWatcher()
            }
        } else {
            triggerWatchTask?.cancel()
            triggerWatchTask = nil
        }
    }

    private func startTriggerWatcher() {
        triggerWatchTask?.cancel()
        let triggerURL = guardInstaller.paths.triggerFileURL
        triggerWatchTask = Task { [weak self] in
            let initialStamp = await Task.detached(priority: .utility) {
                Self.triggerFileStamp(at: triggerURL)
            }.value
            self?.lastHandledTriggerStamp = initialStamp
            while !Task.isCancelled {
                try? await Task.sleep(for: .seconds(5))
                guard !Task.isCancelled else { break }
                guard let self else { break }
                guard self.config.enabled,
                      self.canPush,
                      self.isEffectiveNetworkReachable,
                      self.guardStatus.isActive,
                      self.consecutiveFailures == 0,
                      !self.isPushInFlight else { continue }
                let stamp = await Task.detached(priority: .utility) {
                    Self.triggerFileStamp(at: triggerURL)
                }.value
                guard let stamp else { continue }
                if let prev = self.lastHandledTriggerStamp, stamp <= prev {
                    continue
                }
                let monotonicNow = ContinuousClock.now
                if let lastDone = self.lastPushCompletedAt, lastDone.duration(to: monotonicNow) < .seconds(10) {
                    continue
                }
                self.lastHandledTriggerStamp = stamp
                await self.performPush(trigger: .scheduled, refreshLocal: true)
            }
        }
    }

    nonisolated private static func triggerFileStamp(at url: URL) -> TriggerFileStamp? {
        var info = stat()
        let status = url.withUnsafeFileSystemRepresentation { path in
            path.map { lstat($0, &info) } ?? -1
        }
        guard status == 0, (info.st_mode & S_IFMT) == S_IFREG else {
            return nil
        }
        return TriggerFileStamp(
            seconds: info.st_mtimespec.tv_sec,
            nanoseconds: info.st_mtimespec.tv_nsec
        )
    }

    private func shouldAcceptIncomingPolicy(_ incoming: RemoteQuotaPolicy) -> Bool {
        guard let current = latestPolicy,
              let currentIssued = RemoteSyncDateFormatting.parseISO8601(current.issuedAt),
              let incomingIssued = RemoteSyncDateFormatting.parseISO8601(incoming.issuedAt) else {
            return true
        }
        return incomingIssued >= currentIssued
    }

    private func setGuardActionMessage(_ message: String, isError: Bool) {
        guardMessageClearTask?.cancel()
        guardActionIsError = isError
        guardActionMessage = message
        guardMessageClearTask = Task { [weak self] in
            try? await Task.sleep(for: .seconds(6))
            guard !Task.isCancelled, let self, self.guardActionMessage == message else { return }
            self.guardActionMessage = nil
            self.guardActionIsError = false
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
