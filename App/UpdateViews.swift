import SwiftUI

// MARK: - Main Panel Banner

struct UpdateBanner: View {
    let updater: AppUpdater

    @Environment(\.palette) private var palette

    var body: some View {
        let isFailed: Bool = {
            if case .failed = updater.phase { return true }
            return false
        }()
        let surface = isFailed ? palette.amber.opacity(0.14) : palette.accentSoft
        let border = isFailed ? palette.amber.opacity(0.45) : palette.accent.opacity(0.45)
        let shape = RoundedRectangle(cornerRadius: 10, style: .continuous)

        Group {
            switch updater.phase {
            case .available(let release):
                availableView(release)
            case .downloading(let release, let progress, let written, let total):
                downloadingView(release: release, progress: progress, written: written, total: total)
            case .verifying(let release):
                busyView(title: "正在校验 \(release.version.displayString)...", subtitle: "验证 SHA-256 校验值与代码签名")
            case .installing(let release):
                busyView(title: "正在安装 \(release.version.displayString)...", subtitle: "替换当前应用包")
            case .relaunching(let release):
                busyView(title: "正在重启应用...", subtitle: "即将切换到 \(release.version.displayString)")
            case .failed(let message, let release, let canRetry):
                failedView(message: message, release: release, canRetry: canRetry)
            case .idle, .checking, .upToDate:
                EmptyView()
            }
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 10)
        .background(surface, in: shape)
        .overlay(shape.strokeBorder(border, lineWidth: 1))
        .transition(.opacity.combined(with: .offset(y: -6)))
    }

    private func availableView(_ release: ReleaseInfo) -> some View {
        HStack(spacing: 10) {
            IconTile(symbol: "arrow.down.circle.fill", tint: palette.accent)
            VStack(alignment: .leading, spacing: 2) {
                HStack(spacing: 5) {
                    Text("发现新版本 \(release.version.displayString)")
                        .font(.system(size: 12.5, weight: .semibold))
                        .lineLimit(1)
                    Button("日志") { updater.openReleasePage() }
                        .buttonStyle(PanelLinkButtonStyle())
                        .help("在浏览器中查看更新说明")
                }
                Text(
                    updater.canInstallInPlace
                        ? "当前 v\(updater.currentVersionDisplay) · \(UpdateFormatting.byteSize(release.asset.size)) · 一键更新并重启"
                        : "需移入「应用程序」文件夹后方可一键更新"
                )
                .font(.system(size: 11))
                .foregroundStyle(palette.secondary)
                .monospacedDigit()
                .lineLimit(1)
            }
            Spacer(minLength: 4)
            if updater.canInstallInPlace {
                Button("立即更新") { updater.installAvailableUpdate() }
                    .buttonStyle(PanelAccentButtonStyle())
                    .help("立即下载并更新到 \(release.version.displayString)  ⌘U")
            } else {
                Button("下载页") { updater.openReleasePage() }
                    .buttonStyle(PanelLinkButtonStyle())
            }
            dismissButton
        }
    }

    private func downloadingView(release: ReleaseInfo, progress: Double?, written: Int64, total: Int64) -> some View {
        VStack(alignment: .leading, spacing: 7) {
            HStack(spacing: 8) {
                Text("正在下载 \(release.version.displayString)")
                    .font(.system(size: 12.5, weight: .medium))
                    .lineLimit(1)
                Spacer(minLength: 4)
                Text(UpdateFormatting.progressText(progress: progress, written: written, total: total))
                    .font(.system(size: 11))
                    .foregroundStyle(palette.muted)
                    .monospacedDigit()
                    .lineLimit(1)
                Button("取消") { updater.cancelUpdate() }
                    .buttonStyle(PanelTextButtonStyle())
            }
            UpdateProgressBar(progress: progress)
        }
    }

    private func busyView(title: String, subtitle: String) -> some View {
        HStack(spacing: 10) {
            ProgressView()
                .controlSize(.small)
                .frame(width: 20, height: 20)
            VStack(alignment: .leading, spacing: 2) {
                Text(title)
                    .font(.system(size: 12.5, weight: .medium))
                Text(subtitle)
                    .font(.system(size: 11))
                    .foregroundStyle(palette.muted)
            }
            Spacer(minLength: 0)
        }
    }

    private func failedView(message: String, release: ReleaseInfo?, canRetry: Bool) -> some View {
        HStack(alignment: .top, spacing: 10) {
            IconTile(symbol: "exclamationmark.triangle", tint: palette.amber)
            VStack(alignment: .leading, spacing: 4) {
                Text("更新失败")
                    .font(.system(size: 12.5, weight: .semibold))
                Text(message)
                    .font(.system(size: 11))
                    .foregroundStyle(palette.muted)
                    .fixedSize(horizontal: false, vertical: true)
                HStack(spacing: 10) {
                    if canRetry {
                        Button("重试") {
                            if release != nil {
                                updater.installAvailableUpdate()
                            } else {
                                updater.checkForUpdates(userInitiated: true)
                            }
                        }
                        .buttonStyle(PanelLinkButtonStyle())
                    }
                    Button("前往 GitHub 下载") { updater.openReleasePage() }
                        .buttonStyle(PanelLinkButtonStyle())
                }
            }
            Spacer(minLength: 4)
            dismissButton
        }
    }

    private var dismissButton: some View {
        Button {
            withAnimation(Motion.ease(0.24)) { updater.dismissBanner() }
        } label: {
            Image(systemName: "xmark")
                .font(.system(size: 10, weight: .semibold))
        }
        .buttonStyle(PanelIconButtonStyle(size: 24))
        .help("暂缓提醒，可随时从顶栏继续更新")
        .accessibilityLabel("暂缓更新提示")
    }
}

// MARK: - Settings Section

struct UpdateSettingsSection: View {
    let updater: AppUpdater

    @AppStorage(UpdateDefaults.autoCheck) private var autoCheck = true
    @Environment(\.palette) private var palette

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            Text("更新")
                .font(.system(size: 11.5))
                .foregroundStyle(palette.muted)
                .padding(.top, 14)
                .padding(.bottom, 6)
                .padding(.leading, 4)

            VStack(spacing: 0) {
                row {
                    VStack(alignment: .leading, spacing: 2) {
                        Text("自动检查更新")
                        Text("仅从 GitHub Releases 检查发布版本")
                            .font(.system(size: 11.5))
                            .foregroundStyle(palette.muted)
                    }
                    Spacer()
                    Toggle("自动检查更新", isOn: $autoCheck)
                        .labelsHidden()
                        .toggleStyle(.switch)
                        .controlSize(.mini)
                }

                PanelSeparator()

                statusRow
            }
            .panelCard(palette)

            if let reason = updater.ineligibilityReason, updater.hasPendingUpdate {
                Text(reason)
                    .font(.system(size: 11.5))
                    .foregroundStyle(palette.amber)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.top, 6)
                    .padding(.leading, 4)
            }
        }
    }

    @ViewBuilder
    private var statusRow: some View {
        switch updater.phase {
        case .idle:
            row {
                VStack(alignment: .leading, spacing: 2) {
                    Text("版本 v\(updater.currentVersionDisplay)")
                    Text(UpdateFormatting.lastCheckedText(updater.lastCheckedAt))
                        .font(.system(size: 11.5))
                        .foregroundStyle(palette.muted)
                }
                Spacer()
                Button("检查更新") { updater.checkForUpdates(userInitiated: true) }
                    .buttonStyle(PanelLinkButtonStyle())
            }

        case .checking:
            row {
                VStack(alignment: .leading, spacing: 2) {
                    Text("正在检查更新...")
                    Text("当前版本 v\(updater.currentVersionDisplay)")
                        .font(.system(size: 11.5))
                        .foregroundStyle(palette.muted)
                }
                Spacer()
                ProgressView().controlSize(.small)
            }

        case .upToDate:
            row {
                VStack(alignment: .leading, spacing: 2) {
                    HStack(spacing: 5) {
                        Circle().fill(palette.green).frame(width: 6, height: 6)
                        Text("已是最新版本")
                    }
                    Text("当前 v\(updater.currentVersionDisplay) · \(UpdateFormatting.lastCheckedText(updater.lastCheckedAt))")
                        .font(.system(size: 11.5))
                        .foregroundStyle(palette.muted)
                }
                Spacer()
                Button("检查更新") { updater.checkForUpdates(userInitiated: true) }
                    .buttonStyle(PanelLinkButtonStyle())
            }

        case .available(let release):
            VStack(alignment: .leading, spacing: 8) {
                HStack(spacing: 12) {
                    VStack(alignment: .leading, spacing: 2) {
                        HStack(spacing: 5) {
                            Circle().fill(palette.accent).frame(width: 6, height: 6)
                            Text("新版本 \(release.version.displayString)")
                                .fontWeight(.medium)
                        }
                        Text("当前 v\(updater.currentVersionDisplay) · \(UpdateFormatting.byteSize(release.asset.size))")
                            .font(.system(size: 11.5))
                            .foregroundStyle(palette.muted)
                            .monospacedDigit()
                    }
                    Spacer()
                    if updater.canInstallInPlace {
                        Button("立即更新") { updater.installAvailableUpdate() }
                            .buttonStyle(PanelAccentButtonStyle())
                    } else {
                        Button("前往下载") { updater.openReleasePage() }
                            .buttonStyle(PanelLinkButtonStyle())
                    }
                }
                HStack(spacing: 12) {
                    Button("查看更新日志") { updater.openReleasePage() }
                        .buttonStyle(PanelLinkButtonStyle())
                    Spacer()
                    Button("重新检查") { updater.checkForUpdates(userInitiated: true) }
                        .buttonStyle(PanelTextButtonStyle())
                }
            }
            .padding(.horizontal, 12)
            .padding(.vertical, 10)

        case .downloading(let release, let progress, let written, let total):
            VStack(alignment: .leading, spacing: 8) {
                HStack(spacing: 8) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text("正在下载 \(release.version.displayString)")
                        Text(UpdateFormatting.progressText(progress: progress, written: written, total: total))
                            .font(.system(size: 11.5))
                            .foregroundStyle(palette.muted)
                            .monospacedDigit()
                    }
                    Spacer()
                    Button("取消") { updater.cancelUpdate() }
                        .buttonStyle(PanelTextButtonStyle())
                }
                UpdateProgressBar(progress: progress)
            }
            .padding(.horizontal, 12)
            .padding(.vertical, 10)

        case .verifying(let release):
            row {
                VStack(alignment: .leading, spacing: 2) {
                    Text("正在校验 \(release.version.displayString)...")
                    Text("验证 SHA-256 校验值与签名")
                        .font(.system(size: 11.5))
                        .foregroundStyle(palette.muted)
                }
                Spacer()
                ProgressView().controlSize(.small)
            }

        case .installing(let release):
            row {
                VStack(alignment: .leading, spacing: 2) {
                    Text("正在安装 \(release.version.displayString)...")
                    Text("即将替换当前应用并自动重启")
                        .font(.system(size: 11.5))
                        .foregroundStyle(palette.muted)
                }
                Spacer()
                ProgressView().controlSize(.small)
            }

        case .relaunching(let release):
            row {
                VStack(alignment: .leading, spacing: 2) {
                    Text("正在重启应用...")
                    Text("即将启动 \(release.version.displayString)")
                        .font(.system(size: 11.5))
                        .foregroundStyle(palette.muted)
                }
                Spacer()
                ProgressView().controlSize(.small)
            }

        case .failed(let message, let release, let canRetry):
            VStack(alignment: .leading, spacing: 6) {
                HStack(alignment: .top, spacing: 10) {
                    VStack(alignment: .leading, spacing: 3) {
                        Text("更新失败")
                            .foregroundStyle(palette.red)
                        Text(message)
                            .font(.system(size: 11.5))
                            .foregroundStyle(palette.muted)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    Spacer()
                    if canRetry {
                        Button("重试") {
                            if release != nil {
                                updater.installAvailableUpdate()
                            } else {
                                updater.checkForUpdates(userInitiated: true)
                            }
                        }
                        .buttonStyle(PanelLinkButtonStyle())
                    }
                }
                Button("前往 GitHub Releases") { updater.openReleasePage() }
                    .buttonStyle(PanelLinkButtonStyle())
            }
            .padding(.horizontal, 12)
            .padding(.vertical, 10)
        }
    }

    private func row<Content: View>(@ViewBuilder _ content: () -> Content) -> some View {
        HStack(spacing: 12) { content() }
            .padding(.horizontal, 12)
            .padding(.vertical, 9)
            .frame(minHeight: 42)
    }
}

// MARK: - Progress Bar & Formatting

private struct UpdateProgressBar: View {
    let progress: Double?

    @Environment(\.palette) private var palette

    var body: some View {
        GeometryReader { geometry in
            ZStack(alignment: .leading) {
                Capsule().fill(palette.separator)
                if let progress {
                    Capsule()
                        .fill(palette.accent)
                        .frame(width: max(4, geometry.size.width * min(max(progress, 0), 1)))
                        .animation(.easeOut(duration: 0.15), value: progress)
                } else {
                    Capsule()
                        .fill(palette.accent.opacity(0.65))
                        .frame(width: geometry.size.width * 0.35)
                }
            }
        }
        .frame(height: 4)
        .accessibilityLabel("更新下载进度")
    }
}

private enum UpdateFormatting {
    static func byteSize(_ bytes: Int64) -> String {
        guard bytes > 0 else { return "—" }
        return ByteCountFormatter.string(fromByteCount: bytes, countStyle: .file)
    }

    static func progressText(progress: Double?, written: Int64, total: Int64) -> String {
        let writtenText = ByteCountFormatter.string(fromByteCount: max(0, written), countStyle: .file)
        if let progress, total > 0 {
            let percent = Int((min(max(progress, 0), 1) * 100).rounded())
            let totalText = ByteCountFormatter.string(fromByteCount: total, countStyle: .file)
            return "\(percent)% · \(writtenText) / \(totalText)"
        }
        return writtenText
    }

    static func lastCheckedText(_ date: Date?) -> String {
        guard let date else { return "尚未检查更新" }
        let seconds = max(0, Int(Date().timeIntervalSince(date)))
        if seconds < 60 { return "刚刚检查" }
        if seconds < 3600 { return "\(seconds / 60) 分钟前检查" }
        if seconds < 86_400 { return "\(seconds / 3600) 小时前检查" }
        return "\(seconds / 86_400) 天前检查"
    }
}
