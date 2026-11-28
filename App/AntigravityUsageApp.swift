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
    private var statusController: StatusItemController?

    func applicationDidFinishLaunching(_ notification: Notification) {
        statusController = StatusItemController(store: store, updater: updater)
        store.start()
        updater.start()
    }
}

@MainActor
@Observable
final class UsageStore {
    private let scanner = TranscriptScanner()
    private let accountReader = AppAccountReader()
    private var pollingTask: Task<Void, Never>?
    private var isPanelVisible = false
    private var pendingForceAccount = false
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

    func start() {
        guard pollingTask == nil else { return }
        pollingTask = Task { [weak self] in
            while let self, !Task.isCancelled {
                await self.refresh()
                // Keep live 5s polling while the popover is open; back off to 30s in the background.
                let interval: Duration = self.isPanelVisible ? .seconds(5) : .seconds(30)
                try? await Task.sleep(for: interval)
            }
        }
    }

    func setPanelVisible(_ visible: Bool) {
        let becameVisible = visible && !isPanelVisible
        isPanelVisible = visible
        if becameVisible {
            Task { await refresh() }
        }
    }

    func refresh(forceAccount: Bool = false) async {
        if isRefreshing {
            if forceAccount {
                pendingForceAccount = true
            }
            return
        }
        isRefreshing = true
        defer { isRefreshing = false }

        var nextForceAccount = forceAccount
        while true {
            let now = ContinuousClock.now
            let shouldRefreshAccount = nextForceAccount
                || ((isPanelVisible || appAccounts == nil)
                    && (lastAccountRefresh.map { $0.duration(to: now) >= .seconds(30) } ?? true))
            if shouldRefreshAccount {
                lastAccountRefresh = now
            }
            async let accounts = shouldRefreshAccount ? accountReader.currentAccounts() : nil
            if let next = await scanner.refresh() {
                let previousToday = snapshot?.reports[.today]?.overall.tokens.total
                snapshot = next
                snapshotTick += 1
                if let previousToday,
                   let today = next.reports[.today]?.overall.tokens.total,
                   today > previousToday {
                    usageIncreaseTick += 1
                }
                onSnapshotChange?()
            }
            if let accounts = await accounts {
                appAccounts = accounts
            }

            if pendingForceAccount {
                pendingForceAccount = false
                nextForceAccount = true
                continue
            }
            break
        }
        lastChecked = .now
    }
}
