import AppKit
import Darwin
import ServiceManagement
import SwiftUI

@main
enum AntigravityEntryPoint {
    @MainActor
    static func main() {
        // Installation opts in explicitly. Normal launches honor the user's login item setting.
        let arguments = Array(CommandLine.arguments.dropFirst())
        let register = arguments == ["--register-login-item"]
        guard register || arguments == ["--unregister-login-item"] else {
            AntigravityUsageApp.main()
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

struct AntigravityUsageApp: App {
    @NSApplicationDelegateAdaptor(UsageAppDelegate.self) private var delegate

    var body: some Scene {
        MenuBarExtra {
            UsagePanel(store: delegate.store)
                .preferredColorScheme(.dark)
        } label: {
            if let icon = NSImage(systemSymbolName: "gauge.medium", accessibilityDescription: "Antigravity Usage Bar") {
                Image(nsImage: template(icon))
                    .accessibilityLabel("Antigravity Usage Bar")
            }
        }
        .menuBarExtraStyle(.window)
    }

    private func template(_ image: NSImage) -> NSImage {
        image.isTemplate = true
        return image
    }
}

@MainActor
final class UsageAppDelegate: NSObject, NSApplicationDelegate {
    let store = UsageStore()

    func applicationDidFinishLaunching(_ notification: Notification) {
        store.start()
    }
}

@MainActor
@Observable
final class UsageStore {
    private let scanner = TranscriptScanner()
    private let accountReader = AppAccountReader()
    private var lastAccountRefresh: ContinuousClock.Instant?
    private(set) var snapshot: UsageSnapshot?
    private(set) var appAccounts: [AppAccountIdentity]?
    private(set) var isRefreshing = false

    func start() {
        Task {
            while !Task.isCancelled {
                await refresh()
                try? await Task.sleep(for: .seconds(5))
            }
        }
    }

    func refresh(forceAccount: Bool = false) async {
        guard !isRefreshing else { return }
        isRefreshing = true
        defer { isRefreshing = false }
        let now = ContinuousClock.now
        let refreshAccount = forceAccount || lastAccountRefresh.map { $0.duration(to: now) >= .seconds(30) } ?? true
        if refreshAccount { lastAccountRefresh = now }
        async let accounts = refreshAccount ? accountReader.currentAccounts() : nil
        if let next = await scanner.refresh() {
            snapshot = next
        }
        if let accounts = await accounts {
            appAccounts = accounts
        }
    }
}
