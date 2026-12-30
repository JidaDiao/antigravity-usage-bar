import AppKit
import SwiftUI

// MARK: - State shared with the status item controller

@MainActor
@Observable
final class PanelState {
    init(preferCycle: Bool = false) {
        range = preferCycle ? .cycle : .today
    }

    var isPresented = false
    /// Drives the one-time open choreography (count-up, bars, rows). Reset while the window is hidden.
    var appeared = false
    var openedAt = Date.distantPast
    var openCount = 0
    var range = UsageRange.today
    var showSettings = false
    var showAccount = false
    var maxCardHeight: CGFloat = 640
    var refreshSpin = 0
    var remoteSyncFocusTick = 0
    var cardFrame: CGRect = .zero

    func selectRange(_ next: UsageRange) {
        guard next != range else { return }
        withAnimation(Motion.ease(0.32)) { range = next }
    }

    func setSettings(_ visible: Bool) {
        withAnimation(Motion.ease(0.36)) {
            showSettings = visible
            if visible { showAccount = false }
        }
    }

    func setAccount(_ visible: Bool) {
        withAnimation(Motion.ease(0.22)) { showAccount = visible }
    }

    /// Returns true when Escape closed an in-panel layer instead of the whole panel.
    func handleEscape() -> Bool {
        if showAccount {
            setAccount(false)
            return true
        }
        if showSettings {
            setSettings(false)
            return true
        }
        return false
    }

    func resetAfterClose() {
        var transaction = Transaction()
        transaction.disablesAnimations = true
        withTransaction(transaction) {
            appeared = false
            showSettings = false
            showAccount = false
        }
    }
}

// MARK: - Root (window content)

struct PanelRoot: View {
    let store: UsageStore
    let updater: AppUpdater
    let remoteSync: RemoteSyncManager
    @Bindable var state: PanelState
    let cardWidth: CGFloat
    let sideMargin: CGFloat
    let topInset: CGFloat

    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    var body: some View {
        let palette = colorScheme == .dark ? PanelPalette.dark : PanelPalette.light
        let shape = RoundedRectangle(cornerRadius: 12, style: .continuous)
        let presented = state.isPresented

        UsagePanel(store: store, updater: updater, remoteSync: remoteSync, state: state)
            .frame(width: cardWidth)
            .background(palette.background)
            .clipShape(shape)
            .overlay(shape.strokeBorder(palette.windowStroke, lineWidth: 0.5))
            .onGeometryChange(for: CGRect.self) { $0.frame(in: .global) } action: { state.cardFrame = $0 }
            .shadow(color: .black.opacity(palette.shadowOpacity), radius: 22, y: 14)
            .shadow(color: .black.opacity(palette.shadowOpacity * 0.5), radius: 3, y: 1)
            .opacity(presented ? 1 : 0)
            .scaleEffect(presented || reduceMotion ? 1 : 0.975, anchor: .top)
            .offset(y: presented || reduceMotion ? 0 : -6)
            .animation(presented ? Motion.ease(0.28) : .easeIn(duration: 0.2), value: presented)
            .environment(\.palette, palette)
            .tint(palette.accent)
            .padding(.horizontal, sideMargin)
            .padding(.top, topInset)
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .top)
    }
}

// MARK: - Panel

struct UsagePanel: View {
    enum Breakdown: String, CaseIterable, Identifiable {
        case model = "模型"
        case task = "任务"
        case source = "来源"

        var id: Self { self }
    }

    static let headerHeight: CGFloat = 48
    static let footerHeight: CGFloat = 40

    let store: UsageStore
    let updater: AppUpdater
    let remoteSync: RemoteSyncManager
    @Bindable var state: PanelState

    @AppStorage(PanelDefaults.compactNumbers) private var compactNumbers = true
    @State private var breakdown = Breakdown.model
    @State private var tabEdge: CGFloat = 1
    @State private var expandedTasks: Set<String> = []
    @State private var expandedSubagents: Set<String> = []
    @State private var fullSteps: Set<String> = []
    @State private var showAllTasks = false
    @State private var scrubIndex: Int?
    @State private var contentHeight: CGFloat = 0
    @State private var pinnedBannerHeight: CGFloat = 0
    @Environment(\.palette) private var palette

    private let taskPreviewCount = 4
    private var report: UsageReport? { store.snapshot?.reports[state.range] }
    private var scrollHeight: CGFloat {
        let bannerOffset = updater.shouldShowBanner ? pinnedBannerHeight : 0
        let available = state.maxCardHeight - Self.headerHeight - Self.footerHeight - bannerOffset
        return min(max(contentHeight, 1), max(180, available))
    }

    var body: some View {
        let showSettings = state.showSettings
        mainPane
            .offset(x: showSettings ? -84 : 0)
            .opacity(showSettings ? 0 : 1)
            .allowsHitTesting(!showSettings)
            .overlay {
                SettingsPane(state: state, accounts: store.appAccounts, updater: updater, remoteSync: remoteSync)
                    .background(palette.background)
                    .offset(x: showSettings ? 0 : 400)
                    .allowsHitTesting(showSettings)
                    .disabled(!showSettings)
                    .accessibilityHidden(!showSettings)
            }
            .overlay(alignment: .topTrailing) { accountLayer }
            .foregroundStyle(palette.foreground)
            .font(.system(size: 13))
            .onChange(of: state.range) {
                scrubIndex = nil
                showAllTasks = false
                fullSteps.removeAll()
                if state.range == .cycle {
                    remoteSync.refreshCycleSummary()
                }
            }
            .onChange(of: report?.tasks.map(\.id) ?? []) { _, activeIDs in
                let active = Set(activeIDs)
                expandedTasks.formIntersection(active)
                let subagentIDs = Set(report?.tasks.flatMap { $0.subagents.map(\.id) } ?? [])
                expandedSubagents.formIntersection(subagentIDs)
                fullSteps.formIntersection(active.union(subagentIDs))
            }
    }

    private var mainPane: some View {
        VStack(spacing: 0) {
            PanelHeader(store: store, updater: updater, state: state)
            if updater.shouldShowBanner {
                UpdateBanner(updater: updater)
                    .padding(.horizontal, 12)
                    .padding(.bottom, 10)
                    .onGeometryChange(for: CGFloat.self) { $0.size.height } action: { height in
                        pinnedBannerHeight = height
                    }
                    .transition(.opacity.combined(with: .offset(y: -6)))
            }
            ScrollView {
                content
                    .onGeometryChange(for: CGFloat.self) { $0.size.height } action: { height in
                        if contentHeight == 0 || !state.isPresented {
                            contentHeight = height
                        } else {
                            withAnimation(Motion.ease(0.3)) { contentHeight = height }
                        }
                    }
            }
            .scrollIndicators(.automatic)
            .frame(height: scrollHeight)
            PanelFooter(store: store, updater: updater, state: state)
        }
        .animation(Motion.ease(0.24), value: updater.shouldShowBanner)
    }

    private var content: some View {
        VStack(alignment: .leading, spacing: 0) {
            let policy = remoteSync.latestPolicy
            let hasLoopWarning = remoteSync.guardStatus.runtimeState?.loopWarning != nil
            let hasFailClosedAlert = remoteSync.guardStatus.isActive
                && remoteSync.guardStatus.failMode == .closed
                && (policy == nil || policy?.isExpired(at: .now) == true)
            let hasPolicyAlert = policy?.guardEnabled == true
                && (policy?.decision == "block" || policy?.decision == "warn")

            if hasLoopWarning || hasFailClosedAlert || hasPolicyAlert {
                QuotaGuardBanner(remoteSync: remoteSync, policy: policy)
                    .padding(.bottom, 10)
            }

            PanelSegmented(
                items: UsageRange.allCases.map { (value: $0, title: $0.rawValue) },
                selection: Binding(get: { state.range }, set: { state.range = $0 })
            )

            if state.range == .cycle {
                CycleSummaryCard(
                    remoteSync: remoteSync,
                    now: store.lastChecked ?? .now,
                    onOpenRemoteSettings: {
                        state.setSettings(true)
                        state.remoteSyncFocusTick += 1
                    }
                )
                    .padding(.top, 10)
            }

            if let report {
                HeroCard(
                    overall: report.overall,
                    rangeLabel: Self.rangeLabel(state.range),
                    showHourDate: state.range == .last24Hours || state.range == .cycle,
                    chart: report.chart(range: state.range, now: .now),
                    scrubIndex: $scrubIndex,
                    compact: compactNumbers,
                    appeared: state.appeared,
                    openedAt: state.openedAt,
                    chartID: "\(state.range.rawValue)-\(state.openCount)",
                    flashTick: store.usageIncreaseTick,
                    onToggleFormat: { compactNumbers.toggle() }
                )
                .padding(.top, state.range == .cycle ? 14 : 10)

                HStack {
                    PanelSegmented(
                        items: Breakdown.allCases.map { (value: $0, title: $0.rawValue) },
                        selection: breakdownBinding,
                        compact: true
                    )
                    .fixedSize()
                    Spacer()
                    Text(countLabel(report))
                        .font(.system(size: 11.5))
                        .foregroundStyle(palette.faint)
                        .monospacedDigit()
                }
                .padding(.top, 14)
                .padding(.bottom, 8)
                .padding(.horizontal, 2)

                breakdownCard(report)
            } else {
                HStack(spacing: 8) {
                    ProgressView().controlSize(.small)
                    Text("正在读取本机记录").foregroundStyle(palette.muted)
                }
                .frame(maxWidth: .infinity, minHeight: 180)
            }
        }
        .padding(.horizontal, 12)
        .padding(.bottom, 12)
    }

    @ViewBuilder
    private var accountLayer: some View {
        if state.showAccount {
            ZStack(alignment: .topTrailing) {
                Color.clear
                    .contentShape(Rectangle())
                    .onTapGesture { state.setAccount(false) }
                AccountPopover(accounts: store.appAccounts)
                    .padding(.top, 42)
                    .padding(.trailing, 40)
                    .transition(.scale(scale: 0.96, anchor: .topTrailing).combined(with: .opacity))
            }
        }
    }

    private var breakdownBinding: Binding<Breakdown> {
        Binding(
            get: { breakdown },
            set: { next in
                let all = Breakdown.allCases
                tabEdge = (all.firstIndex(of: next) ?? 0) > (all.firstIndex(of: breakdown) ?? 0) ? 1 : -1
                breakdown = next
            }
        )
    }

    private func breakdownCard(_ report: UsageReport) -> some View {
        let total = report.overall.tokens.total
        return VStack(spacing: 0) {
            switch breakdown {
            case .model: modelRows(report.models, total: total)
            case .source: sourceRows(report.sources, total: total)
            case .task: taskRows(report.tasks, total: total)
            }
        }
        .transition(.asymmetric(insertion: .opacity.combined(with: .offset(x: 14 * tabEdge)), removal: .identity))
        .id(breakdown)
        .frame(maxWidth: .infinity)
        .panelCard(palette)
        .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
    }

    @ViewBuilder
    private func modelRows(_ groups: [UsageGroup], total: Decimal) -> some View {
        if groups.isEmpty {
            emptyRow("暂无用量明细")
        } else {
            ForEach(Array(groups.enumerated()), id: \.element.id) { index, group in
                let name = ModelDisplayName(id: group.id)
                VStack(spacing: 0) {
                    if index > 0 { PanelSeparator() }
                    GroupRow(
                        title: name.name,
                        variant: name.variant,
                        symbol: Self.symbol(for: name.family),
                        tint: palette.tint(for: name.family),
                        subtotal: group.subtotal,
                        total: total,
                        compact: compactNumbers,
                        index: index,
                        appeared: state.appeared,
                        help: group.id ?? "未知模型"
                    )
                }
            }
        }
    }

    @ViewBuilder
    private func sourceRows(_ groups: [UsageGroup], total: Decimal) -> some View {
        if groups.isEmpty {
            emptyRow("暂无用量明细")
        } else {
            ForEach(Array(groups.enumerated()), id: \.element.id) { index, group in
                let isCLI = group.id == UsageSource.cli.rawValue
                VStack(spacing: 0) {
                    if index > 0 { PanelSeparator() }
                    GroupRow(
                        title: isCLI ? "Antigravity CLI" : group.id == UsageSource.app.rawValue ? "Antigravity App" : group.name,
                        variant: nil,
                        symbol: isCLI ? "terminal" : "macwindow",
                        tint: isCLI ? palette.output : palette.accent,
                        subtotal: group.subtotal,
                        total: total,
                        compact: compactNumbers,
                        index: index,
                        appeared: state.appeared,
                        help: group.name
                    )
                }
            }
        }
    }

    @ViewBuilder
    private func taskRows(_ tasks: [UsageTask], total: Decimal) -> some View {
        if tasks.isEmpty {
            emptyRow("该范围内暂无任务记录")
        } else {
            let visible = showAllTasks ? tasks : Array(tasks.prefix(taskPreviewCount))
            ForEach(Array(visible.enumerated()), id: \.element.id) { index, task in
                VStack(spacing: 0) {
                    if index > 0 { PanelSeparator() }
                    TaskRow(
                        task: task,
                        total: total,
                        range: state.range,
                        compact: compactNumbers,
                        isExpanded: expandedTasks.contains(task.id),
                        index: index,
                        appeared: state.appeared,
                        expandedSubagents: $expandedSubagents,
                        fullSteps: $fullSteps,
                        onToggle: {
                            withAnimation(Motion.ease(0.34)) {
                                if expandedTasks.contains(task.id) {
                                    expandedTasks.remove(task.id)
                                } else {
                                    expandedTasks.insert(task.id)
                                }
                            }
                        }
                    )
                }
            }
            if tasks.count > taskPreviewCount {
                PanelSeparator()
                Button {
                    withAnimation(Motion.ease(0.34)) { showAllTasks.toggle() }
                } label: {
                    HStack(spacing: 6) {
                        Text(showAllTasks ? "收起" : "显示其余 \(tasks.count - taskPreviewCount) 个任务")
                        Image(systemName: "chevron.down")
                            .font(.system(size: 9, weight: .bold))
                            .rotationEffect(.degrees(showAllTasks ? 180 : 0))
                    }
                    .font(.system(size: 12))
                    .foregroundStyle(palette.muted)
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 9)
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .modifier(HoverHighlight())
            }
        }
    }

    private func emptyRow(_ text: String) -> some View {
        Text(text)
            .font(.system(size: 12))
            .foregroundStyle(palette.muted)
            .frame(maxWidth: .infinity, minHeight: 44)
    }

    private func countLabel(_ report: UsageReport) -> String {
        switch breakdown {
        case .model: "\(report.models.count) 个模型"
        case .task: "\(report.tasks.count) 个任务"
        case .source: "\(report.sources.count) 个来源"
        }
    }

    static func rangeLabel(_ range: UsageRange) -> String {
        switch range {
        case .cycle: "本机 · 本期"
        case .today: "今天"
        case .last24Hours: "近 24 小时"
        case .week: "近 7 天"
        case .month: "近 30 天"
        case .all: "全部时间"
        }
    }

    static func symbol(for family: ModelFamily) -> String {
        switch family {
        case .gemini: "sparkle"
        case .claude: "asterisk"
        case .gpt: "circle.hexagongrid"
        case .other: "cpu"
        }
    }
}

// MARK: - Hero card

private struct HeroCard: View {
    let overall: UsageSubtotal
    let rangeLabel: String
    let showHourDate: Bool
    let chart: UsageChart
    @Binding var scrubIndex: Int?
    let compact: Bool
    let appeared: Bool
    let openedAt: Date
    let chartID: String
    let flashTick: Int
    let onToggleFormat: () -> Void

    @Environment(\.palette) private var palette
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    var body: some View {
        let bucket = scrubIndex.flatMap { chart.buckets.indices.contains($0) ? chart.buckets[$0] : nil }
        let shown = bucket?.subtotal ?? overall
        let total = shown.tokens.total

        VStack(alignment: .leading, spacing: 0) {
            HStack(alignment: .firstTextBaseline, spacing: 6) {
                CountingText(value: total, progress: appeared ? 1 : 0, compact: compact)
                    .font(.system(size: 34, weight: .semibold))
                    .monospacedDigit()
                    .kerning(-0.6)
                    .lineLimit(1)
                    .minimumScaleFactor(0.5)
                    .animation(appeared && !reduceMotion ? Motion.countUp.delay(0.06) : nil, value: appeared)
                    .phaseAnimator([false, true], trigger: flashTick) { content, lit in
                        content.foregroundStyle(lit ? palette.accent : palette.foreground)
                    } animation: { lit in
                        lit ? .easeOut(duration: 0.12) : .easeOut(duration: 0.9).delay(0.25)
                    }
                    .onTapGesture(perform: onToggleFormat)
                    .help("\(exactTokensText(total))\n点击切换 K/M ↔ 精确")
                    .accessibilityAddTraits(.isButton)
                Text("tokens")
                    .font(.system(size: 13))
                    .foregroundStyle(palette.muted)
                Spacer(minLength: 8)
                Text(bucket.map { label(for: $0) } ?? rangeLabel)
                    .font(.system(size: 12, weight: bucket == nil ? .regular : .medium))
                    .foregroundStyle(bucket == nil ? palette.muted : palette.accent)
                    .lineLimit(1)
            }

            Text(metaText(shown, isBucket: bucket != nil))
                .font(.system(size: 12))
                .foregroundStyle(palette.secondary)
                .monospacedDigit()
                .contentTransition(.numericText())
                .padding(.top, 4)

            CompositionBar(tokens: shown.tokens, progress: appeared ? 1 : 0)
                .animation(appeared ? Motion.ease(0.6).delay(0.2) : nil, value: appeared)
                .animation(Motion.ease(0.45), value: shown.tokens)
                .padding(.top, 14)

            legend(shown.tokens)
                .padding(.top, 8)

            PanelSeparator()
                .padding(.horizontal, -14)
                .padding(.top, 12)
                .padding(.bottom, 10)

            HStack {
                Text("\(ChartLabels.unitLabel(chart.unit)) · 上海时间")
                Spacer()
                Text("悬停查看单个时段")
            }
            .font(.system(size: 11))
            .foregroundStyle(palette.faint)

            if chart.buckets.isEmpty {
                Text("该范围内暂无响应记录")
                    .font(.system(size: 12))
                    .foregroundStyle(palette.muted)
                    .frame(maxWidth: .infinity, minHeight: 110)
            } else {
                TrendBars(chart: chart, scrubIndex: $scrubIndex, openedAt: openedAt)
                    .id(chartID)
                    .padding(.top, 12)
            }
        }
        .padding(.horizontal, 14)
        .padding(.top, 14)
        .padding(.bottom, 10)
        .panelCard(palette)
        .animation(.snappy(duration: 0.3), value: total)
    }

    private func legend(_ tokens: TokenCounts) -> some View {
        HStack(spacing: 0) {
            legendItem(palette.input, "输入", tokens.input)
            Spacer(minLength: 6)
            legendItem(palette.output, "输出", tokens.output)
            Spacer(minLength: 6)
            HStack(spacing: 4) {
                legendItem(palette.cache, "缓存", tokens.cache)
                if let share = tokens.cacheShare {
                    Text("· \(formatPercent(share.asDouble))")
                        .help("缓存 ÷（输入 + 缓存）")
                }
            }
        }
        .font(.system(size: 11.5))
        .foregroundStyle(palette.muted)
        .monospacedDigit()
        .lineLimit(1)
    }

    private func legendItem(_ color: Color, _ label: String, _ value: Decimal) -> some View {
        HStack(spacing: 5) {
            Circle().fill(color).frame(width: 6, height: 6)
            Text(label)
            Text(TokenFormatter.compact(value))
                .fontWeight(.medium)
                .foregroundStyle(palette.secondary)
                .contentTransition(.numericText(value: value.asDouble))
        }
        .help("\(label) \(exactTokensText(value))")
    }

    private func metaText(_ subtotal: UsageSubtotal, isBucket: Bool) -> String {
        if isBucket, subtotal.responses == 0 { return "这个时段没有调用" }
        var text = "\(TokenFormatter.exact(subtotal.responses)) 次模型调用 · \(TokenFormatter.exact(subtotal.toolCalls)) 次工具调用"
        if !isBucket, subtotal.userPrompts > 0 {
            text += " · 提问 \(TokenFormatter.exact(subtotal.userPrompts))"
        }
        return text
    }

    private func label(for bucket: UsageChartBucket) -> String {
        let detail = ChartLabels.detail(bucket, unit: chart.unit, showDateForHour: showHourDate)
        switch chart.unit {
        case .hour: return showHourDate ? detail : "今天 \(detail)"
        case .day: return detail
        case .week: return "\(detail) 当周"
        }
    }
}

private struct QuotaGuardBanner: View {
    let remoteSync: RemoteSyncManager
    let policy: RemoteQuotaPolicy?
    @Environment(\.palette) private var palette

    var body: some View {
        let guardStatus = remoteSync.guardStatus
        let loopWarning = guardStatus.runtimeState?.loopWarning
        let isFailClosedStale = guardStatus.isActive
            && guardStatus.failMode == .closed
            && (policy == nil || policy?.isExpired(at: .now) == true)
        let isPanelBlock = policy?.guardEnabled == true && policy?.decision == "block"

        let isRed = loopWarning != nil || isFailClosedStale || isPanelBlock
        let accent = isRed ? palette.red : palette.amber

        let title: String
        let detailMessage: String?
        if let loopWarning {
            title = "检测到子代理高频触发拦截，请停止子代理"
            detailMessage = loopWarning.message
        } else if isFailClosedStale {
            title = "Fail-Closed：策略缺失或已过期，普通会话已拦截"
            detailMessage = "当前本地策略缓存缺失或已过期，请点击右侧「刷新策略」或检查远程推送状态。"
        } else if isPanelBlock {
            title = guardStatus.isActive
                ? "本机预算已达上限（普通会话已暂停）"
                : "已达面板预算上限（本机尚未开启拦截）"
            detailMessage = policy?.userMessage
        } else {
            title = "接近面板预算上限"
            detailMessage = policy?.userMessage
        }

        return VStack(alignment: .leading, spacing: 4) {
            HStack(spacing: 6) {
                Circle().fill(accent).frame(width: 7, height: 7)
                Text(title)
                    .font(.system(size: 12, weight: .medium))
                    .foregroundStyle(accent)
                Spacer()
                Button(remoteSync.isRefreshingPolicy ? "刷新中…" : "刷新策略") {
                    remoteSync.refreshQuotaPolicyNow()
                }
                .buttonStyle(PanelLinkButtonStyle())
                .disabled(remoteSync.isRefreshingPolicy || !remoteSync.canPush)
            }
            if let detailMessage, !detailMessage.isEmpty {
                Text(detailMessage)
                    .font(.system(size: 11))
                    .foregroundStyle(palette.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 9)
        .panelCard(palette)
        .overlay(
            RoundedRectangle(cornerRadius: 10, style: .continuous)
                .strokeBorder(accent.opacity(0.45), lineWidth: 1)
        )
    }
}
