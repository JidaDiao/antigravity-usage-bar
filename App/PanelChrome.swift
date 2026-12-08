import AppKit
import ServiceManagement
import SwiftUI

// MARK: - Header

struct PanelHeader: View {
    let store: UsageStore
    let updater: AppUpdater
    @Bindable var state: PanelState

    @Environment(\.palette) private var palette

    var body: some View {
        HStack(spacing: 8) {
            Image(nsImage: GaugeIcon.image(needleAngle: 0))
                .renderingMode(.template)
                .resizable()
                .frame(width: 15, height: 15)
                .foregroundStyle(palette.accent)
                .frame(width: 22, height: 22)
                .background(palette.accentSoft, in: RoundedRectangle(cornerRadius: 6, style: .continuous))
            Text("Antigravity")
                .font(.system(size: 14, weight: .semibold))
            Text("用量")
                .font(.system(size: 14))
                .foregroundStyle(palette.muted)
            Spacer(minLength: 4)
            if let release = updater.availableRelease, !updater.shouldShowBanner {
                Button {
                    updater.triggerPrimaryUpdateAction()
                } label: {
                    HStack(spacing: 4) {
                        Image(systemName: "arrow.up.circle.fill")
                            .font(.system(size: 10.5, weight: .semibold))
                        Text(release.version.displayString)
                            .font(.system(size: 11, weight: .semibold))
                            .monospacedDigit()
                            .lineLimit(1)
                    }
                    .foregroundStyle(palette.accent)
                    .padding(.horizontal, 8)
                    .frame(height: 22)
                    .background(palette.accentSoft, in: Capsule())
                    .overlay(Capsule().strokeBorder(palette.accent.opacity(0.45), lineWidth: 1))
                }
                .buttonStyle(.plain)
                .help("立即更新到 \(release.version.displayString)  ⌘U")
                .accessibilityLabel("立即更新到 \(release.version.displayString)")
            }
            Button {
                state.setAccount(!state.showAccount)
            } label: {
                AvatarView(accounts: store.appAccounts, highlighted: state.showAccount)
            }
            .buttonStyle(.plain)
            .help(accountHelp)
            .accessibilityLabel("登录账号")

            Button {
                state.refreshSpin += 1
                Task { await store.refresh(forceAccount: true) }
            } label: {
                Image(systemName: "arrow.clockwise")
                    .font(.system(size: 12.5, weight: .medium))
                    .rotationEffect(.degrees(Double(state.refreshSpin) * 360))
                    .animation(Motion.ease(0.8), value: state.refreshSpin)
            }
            .buttonStyle(PanelIconButtonStyle())
            .help("刷新用量和账号  ⌘R")
            .accessibilityLabel("刷新用量和账号")
        }
        .padding(.leading, 16)
        .padding(.trailing, 10)
        .frame(height: UsagePanel.headerHeight)
    }

    private var accountHelp: String {
        guard let accounts = store.appAccounts else { return "正在读取账号" }
        guard let first = accounts.first else { return "当前账号不可用" }
        return "\(first.name) · \(first.email)"
    }
}

struct AvatarView: View {
    let accounts: [AppAccountIdentity]?
    let highlighted: Bool

    @Environment(\.palette) private var palette

    var body: some View {
        ZStack {
            Circle().fill(palette.accentSoft)
            if let name = accounts?.first?.name {
                Text(Self.initials(name))
                    .font(.system(size: 10, weight: .semibold))
                    .foregroundStyle(palette.accent)
            } else {
                Image(systemName: "person.fill")
                    .font(.system(size: 10))
                    .foregroundStyle(palette.accent)
            }
        }
        .frame(width: 24, height: 24)
        .overlay(
            Circle().strokeBorder(palette.accent.opacity(highlighted ? 1 : 0.35), lineWidth: highlighted ? 1.5 : 0.5)
        )
        .frame(width: 28, height: 28)
        .contentShape(Rectangle())
    }

    static func initials(_ name: String) -> String {
        let words = name.split(whereSeparator: \.isWhitespace)
        if words.count >= 2 {
            return words.prefix(2).compactMap { $0.first.map { String($0).uppercased() } }.joined()
        }
        return String(name.prefix(2)).uppercased()
    }
}

struct AccountPopover: View {
    let accounts: [AppAccountIdentity]?

    @Environment(\.palette) private var palette

    private var signedIn: Bool { !(accounts?.isEmpty ?? true) }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            if let accounts, !accounts.isEmpty {
                ForEach(accounts, id: \.self) { account in
                    VStack(alignment: .leading, spacing: 2) {
                        Text(account.name)
                            .font(.system(size: 13, weight: .semibold))
                        Text(account.email)
                            .font(.system(size: 12))
                            .foregroundStyle(palette.muted)
                            .textSelection(.enabled)
                    }
                    .padding(.bottom, 8)
                }
            } else {
                Text(accounts == nil ? "正在读取账号" : "当前账号不可用")
                    .font(.system(size: 12))
                    .foregroundStyle(palette.muted)
                    .padding(.bottom, 8)
            }
            PanelSeparator()
                .padding(.bottom, 6)
            statusLine(
                "登录状态",
                on: signedIn,
                text: accounts == nil ? "读取中" : signedIn ? "已登录" : "未检测到运行中的 App"
            )
            Text("App 与 CLI 共用同一登录账号")
                .font(.system(size: 11))
                .foregroundStyle(palette.faint)
                .padding(.top, 2)
        }
        .padding(12)
        .frame(width: 236, alignment: .leading)
        .panelCard(palette)
        .shadow(color: .black.opacity(palette.shadowOpacity * 0.6), radius: 14, y: 8)
    }

    private func statusLine(_ label: String, on: Bool, text: String) -> some View {
        HStack {
            Text(label).foregroundStyle(palette.secondary)
            Spacer()
            HStack(spacing: 5) {
                Circle().fill(on ? palette.green : palette.faint).frame(width: 6, height: 6)
                Text(text)
            }
            .foregroundStyle(palette.muted)
        }
        .font(.system(size: 12))
        .padding(.vertical, 3)
    }
}

// MARK: - Footer

struct PanelFooter: View {
    let store: UsageStore
    let updater: AppUpdater
    @Bindable var state: PanelState

    @Environment(\.palette) private var palette

    var body: some View {
        let failing = (store.snapshot?.readFailures ?? 0) > 0
        HStack(spacing: 7) {
            LiveDot(tick: store.snapshotTick, color: failing ? palette.amber : palette.green)
            Group {
                if state.isPresented {
                    TimelineView(.periodic(from: .now, by: 1)) { context in
                        Text(statusText(now: context.date, failing: failing))
                            .monospacedDigit()
                    }
                } else {
                    Text(statusText(now: .now, failing: failing))
                        .monospacedDigit()
                }
            }
            .font(.system(size: 12))
            .foregroundStyle(palette.faint)
            .lineLimit(1)
            Spacer(minLength: 8)
            Button {
                state.setSettings(true)
            } label: {
                HStack(spacing: 4) {
                    if updater.hasPendingUpdate {
                        Circle()
                            .fill(palette.accent)
                            .frame(width: 5, height: 5)
                            .accessibilityHidden(true)
                    }
                    Text("设置")
                }
            }
            .buttonStyle(PanelTextButtonStyle())
            .help(updater.hasPendingUpdate ? "设置（有新版本可用）  ⌘," : "设置  ⌘,")
            Button("退出") { NSApplication.shared.terminate(nil) }
                .buttonStyle(PanelTextButtonStyle())
                .help("退出  ⌘Q")
        }
        .padding(.leading, 16)
        .padding(.trailing, 8)
        .frame(height: UsagePanel.footerHeight)
        .overlay(alignment: .top) { PanelSeparator() }
    }

    private func statusText(now: Date, failing: Bool) -> String {
        guard store.snapshot != nil else { return "正在读取本机记录" }
        if failing { return "部分日志读取失败，将自动重试" }
        guard let checked = store.lastChecked else { return "实时" }
        let seconds = max(0, Int(now.timeIntervalSince(checked)))
        if seconds < 3 { return "实时 · 刚刚更新" }
        if seconds < 60 { return "实时 · \(seconds) 秒前更新" }
        return "实时 · \(seconds / 60) 分钟前更新"
    }
}

/// Green status dot that ripples once whenever a new snapshot lands.
struct LiveDot: View {
    let tick: Int
    let color: Color

    var body: some View {
        Circle()
            .fill(color)
            .frame(width: 6, height: 6)
            .background {
                Circle()
                    .fill(color)
                    .phaseAnimator([false, true], trigger: tick) { content, expanded in
                        content
                            .scaleEffect(expanded ? 3.2 : 1)
                            .opacity(expanded ? 0 : 0.7)
                    } animation: { expanded in
                        expanded ? .easeOut(duration: 0.9) : nil
                    }
            }
            .accessibilityHidden(true)
    }
}

// MARK: - Settings

struct SettingsPane: View {
    @Bindable var state: PanelState
    let accounts: [AppAccountIdentity]?
    let updater: AppUpdater
    let remoteSync: RemoteSyncManager

    @AppStorage(PanelDefaults.compactNumbers) private var compactNumbers = true
    @AppStorage(PanelDefaults.showTodayInMenuBar) private var showToday = true
    @State private var loginStatus = SMAppService.Status.notRegistered
    @State private var loginError: String?
    @Environment(\.palette) private var palette

    var body: some View {
        VStack(spacing: 0) {
            HStack {
                Button {
                    state.setSettings(false)
                } label: {
                    HStack(spacing: 3) {
                        Image(systemName: "chevron.left")
                            .font(.system(size: 12, weight: .semibold))
                            .foregroundStyle(palette.muted)
                        Text("设置")
                            .font(.system(size: 14, weight: .semibold))
                    }
                    .padding(.vertical, 4)
                    .padding(.leading, 4)
                    .padding(.trailing, 8)
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .modifier(HoverHighlight(cornerRadius: 7))
                .help("返回  Esc")
                Spacer()
            }
            .padding(.horizontal, 10)
            .frame(height: UsagePanel.headerHeight)

            ScrollViewReader { proxy in
                ScrollView {
                    VStack(alignment: .leading, spacing: 0) {
                    groupTitle("通用", first: true)
                    VStack(spacing: 0) {
                        row {
                            Text("登录时启动")
                            Spacer()
                            Toggle("登录时启动", isOn: Binding(
                                get: { loginStatus == .enabled || loginStatus == .requiresApproval },
                                // Wrap in a closure: passing a @MainActor method reference directly
                                // triggers a Swift 6.1.2 (Xcode 16.4) IRGen crash.
                                set: { setLoginItem($0) }
                            ))
                            .labelsHidden()
                            .toggleStyle(.switch)
                            .controlSize(.mini)
                            .disabled(loginStatus == .notFound)
                        }
                        PanelSeparator()
                        row {
                            VStack(alignment: .leading, spacing: 2) {
                                Text("菜单栏显示今日用量")
                                Text("有新用量时，图标指针会摆动一下")
                                    .font(.system(size: 11.5))
                                    .foregroundStyle(palette.muted)
                            }
                            Spacer()
                            Toggle("菜单栏显示今日用量", isOn: $showToday)
                                .labelsHidden()
                                .toggleStyle(.switch)
                                .controlSize(.mini)
                        }
                        PanelSeparator()
                        row {
                            Text("数字格式")
                            Spacer()
                            PanelSegmented(
                                items: [(value: true, title: "K / M"), (value: false, title: "精确")],
                                selection: $compactNumbers,
                                compact: true
                            )
                            .fixedSize()
                        }
                    }
                    .panelCard(palette)

                    if loginStatus == .requiresApproval {
                        Button("在系统设置中允许登录时启动") {
                            SMAppService.openSystemSettingsLoginItems()
                        }
                        .buttonStyle(PanelLinkButtonStyle())
                        .padding(.top, 4)
                        .padding(.leading, 4)
                    }
                    if let loginError {
                        Text(loginError)
                            .font(.system(size: 11.5))
                            .foregroundStyle(palette.red)
                            .fixedSize(horizontal: false, vertical: true)
                            .padding(.top, 6)
                            .padding(.leading, 4)
                    }

                    groupTitle("账号")
                    VStack(spacing: 0) {
                        row {
                            if let first = accounts?.first {
                                VStack(alignment: .leading, spacing: 2) {
                                    Text(first.name)
                                    Text(first.email)
                                        .font(.system(size: 11.5))
                                        .foregroundStyle(palette.muted)
                                        .textSelection(.enabled)
                                    Text("App 与 CLI 共用此账号")
                                        .font(.system(size: 11))
                                        .foregroundStyle(palette.faint)
                                }
                            } else {
                                VStack(alignment: .leading, spacing: 2) {
                                    Text("Antigravity 账号")
                                    Text("App 与 CLI 共用同一账号，需运行 App 读取")
                                        .font(.system(size: 11))
                                        .foregroundStyle(palette.faint)
                                }
                            }
                            Spacer()
                            status(
                                on: !(accounts?.isEmpty ?? true),
                                text: accounts == nil ? "读取中" : (accounts?.isEmpty ?? true) ? "当前账号不可用" : "已登录"
                            )
                        }
                    }
                    .panelCard(palette)

                    groupTitle("数据")
                    VStack(spacing: 0) {
                        row {
                            Text("刷新频率")
                            Spacer()
                            Text("打开时 5 秒 · 后台 30 秒")
                                .font(.system(size: 12))
                                .foregroundStyle(palette.muted)
                        }
                        PanelSeparator()
                        row {
                            Text("日志目录")
                            Spacer()
                            Button("在访达中显示", action: revealLogs)
                                .buttonStyle(PanelLinkButtonStyle())
                        }
                    }
                    .panelCard(palette)

                    RemoteSyncSettingsSection(
                        remoteSync: remoteSync,
                        accounts: accounts,
                        isSettingsVisible: state.isPresented && state.showSettings
                    )
                    .id("remote-sync")

                    UpdateSettingsSection(updater: updater)

                    Button {
                        NSApplication.shared.terminate(nil)
                    } label: {
                        Text("退出 Antigravity Usage Bar")
                            .foregroundStyle(palette.red)
                            .frame(maxWidth: .infinity)
                            .padding(.vertical, 10)
                            .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .modifier(HoverHighlight(cornerRadius: 10))
                    .panelCard(palette)
                    .padding(.top, 14)

                    Text("版本 \(Self.version) · \(remoteSync.config.enabled ? "已开启远程定时推送" : "用量数据只在本机读取")")
                        .font(.system(size: 11))
                        .foregroundStyle(palette.faint)
                        .frame(maxWidth: .infinity)
                        .padding(.top, 12)
                    }
                    .padding(.horizontal, 12)
                    .padding(.bottom, 12)
                }
                .scrollIndicators(.automatic)
                .onChange(of: state.remoteSyncFocusTick) { _, _ in
                    withAnimation(Motion.ease(0.28)) {
                        proxy.scrollTo("remote-sync", anchor: .top)
                    }
                }
            }
        }
        .onAppear(perform: updateLoginStatus)
        .onChange(of: state.showSettings) { _, visible in
            if visible { updateLoginStatus() }
        }
        .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in
            updateLoginStatus()
        }
    }

    private func groupTitle(_ text: String, first: Bool = false) -> some View {
        Text(text)
            .font(.system(size: 11.5))
            .foregroundStyle(palette.muted)
            .padding(.top, first ? 2 : 14)
            .padding(.bottom, 6)
            .padding(.leading, 4)
    }

    private func row<Content: View>(@ViewBuilder _ content: () -> Content) -> some View {
        HStack(spacing: 12) { content() }
            .padding(.horizontal, 12)
            .padding(.vertical, 9)
            .frame(minHeight: 42)
    }

    private func status(on: Bool, text: String) -> some View {
        HStack(spacing: 5) {
            Circle().fill(on ? palette.green : palette.faint).frame(width: 6, height: 6)
            Text(text)
        }
        .font(.system(size: 12))
        .foregroundStyle(palette.muted)
    }

    private func revealLogs() {
        let gemini = FileManager.default.homeDirectoryForCurrentUser.appending(path: ".gemini")
        let brain = gemini.appending(path: "antigravity/brain", directoryHint: .isDirectory)
        let target = FileManager.default.fileExists(atPath: brain.path) ? brain : gemini
        NSWorkspace.shared.open(target)
    }

    private func updateLoginStatus() {
        loginStatus = SMAppService.mainApp.status
    }

    private func setLoginItem(_ enabled: Bool) {
        loginError = nil
        do {
            if enabled {
                try SMAppService.mainApp.register()
            } else {
                try SMAppService.mainApp.unregister()
            }
        } catch {
            loginError = "登录项更新失败。\(error.localizedDescription)"
        }
        updateLoginStatus()
    }

    private static var version: String {
        Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "—"
    }
}
