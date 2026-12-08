import AppKit
import SwiftUI

struct RemoteSyncSettingsSection: View {
    private enum Field: Hashable {
        case endpoint
        case token
        case member
        case device
        case importInput
    }

    let remoteSync: RemoteSyncManager
    let accounts: [AppAccountIdentity]?
    let isSettingsVisible: Bool

    @State private var draftEndpointURL: String
    @State private var draftToken: String
    @State private var draftMemberName: String
    @State private var draftDeviceLabel: String
    @State private var revealToken = false
    @State private var showImportBox = false
    @State private var importInputText = ""
    @State private var importFeedback: (isError: Bool, message: String)?
    @State private var importFeedbackTask: Task<Void, Never>?
    @State private var copiedJSON = false
    @State private var copiedImportURI = false
    @State private var copiedDeviceID = false
    @State private var copiedJSONTask: Task<Void, Never>?
    @State private var copiedImportURITask: Task<Void, Never>?
    @State private var copiedDeviceIDTask: Task<Void, Never>?
    @FocusState private var focusedField: Field?
    @Environment(\.palette) private var palette

    init(remoteSync: RemoteSyncManager, accounts: [AppAccountIdentity]?, isSettingsVisible: Bool = true) {
        self.remoteSync = remoteSync
        self.accounts = accounts
        self.isSettingsVisible = isSettingsVisible
        _draftEndpointURL = State(initialValue: remoteSync.config.endpointURL)
        _draftToken = State(initialValue: remoteSync.config.token)
        _draftMemberName = State(initialValue: remoteSync.config.memberDisplayName)
        _draftDeviceLabel = State(initialValue: remoteSync.config.deviceLabel)
    }

    private var enabledBinding: Binding<Bool> {
        Binding(
            get: { remoteSync.config.enabled },
            set: { value in
                commitDrafts()
                remoteSync.updateConfig { $0.enabled = value }
            }
        )
    }

    private var intervalBinding: Binding<RemoteSyncInterval> {
        Binding(
            get: { RemoteSyncInterval(rawValue: remoteSync.config.effectiveIntervalMinutes) ?? .fiveMinutes },
            set: { value in
                commitDrafts()
                remoteSync.updateConfig { $0.intervalMinutes = value.rawValue }
            }
        )
    }

    private var draftURLValidation: RemoteSyncURLValidationResult {
        RemoteSyncURLValidator.validate(draftEndpointURL)
    }

    private var draftTokenError: String? {
        RemoteSyncTokenValidator.validate(draftToken)
    }

    private var draftIsPlainHTTPWithToken: Bool {
        let trimmedToken = draftToken.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmedToken.isEmpty,
              case .valid(let url) = draftURLValidation else {
            return false
        }
        return url.scheme?.lowercased() == "http"
    }

    private var draftCanPush: Bool {
        draftURLValidation.url != nil && draftTokenError == nil
    }

    private var hasPendingDraftChanges: Bool {
        draftEndpointURL != remoteSync.config.endpointURL
            || draftToken != remoteSync.config.token
            || draftMemberName != remoteSync.config.memberDisplayName
            || draftDeviceLabel != remoteSync.config.deviceLabel
    }

    private var accountPlaceholder: String {
        accounts?.first?.name ?? remoteSync.config.cachedAccounts.first?.name ?? "可选，如 小明"
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 8) {
                Text("远程推送")
                    .font(.system(size: 11.5))
                    .foregroundStyle(palette.muted)
                Spacer()
                if hasPendingDraftChanges {
                    Button("保存修改") {
                        focusedField = nil
                        commitDrafts()
                    }
                    .buttonStyle(PanelLinkButtonStyle())
                }
                Button("一键导入") {
                    importFromClipboardOrPrompt()
                }
                .buttonStyle(PanelLinkButtonStyle())
                .help("自动识别剪贴板中的 agy-sync:// 链接、JSON 或 CLI 命令；若无有效内容则展开粘贴框")
            }
            .padding(.top, 14)
            .padding(.bottom, 6)
            .padding(.horizontal, 4)

            if let pending = remoteSync.pendingExternalImport {
                externalImportConfirmationCard(pending)
                    .padding(.bottom, 8)
            } else if let extError = remoteSync.pendingExternalImportError {
                HStack(spacing: 8) {
                    Text("导入链接无效：\(extError)")
                        .font(.system(size: 11.5))
                        .foregroundStyle(palette.red)
                        .fixedSize(horizontal: false, vertical: true)
                    Spacer()
                    Button("知道了") {
                        remoteSync.clearPendingExternalImport()
                    }
                    .buttonStyle(PanelTextButtonStyle())
                }
                .padding(.horizontal, 12)
                .padding(.vertical, 9)
                .panelCard(palette)
                .padding(.bottom, 8)
            }

            if showImportBox {
                inlineImportBox
                    .padding(.bottom, 8)
            }

            if let feedback = importFeedback {
                HStack(spacing: 6) {
                    Circle()
                        .fill(feedback.isError ? palette.red : palette.green)
                        .frame(width: 6, height: 6)
                    Text(feedback.message)
                        .font(.system(size: 11.5))
                        .foregroundStyle(feedback.isError ? palette.red : palette.green)
                        .fixedSize(horizontal: false, vertical: true)
                }
                .padding(.horizontal, 4)
                .padding(.bottom, 6)
            }

            VStack(spacing: 0) {
                row {
                    VStack(alignment: .leading, spacing: 2) {
                        Text("定时推送到服务器")
                        Text("定期上报本机用量、账号与机器信息")
                            .font(.system(size: 11.5))
                            .foregroundStyle(palette.muted)
                    }
                    Spacer()
                    Toggle("定时推送到服务器", isOn: enabledBinding)
                        .labelsHidden()
                        .toggleStyle(.switch)
                        .controlSize(.mini)
                }

                PanelSeparator()

                VStack(alignment: .leading, spacing: 6) {
                    HStack(spacing: 6) {
                        Text("服务器地址")
                            .font(.system(size: 12))
                            .foregroundStyle(palette.secondary)
                        Spacer()
                        urlBadge
                    }
                    TextField("https://panel.example.com/api/v1/usage/push", text: $draftEndpointURL)
                        .textFieldStyle(.plain)
                        .autocorrectionDisabled()
                        .focused($focusedField, equals: .endpoint)
                        .onSubmit { commitDrafts() }
                        .font(.system(size: 12, design: .monospaced))
                        .padding(.horizontal, 8)
                        .padding(.vertical, 6)
                        .background(palette.segmentTrack, in: RoundedRectangle(cornerRadius: 6, style: .continuous))
                        .overlay(
                            RoundedRectangle(cornerRadius: 6, style: .continuous)
                                .strokeBorder(urlBorderColor, lineWidth: 0.75)
                        )
                    if let error = draftURLValidation.errorMessage {
                        Text(error)
                            .font(.system(size: 11))
                            .foregroundStyle(palette.red)
                    }
                }
                .padding(.horizontal, 12)
                .padding(.vertical, 10)

                PanelSeparator()

                VStack(alignment: .leading, spacing: 6) {
                    HStack(spacing: 8) {
                        Text("鉴权 Token（可选）")
                            .font(.system(size: 12))
                            .foregroundStyle(palette.secondary)
                        Spacer()
                        if !draftToken.isEmpty {
                            Button(revealToken ? "隐藏" : "显示") {
                                revealToken.toggle()
                            }
                            .buttonStyle(PanelTextButtonStyle())
                            Button("清空") {
                                draftToken = ""
                                commitDrafts()
                            }
                            .buttonStyle(PanelTextButtonStyle())
                        }
                    }
                    Group {
                        if revealToken {
                            TextField("留空则不发送 Authorization 头", text: $draftToken)
                        } else {
                            SecureField("留空则不发送 Authorization 头", text: $draftToken)
                        }
                    }
                    .textFieldStyle(.plain)
                    .autocorrectionDisabled()
                    .focused($focusedField, equals: .token)
                    .onSubmit { commitDrafts() }
                    .font(.system(size: 12, design: .monospaced))
                    .padding(.horizontal, 8)
                    .padding(.vertical, 6)
                    .background(palette.segmentTrack, in: RoundedRectangle(cornerRadius: 6, style: .continuous))
                    .overlay(
                        RoundedRectangle(cornerRadius: 6, style: .continuous)
                            .strokeBorder(tokenBorderColor, lineWidth: 0.75)
                    )
                    if let tokenError = draftTokenError {
                        Text(tokenError)
                            .font(.system(size: 11))
                            .foregroundStyle(palette.red)
                            .fixedSize(horizontal: false, vertical: true)
                    } else if draftIsPlainHTTPWithToken {
                        Text("当前为 HTTP 明文传输，建议仅在局域网或 Tailscale 内携带 Token")
                            .font(.system(size: 11))
                            .foregroundStyle(palette.amber)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
                .padding(.horizontal, 12)
                .padding(.vertical, 10)

                PanelSeparator()

                HStack(spacing: 8) {
                    labeledField(
                        title: "成员备注",
                        placeholder: accountPlaceholder,
                        text: $draftMemberName,
                        field: .member
                    )
                    labeledField(
                        title: "设备备注",
                        placeholder: remoteSync.hostname,
                        text: $draftDeviceLabel,
                        field: .device
                    )
                }
                .padding(.horizontal, 12)
                .padding(.vertical, 10)

                PanelSeparator()

                row {
                    Text("推送周期")
                    Spacer()
                    PanelSegmented(
                        items: RemoteSyncInterval.allCases.map { (value: $0, title: $0.shortTitle) },
                        selection: intervalBinding,
                        compact: true
                    )
                    .fixedSize()
                }

                PanelSeparator()

                statusAndActionsRow
            }
            .panelCard(palette)

            if let configError = remoteSync.lastSaveError ?? remoteSync.lastLoadError {
                Text(configError)
                    .font(.system(size: 11.5))
                    .foregroundStyle(palette.red)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.top, 6)
                    .padding(.leading, 4)
            }

            if isSettingsVisible {
                TimelineView(.periodic(from: .now, by: 30)) { context in
                    quotaGuardSection(now: context.date)
                }
            } else {
                quotaGuardSection(now: .now)
            }
        }
        .onChange(of: focusedField) { previous, current in
            if previous != nil, previous != current {
                commitDrafts()
            }
        }
        .onChange(of: remoteSync.config) { _, _ in
            syncDraftsFromConfig()
        }
        .onChange(of: isSettingsVisible) { _, visible in
            if visible {
                syncDraftsFromConfig()
                remoteSync.reloadGuardStatus()
            } else {
                revealToken = false
                showImportBox = false
                focusedField = nil
                commitDrafts()
            }
        }
        .onDisappear {
            revealToken = false
            commitDrafts()
        }
    }

    @ViewBuilder
    private var urlBadge: some View {
        switch draftURLValidation {
        case .empty:
            Text("POST JSON")
                .font(.system(size: 10.5))
                .foregroundStyle(palette.faint)
        case .valid(let url):
            let isHTTPS = url.scheme?.lowercased() == "https"
            Text(isHTTPS ? "HTTPS" : "HTTP")
                .font(.system(size: 10.5, weight: .medium))
                .foregroundStyle(isHTTPS ? palette.green : palette.amber)
        case .invalid:
            Text("格式无效")
                .font(.system(size: 10.5, weight: .medium))
                .foregroundStyle(palette.red)
        }
    }

    private var urlBorderColor: Color {
        if case .invalid = draftURLValidation {
            return palette.red.opacity(0.75)
        }
        return palette.line
    }

    private var tokenBorderColor: Color {
        if draftTokenError != nil {
            return palette.red.opacity(0.75)
        }
        return palette.line
    }

    private func labeledField(
        title: String,
        placeholder: String,
        text: Binding<String>,
        field: Field
    ) -> some View {
        VStack(alignment: .leading, spacing: 5) {
            Text(title)
                .font(.system(size: 11.5))
                .foregroundStyle(palette.secondary)
            TextField(placeholder, text: text)
                .textFieldStyle(.plain)
                .focused($focusedField, equals: field)
                .onSubmit { commitDrafts() }
                .font(.system(size: 12))
                .padding(.horizontal, 8)
                .padding(.vertical, 5)
                .background(palette.segmentTrack, in: RoundedRectangle(cornerRadius: 6, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: 6, style: .continuous)
                        .strokeBorder(palette.line, lineWidth: 0.75)
                )
        }
        .frame(maxWidth: .infinity)
    }

    private var statusAndActionsRow: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(alignment: .top, spacing: 10) {
                if isSettingsVisible {
                    TimelineView(.periodic(from: .now, by: remoteSync.isInRetryOrOfflineState ? 5 : 30)) { context in
                        statusSummary(now: context.date)
                    }
                } else {
                    statusSummary(now: .now)
                }
                Spacer(minLength: 6)
                Button(remoteSync.isPushing ? "推送中…" : "立即推送") {
                    focusedField = nil
                    commitDrafts()
                    remoteSync.pushNow(trigger: .manual)
                }
                .buttonStyle(PanelAccentButtonStyle())
                .disabled(!draftCanPush || remoteSync.isPushing)
                .opacity(!draftCanPush || remoteSync.isPushing ? 0.45 : 1)
                .help("立刻向已填写的服务器推送一次当前用量快照")
            }

            HStack(spacing: 10) {
                Button(copiedImportURI ? "已复制链接" : "复制导入链接") {
                    copyImportURI()
                }
                .buttonStyle(PanelLinkButtonStyle())
                .disabled(!draftCanPush)
                .opacity(draftCanPush ? 1 : 0.45)
                .help("复制 agy-sync:// 一键导入链接，可分享给同组其他设备（不含本机 device_id）")

                Button(copiedJSON ? "已复制 Payload" : "Payload 示例") {
                    copyPayloadExample()
                }
                .buttonStyle(PanelTextButtonStyle())
                .help("将当前本机生成的完整 JSON 请求体复制到剪贴板，方便调试服务端")

                Spacer()

                Button(copiedDeviceID ? "已复制设备 ID" : "设备 \(String(remoteSync.config.deviceID.prefix(8)))") {
                    copyDeviceID()
                }
                .buttonStyle(PanelTextButtonStyle())
                .help("点击复制完整 device_id：\(remoteSync.config.deviceID)")
            }
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 10)
    }

    @ViewBuilder
    private func statusSummary(now: Date) -> some View {
        switch remoteSync.phase {
        case .idle:
            VStack(alignment: .leading, spacing: 2) {
                HStack(spacing: 5) {
                    Circle()
                        .fill(remoteSync.config.enabled && draftCanPush ? palette.accent : palette.faint)
                        .frame(width: 6, height: 6)
                    Text(remoteSync.config.enabled ? (draftCanPush ? "等待定时推送" : "请填写服务器地址") : "定时推送未开启")
                }
                .font(.system(size: 12))
                if let lastSuccess = remoteSync.lastSuccessAt {
                    Text("上次成功：\(relativeTime(lastSuccess, now: now))")
                        .font(.system(size: 11))
                        .foregroundStyle(palette.muted)
                } else {
                    Text("填写地址后可随时点击「立即推送」测试")
                        .font(.system(size: 11))
                        .foregroundStyle(palette.faint)
                }
            }

        case .pushing:
            HStack(spacing: 6) {
                ProgressView().controlSize(.small)
                Text("正在推送用量快照…")
                    .font(.system(size: 12))
                    .foregroundStyle(palette.secondary)
            }

        case .succeeded(let at, let statusCode):
            VStack(alignment: .leading, spacing: 2) {
                HStack(spacing: 5) {
                    Circle().fill(palette.green).frame(width: 6, height: 6)
                    Text("同步成功")
                }
                .font(.system(size: 12))
                Text("\(relativeTime(at, now: now)) · HTTP \(statusCode)")
                    .font(.system(size: 11))
                    .foregroundStyle(palette.muted)
                    .monospacedDigit()
            }

        case .waitingForNetwork(let lastError, _):
            VStack(alignment: .leading, spacing: 2) {
                HStack(spacing: 5) {
                    Circle().fill(palette.amber).frame(width: 6, height: 6)
                    Text("等待网络连接")
                        .foregroundStyle(palette.amber)
                }
                .font(.system(size: 12))
                if let lastSuccess = remoteSync.lastSuccessAt {
                    Text("上次成功：\(relativeTime(lastSuccess, now: now)) · 网络恢复后自动重试")
                        .font(.system(size: 11))
                        .foregroundStyle(palette.muted)
                        .fixedSize(horizontal: false, vertical: true)
                } else if let lastError, !lastError.isEmpty {
                    Text("网络恢复后将自动重连（\(lastError)）")
                        .font(.system(size: 11))
                        .foregroundStyle(palette.muted)
                        .fixedSize(horizontal: false, vertical: true)
                } else {
                    Text("网络恢复后将自动重连")
                        .font(.system(size: 11))
                        .foregroundStyle(palette.muted)
                }
            }

        case .failed(let message, let at, let isAuthError):
            VStack(alignment: .leading, spacing: 2) {
                HStack(spacing: 5) {
                    Circle().fill(palette.red).frame(width: 6, height: 6)
                    Text("同步失败 · \(relativeTime(at, now: now))")
                        .foregroundStyle(palette.red)
                }
                .font(.system(size: 12))
                Text(message)
                    .font(.system(size: 11))
                    .foregroundStyle(palette.muted)
                    .fixedSize(horizontal: false, vertical: true)
                if remoteSync.config.enabled && draftCanPush, let nextRetry = remoteSync.nextRetryAt {
                    let waitText = retryCountdownText(until: nextRetry, now: now)
                    Text(isAuthError ? "请检查 Token · \(waitText)自动重试" : "\(waitText)自动重试（已连续失败 \(remoteSync.consecutiveFailures) 次）")
                        .font(.system(size: 10.5))
                        .foregroundStyle(palette.faint)
                        .monospacedDigit()
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
        }
    }

    private func row<Content: View>(@ViewBuilder _ content: () -> Content) -> some View {
        HStack(spacing: 12) { content() }
            .padding(.horizontal, 12)
            .padding(.vertical, 9)
            .frame(minHeight: 42)
    }

    private func syncDraftsFromConfig() {
        draftEndpointURL = remoteSync.config.endpointURL
        draftToken = remoteSync.config.token
        draftMemberName = remoteSync.config.memberDisplayName
        draftDeviceLabel = remoteSync.config.deviceLabel
    }

    private func commitDrafts() {
        guard hasPendingDraftChanges else { return }
        let endpoint = draftEndpointURL
        let token = draftToken
        let member = draftMemberName
        let device = draftDeviceLabel
        remoteSync.updateConfig {
            $0.endpointURL = endpoint
            $0.token = token
            $0.memberDisplayName = member
            $0.deviceLabel = device
        }
    }

    private func externalImportConfirmationCard(_ pending: RemoteSyncImportConfig) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            VStack(alignment: .leading, spacing: 3) {
                Text(pending.panelName.map { "收到「\($0)」导入请求" } ?? "收到远程推送导入请求")
                    .font(.system(size: 12.5, weight: .semibold))
                Text(importSummaryText(pending))
                    .font(.system(size: 11.5))
                    .foregroundStyle(palette.muted)
                    .fixedSize(horizontal: false, vertical: true)
            }
            HStack(spacing: 8) {
                Button("确认导入并推送") {
                    focusedField = nil
                    remoteSync.applyImport(pending, triggerPush: true)
                    syncDraftsFromConfig()
                    showTransientFeedback(isError: false, message: "已导入 \(pending.endpointHostSummary) 并开始推送")
                }
                .buttonStyle(PanelAccentButtonStyle())

                Button("取消") {
                    remoteSync.clearPendingExternalImport()
                }
                .buttonStyle(PanelTextButtonStyle())
                Spacer()
            }
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 10)
        .panelCard(palette)
        .overlay(
            RoundedRectangle(cornerRadius: 10, style: .continuous)
                .strokeBorder(palette.accent.opacity(0.45), lineWidth: 1)
        )
    }

    private var inlineImportBox: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                Text("粘贴导入配置")
                    .font(.system(size: 12, weight: .medium))
                    .foregroundStyle(palette.secondary)
                Spacer()
                Button("关闭") {
                    showImportBox = false
                    focusedField = nil
                }
                .buttonStyle(PanelTextButtonStyle())
            }
            TextField("agy-sync://v1?... 或 JSON / CLI 命令", text: $importInputText)
                .textFieldStyle(.plain)
                .autocorrectionDisabled()
                .focused($focusedField, equals: .importInput)
                .onSubmit { applyManualImportText() }
                .font(.system(size: 11.5, design: .monospaced))
                .padding(.horizontal, 8)
                .padding(.vertical, 6)
                .background(palette.segmentTrack, in: RoundedRectangle(cornerRadius: 6, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: 6, style: .continuous)
                        .strokeBorder(palette.line, lineWidth: 0.75)
                )
            HStack(spacing: 8) {
                Text("支持面板导出的 agy-sync:// 链接、JSON 或 agy-usage sync 命令")
                    .font(.system(size: 10.5))
                    .foregroundStyle(palette.faint)
                    .fixedSize(horizontal: false, vertical: true)
                Spacer()
                Button("导入并推送") {
                    applyManualImportText()
                }
                .buttonStyle(PanelAccentButtonStyle())
                .disabled(importInputText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
            }
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 10)
        .panelCard(palette)
    }

    private func importSummaryText(_ imported: RemoteSyncImportConfig) -> String {
        let intervalText = imported.intervalMinutes.map { "每 \($0) 分钟" } ?? "保持原周期"
        let tokenText = imported.token.isEmpty ? "无 Token" : "含鉴权 Token"
        return "\(imported.endpointHostSummary) · \(intervalText) · \(tokenText)"
    }

    private func importFromClipboardOrPrompt() {
        focusedField = nil
        if let raw = NSPasteboard.general.string(forType: .string),
           let parsed = try? RemoteSyncImportParser.parse(raw) {
            remoteSync.stageExternalImport(parsed)
            showImportBox = false
            importInputText = ""
            showTransientFeedback(isError: false, message: "已识别剪贴板中的 \(parsed.endpointHostSummary) 配置，请确认后导入")
            return
        }
        withAnimation(Motion.ease(0.22)) {
            showImportBox = true
        }
        focusedField = .importInput
        showTransientFeedback(isError: false, message: "剪贴板未检测到导入链接，请在下方粘贴后点击「导入并推送」")
    }

    private func applyManualImportText() {
        do {
            let parsed = try RemoteSyncImportParser.parse(importInputText)
            focusedField = nil
            remoteSync.applyImport(parsed, triggerPush: true)
            syncDraftsFromConfig()
            showImportBox = false
            importInputText = ""
            showTransientFeedback(isError: false, message: "已导入 \(parsed.endpointHostSummary)，正在推送验证…")
        } catch {
            showTransientFeedback(isError: true, message: error.localizedDescription)
        }
    }

    private func showTransientFeedback(isError: Bool, message: String) {
        importFeedbackTask?.cancel()
        importFeedback = (isError: isError, message: message)
        importFeedbackTask = Task {
            try? await Task.sleep(for: .seconds(5))
            guard !Task.isCancelled else { return }
            importFeedback = nil
        }
    }

    private func copyImportURI() {
        commitDrafts()
        guard let uri = remoteSync.config.exportImportURI() else { return }
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(uri, forType: .string)
        copiedImportURI = true
        copiedImportURITask?.cancel()
        copiedImportURITask = Task {
            try? await Task.sleep(for: .seconds(2))
            guard !Task.isCancelled else { return }
            copiedImportURI = false
        }
    }

    private func copyPayloadExample() {
        commitDrafts()
        copiedJSONTask?.cancel()
        copiedJSONTask = Task {
            guard let json = await remoteSync.makePreviewPayloadJSON() else { return }
            NSPasteboard.general.clearContents()
            NSPasteboard.general.setString(json, forType: .string)
            copiedJSON = true
            try? await Task.sleep(for: .seconds(2))
            guard !Task.isCancelled else { return }
            copiedJSON = false
        }
    }

    private func copyDeviceID() {
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(remoteSync.config.deviceID, forType: .string)
        copiedDeviceID = true
        copiedDeviceIDTask?.cancel()
        copiedDeviceIDTask = Task {
            try? await Task.sleep(for: .seconds(2))
            guard !Task.isCancelled else { return }
            copiedDeviceID = false
        }
    }

    private func quotaGuardSection(now: Date) -> some View {
        let status = remoteSync.guardStatus
        let policy = remoteSync.latestPolicy
        return VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 6) {
                Text("本机超额拦截（普通会话）")
                    .font(.system(size: 11.5))
                    .foregroundStyle(palette.muted)
                Spacer()
                Text(status.isActive ? "已启用" : (status.hookInstalled ? "已安装" : "未安装"))
                    .font(.system(size: 10.5, weight: .medium))
                    .foregroundStyle(status.isActive ? palette.green : palette.muted)
            }
            .padding(.top, 14)
            .padding(.bottom, 6)
            .padding(.horizontal, 4)

            VStack(alignment: .leading, spacing: 0) {
                VStack(alignment: .leading, spacing: 6) {
                    HStack(spacing: 8) {
                        Circle()
                            .fill(guardStatusDotColor(now: now))
                            .frame(width: 7, height: 7)
                        Text(guardHeadline(now: now))
                            .font(.system(size: 12, weight: .medium))
                            .foregroundStyle(palette.foreground)
                        Spacer()
                        if status.isActive {
                            Button("卸载本机拦截") {
                                remoteSync.uninstallQuotaGuard()
                            }
                            .buttonStyle(PanelTextButtonStyle())
                        } else {
                            if status.hookInstalled {
                                Button("卸载本机拦截") {
                                    remoteSync.uninstallQuotaGuard()
                                }
                                .buttonStyle(PanelTextButtonStyle())
                            }
                            Button("开启本机拦截") {
                                commitDrafts()
                                remoteSync.installQuotaGuard()
                            }
                            .buttonStyle(PanelAccentButtonStyle())
                        }
                    }

                    Text("通过全局 Hook 在 App / CLI 普通会话请求前执行（不含子代理），仅作本机自律护栏，与 Google 原生配额独立。")
                        .font(.system(size: 11))
                        .foregroundStyle(palette.muted)
                        .fixedSize(horizontal: false, vertical: true)

                    if let policy {
                        let ratioPct = Int((policy.highestRatio * 100).rounded())
                        let decisionLabel: String = {
                            if !policy.guardEnabled || policy.decision == "disabled" {
                                return "全局开关未开"
                            }
                            switch policy.decision {
                            case "block": return "已达上限"
                            case "warn": return "接近上限"
                            default: return "正常放行"
                            }
                        }()
                        let isExpired = policy.isExpired(at: now)
                        Text(
                            "面板策略：\(decisionLabel)"
                            + " · 最高水位 \(ratioPct)%"
                            + (isExpired ? " · 缓存已过期" : "")
                        )
                        .font(.system(size: 11))
                        .foregroundStyle(
                            (policy.guardEnabled && policy.decision == "block")
                                ? palette.red
                                : ((policy.guardEnabled && policy.decision == "warn") || isExpired ? palette.amber : palette.secondary)
                        )
                        .monospacedDigit()
                        .fixedSize(horizontal: false, vertical: true)
                    } else {
                        Text("尚未收到面板策略缓存，点击「立即刷新策略」或推送一次即可同步。")
                            .font(.system(size: 11))
                            .foregroundStyle(palette.faint)
                            .fixedSize(horizontal: false, vertical: true)
                    }

                    if let loopWarn = status.runtimeState?.loopWarning {
                        Text("⚠ \(loopWarn.message)（10s 内拦截 \(loopWarn.count10s) 次）")
                            .font(.system(size: 11))
                            .foregroundStyle(palette.red)
                            .fixedSize(horizontal: false, vertical: true)
                    } else if let staleWarn = status.runtimeState?.staleWarning {
                        Text("提示：\(staleWarn)")
                            .font(.system(size: 11))
                            .foregroundStyle(palette.amber)
                            .fixedSize(horizontal: false, vertical: true)
                    }

                    if let hooksErr = status.hooksError {
                        Text(hooksErr)
                            .font(.system(size: 11))
                            .foregroundStyle(palette.red)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    if let cfgErr = status.configError {
                        Text(cfgErr)
                            .font(.system(size: 11))
                            .foregroundStyle(palette.red)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
                .padding(.horizontal, 12)
                .padding(.vertical, 10)

                PanelSeparator()

                row {
                    Text(status.hookInstalled ? "断网/过期兜底" : "兜底预设（未安装）")
                        .font(.system(size: 12))
                    Spacer()
                    PanelSegmented(
                        items: QuotaGuardFailMode.allCases.map { (value: $0, title: $0.title) },
                        selection: Binding(
                            get: { remoteSync.guardStatus.failMode },
                            set: { remoteSync.updateGuardFailMode($0) }
                        ),
                        compact: true
                    )
                    .fixedSize()
                }

                PanelSeparator()

                HStack(spacing: 10) {
                    Button(remoteSync.isRefreshingPolicy ? "刷新中…" : "立即刷新策略") {
                        commitDrafts()
                        remoteSync.refreshQuotaPolicyNow()
                    }
                    .buttonStyle(PanelLinkButtonStyle())
                    .disabled(!draftCanPush || remoteSync.isRefreshingPolicy)
                    .opacity(!draftCanPush || remoteSync.isRefreshingPolicy ? 0.45 : 1)

                    Spacer()

                    if let lastBlockAt = status.runtimeState?.lastBlockAt {
                        let blockLabel = RemoteSyncDateFormatting.parseISO8601(lastBlockAt)
                            .map { relativeTime($0, now: now) } ?? lastBlockAt
                        Text("最近拦截：\(blockLabel)")
                            .font(.system(size: 10.5))
                            .foregroundStyle(palette.faint)
                            .lineLimit(1)
                    }
                }
                .padding(.horizontal, 12)
                .padding(.vertical, 9)
            }
            .panelCard(palette)

            if let msg = remoteSync.guardActionMessage {
                Text(msg)
                    .font(.system(size: 11))
                    .foregroundStyle(remoteSync.guardActionIsError ? palette.red : palette.green)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.top, 6)
                    .padding(.leading, 4)
            }
        }
    }

    private func guardStatusDotColor(now: Date) -> Color {
        let status = remoteSync.guardStatus
        let policy = remoteSync.latestPolicy
        if !status.isActive {
            return palette.faint
        }
        if status.runtimeState?.loopWarning != nil
            || (status.failMode == .closed && (policy == nil || policy?.isExpired(at: now) == true))
            || (policy?.guardEnabled == true && policy?.decision == "block") {
            return palette.red
        }
        if (policy?.guardEnabled == true && policy?.decision == "warn")
            || status.runtimeState?.staleWarning != nil
            || policy?.isExpired(at: now) == true {
            return palette.amber
        }
        return palette.green
    }

    private func guardHeadline(now: Date) -> String {
        let status = remoteSync.guardStatus
        let policy = remoteSync.latestPolicy
        if !status.isActive {
            return status.hookInstalled ? "Hook 已注册（本地暂未启用）" : "本机拦截未安装"
        }
        if status.failMode == .closed && (policy == nil || policy?.isExpired(at: now) == true) {
            return "Fail-Closed：策略缺失或过期拦截中"
        }
        if let policy, policy.guardEnabled {
            switch policy.decision {
            case "block": return "已触发本机熔断"
            case "warn": return "接近自定义预算上限"
            case "disabled": return "本机 Hook 已就绪（全局开关未开）"
            default: return "本机拦截守护中"
            }
        }
        return "本机 Hook 已就绪（等待面板规则）"
    }

    private func relativeTime(_ date: Date, now: Date) -> String {
        let seconds = max(0, Int(now.timeIntervalSince(date)))
        if seconds < 10 { return "刚刚" }
        if seconds < 60 { return "\(seconds) 秒前" }
        if seconds < 3600 { return "\(seconds / 60) 分钟前" }
        if seconds < 86_400 { return "\(seconds / 3600) 小时前" }
        return "\(seconds / 86_400) 天前"
    }

    private func retryCountdownText(until target: Date, now: Date) -> String {
        let seconds = Int(ceil(target.timeIntervalSince(now)))
        if seconds <= 5 { return "即将" }
        if seconds < 60 { return "约 \(seconds) 秒后" }
        if seconds < 3600 { return "约 \(max(1, (seconds + 30) / 60)) 分钟后" }
        return "约 \(max(1, seconds / 3600)) 小时后"
    }
}
