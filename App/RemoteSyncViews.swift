import AppKit
import SwiftUI

struct RemoteSyncSettingsSection: View {
    private enum Field: Hashable {
        case endpoint
        case token
        case member
        case device
    }

    let remoteSync: RemoteSyncManager
    let accounts: [AppAccountIdentity]?
    let isSettingsVisible: Bool

    @State private var draftEndpointURL: String
    @State private var draftToken: String
    @State private var draftMemberName: String
    @State private var draftDeviceLabel: String
    @State private var revealToken = false
    @State private var copiedJSON = false
    @State private var copiedDeviceID = false
    @State private var copiedJSONTask: Task<Void, Never>?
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
            HStack {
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
            }
            .padding(.top, 14)
            .padding(.bottom, 6)
            .padding(.horizontal, 4)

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
        }
        .onChange(of: focusedField) { previous, current in
            if previous != nil, previous != current {
                commitDrafts()
            }
        }
        .onChange(of: isSettingsVisible) { _, visible in
            if visible {
                syncDraftsFromConfig()
            } else {
                revealToken = false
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
                    TimelineView(.periodic(from: .now, by: 30)) { context in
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
                Button(copiedJSON ? "已复制 Payload" : "复制 Payload 示例") {
                    copyPayloadExample()
                }
                .buttonStyle(PanelLinkButtonStyle())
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

        case .failed(let message, let at, _):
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

    private func relativeTime(_ date: Date, now: Date) -> String {
        let seconds = max(0, Int(now.timeIntervalSince(date)))
        if seconds < 10 { return "刚刚" }
        if seconds < 60 { return "\(seconds) 秒前" }
        if seconds < 3600 { return "\(seconds / 60) 分钟前" }
        if seconds < 86_400 { return "\(seconds / 3600) 小时前" }
        return "\(seconds / 86_400) 天前"
    }
}
