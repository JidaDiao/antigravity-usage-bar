import AppKit
import Darwin
import Observation
import ServiceManagement

@main
enum AntigravityEntryPoint {
    @MainActor
    static func main() {
        // Installation opts in explicitly. Normal launches honor the user's login item setting.
        let arguments = Array(CommandLine.arguments.dropFirst())
        let register = arguments == ["--register-login-item"]
        guard register || arguments == ["--unregister-login-item"] else {
            let app = NSApplication.shared
            let delegate = UsageAppDelegate()
            app.delegate = delegate
            app.setActivationPolicy(.accessory)
            withExtendedLifetime(delegate) { app.run() }
            return
        }

        let service = SMAppService.mainApp
        do {
            if !register {
                if service.status == .enabled || service.status == .requiresApproval {
                    try service.unregister()
                }
                print("Login item disabled.")
                return
            }
            if service.status != .enabled && service.status != .requiresApproval {
                try service.register()
            }
        } catch {
            FileHandle.standardError.write(Data("Login item update failed: \(error.localizedDescription)\n".utf8))
            exit(EXIT_FAILURE)
        }

        switch service.status {
        case .enabled:
            print("Login item enabled.")
        case .requiresApproval:
            print("Login item registered and awaiting approval in System Settings.")
            exit(EX_CONFIG)
        default:
            FileHandle.standardError.write(Data("System did not enable the login item.\n".utf8))
            exit(EXIT_FAILURE)
        }
    }
}

@MainActor
final class UsageAppDelegate: NSObject, NSApplicationDelegate {
    let store = UsageStore()
    let updater = AppUpdater()
    let remoteSync = RemoteSyncManager()
    private var statusController: StatusItemController?
    private var pendingLaunchImportURL: URL?

    func applicationDidFinishLaunching(_ notification: Notification) {
        installEditMenu()
        remoteSync.refreshBeforePush = { [weak store] forceAccount in
            await store?.refresh(forceAccount: forceAccount)
        }
        remoteSync.usageProvider = { [weak store] now in
            await store?.currentRemoteUsage(now: now) ?? RemoteUsageData.empty(now: now)
        }
        store.remoteWindows = { [weak remoteSync] now in remoteSync?.cycleWindows(at: now) }
        remoteSync.onCycleChange = { [weak store] in store?.cycleDidChange() }
        store.onDataUpdate = { [weak remoteSync] snapshot, accounts in
            remoteSync?.updateObservedData(snapshot: snapshot, accounts: accounts)
        }
        statusController = StatusItemController(store: store, updater: updater, remoteSync: remoteSync)
        remoteSync.start()
        store.start()
        updater.start()

        if let pendingLaunchImportURL {
            self.pendingLaunchImportURL = nil
            handleIncomingURL(pendingLaunchImportURL)
        }
    }

    func application(_ application: NSApplication, open urls: [URL]) {
        guard let url = urls.first(where: { $0.scheme?.lowercased() == RemoteSyncImportParser.uriScheme }) else {
            return
        }
        if statusController == nil {
            pendingLaunchImportURL = url
            return
        }
        handleIncomingURL(url)
    }

    private func handleIncomingURL(_ url: URL) {
        remoteSync.receiveExternalImportURL(url)
        statusController?.openRemoteSyncSettings()
    }

    func applicationWillTerminate(_ notification: Notification) {
        remoteSync.stop()
    }

    /// Provides standard Cmd+C/V/X/A/Z responder routing for TextFields inside this `.accessory` app.
    private func installEditMenu() {
        let mainMenu = NSMenu()
        let appMenuItem = NSMenuItem()
        appMenuItem.submenu = NSMenu(title: "Antigravity Usage Bar")
        mainMenu.addItem(appMenuItem)

        let editMenuItem = NSMenuItem()
        let editMenu = NSMenu(title: "Edit")
        editMenu.addItem(withTitle: "Undo", action: Selector(("undo:")), keyEquivalent: "z")
        editMenu.addItem(withTitle: "Redo", action: Selector(("redo:")), keyEquivalent: "Z")
        editMenu.addItem(.separator())
        editMenu.addItem(withTitle: "Cut", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        editMenu.addItem(withTitle: "Copy", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        editMenu.addItem(withTitle: "Paste", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        editMenu.addItem(withTitle: "Select All", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        editMenuItem.submenu = editMenu
        mainMenu.addItem(editMenuItem)
        NSApplication.shared.mainMenu = mainMenu
    }
}

@MainActor
@Observable
final class UsageStore {
    private let scanner = TranscriptScanner()
    private let accountReader = AppAccountReader()
    private var pollingTask: Task<Void, Never>?
    private var activeRefreshTask: Task<Void, Never>?
    private var isPanelVisible = false
    private var pendingForceAccount = false
    private var pendingCycleRefresh = false
    private static let cycleKey = "localWeeklyCycleWindows"
    private var lastLocalWindows = UserDefaults.standard.data(forKey: UsageStore.cycleKey)
        .flatMap { try? JSONDecoder().decode(LocalCycleWindows.self, from: $0) }
    var remoteWindows: (@MainActor (Date) -> LocalCycleWindows?)?
    private var lastAccountRefresh: ContinuousClock.Instant?
    private(set) var snapshot: UsageSnapshot?
    private(set) var appAccounts: [AppAccountIdentity]?
    private(set) var isRefreshing = false
    /// Last time a refresh finished, whether or not anything changed.
    private(set) var lastChecked: Date?
    /// Increments whenever a new snapshot replaces the previous one.
    private(set) var snapshotTick = 0
    /// Increments when today's token total grows; drives the menu bar needle and hero flash.
    private(set) var usageIncreaseTick = 0
    var onSnapshotChange: (@MainActor () -> Void)?
    var onDataUpdate: (@MainActor (_ snapshot: UsageSnapshot?, _ accounts: [AppAccountIdentity]?) -> Void)?

    func start() {
        guard pollingTask == nil else { return }
        startPolling(immediateRefresh: true)
    }

    func cycleDidChange() {
        if isRefreshing {
            pendingCycleRefresh = true
        } else if isPanelVisible {
            Task { await refresh() }
        }
    }

    private func cycleWindows(at now: Date) -> LocalCycleWindows {
        if let remote = remoteWindows?(now) { return remote }
        let local = LocalCycleWindows(accounts: appAccounts ?? [], now: now, previous: lastLocalWindows)
        if local.hasWeekly, local != lastLocalWindows {
            // Retain first exhaustion across launches without saving names or email addresses.
            lastLocalWindows = local
            if let data = try? JSONEncoder().encode(local) {
                UserDefaults.standard.set(data, forKey: Self.cycleKey)
            }
        }
        return local
    }

    func setPanelVisible(_ visible: Bool) {
        guard visible != isPanelVisible else { return }
        isPanelVisible = visible
        if pollingTask != nil {
            pollingTask?.cancel()
            pollingTask = nil
            startPolling(immediateRefresh: visible)
        } else if visible {
            Task { await refresh() }
        }
    }

    private func startPolling(immediateRefresh: Bool) {
        pollingTask = Task { [weak self] in
            var shouldRefreshImmediately = immediateRefresh
            while !Task.isCancelled {
                let interval: Duration
                do {
                    guard let self else { break }
                    if shouldRefreshImmediately {
                        await self.refresh()
                    }
                    shouldRefreshImmediately = true
                    guard !Task.isCancelled else { break }
                    // Keep live 5s polling while the popover is open; back off to 30s in the background.
                    interval = self.isPanelVisible ? .seconds(5) : .seconds(30)
                }
                try? await Task.sleep(for: interval)
            }
        }
    }

    func currentRemoteUsage(now: Date = .now) async -> RemoteUsageData {
        await scanner.remoteUsage(now: now)
    }

    func refresh(forceAccount: Bool = false) async {
        if let activeRefreshTask {
            if forceAccount {
                pendingForceAccount = true
            }
            await activeRefreshTask.value
            return
        }
        let task = Task<Void, Never> { [weak self] in
            guard let self else { return }
            await self.runRefreshLoop(initialForceAccount: forceAccount)
        }
        activeRefreshTask = task
        await task.value
        activeRefreshTask = nil
    }

    private func runRefreshLoop(initialForceAccount: Bool) async {
        isRefreshing = true
        defer { isRefreshing = false }

        var nextForceAccount = initialForceAccount
        while true {
            let now = ContinuousClock.now
            let shouldRefreshAccount = nextForceAccount
                || ((isPanelVisible || appAccounts == nil)
                    && (lastAccountRefresh.map { $0.duration(to: now) >= .seconds(30) } ?? true))
            if shouldRefreshAccount {
                lastAccountRefresh = now
            }
            async let accounts = shouldRefreshAccount ? accountReader.currentAccounts() : nil
            var updatedSnapshot = false
            let scanTime = Date.now
            let windows = cycleWindows(at: scanTime)
            if let next = await scanner.refresh(now: scanTime, cycleWindows: windows) {
                let previousToday = snapshot?.reports[.today]?.overall.tokens.total
                snapshot = next
                snapshotTick += 1
                if let previousToday,
                   let today = next.reports[.today]?.overall.tokens.total,
                   today > previousToday {
                    usageIncreaseTick += 1
                }
                onSnapshotChange?()
                updatedSnapshot = true
            }
            var updatedAccounts = false
            if let accounts = await accounts {
                appAccounts = accounts
                pendingCycleRefresh = pendingCycleRefresh || windows != cycleWindows(at: .now)
                updatedAccounts = true
            }
            if updatedSnapshot || updatedAccounts {
                onDataUpdate?(updatedSnapshot ? snapshot : nil, updatedAccounts ? appAccounts : nil)
            }

            if pendingForceAccount || pendingCycleRefresh {
                nextForceAccount = pendingForceAccount
                pendingForceAccount = false
                pendingCycleRefresh = false
                continue
            }
            break
        }
        lastChecked = .now
    }
}
