import SwiftUI

struct CycleSummaryCard: View {
    let remoteSync: RemoteSyncManager
    let now: Date
    let onOpenRemoteSettings: (() -> Void)?

    @Environment(\.palette) private var palette
    @AppStorage(PanelDefaults.compactNumbers) private var compactNumbers = true
    private var summary: RemoteCycleSummary? { remoteSync.latestCycleSummary }

    var body: some View {
        if !remoteSync.shouldPreferCycle {
            statusCard(symbol: "arrow.up.circle", tint: palette.accent, title: "开启远程推送后可查看团队本期用量", detail: "在设置 › 远程推送中导入面板配置")
                .overlay(alignment: .trailing) {
                    Button("去设置") { onOpenRemoteSettings?() }
                        .buttonStyle(PanelTextButtonStyle())
                        .padding(.trailing, 10)
                }
        } else if let pool = remoteSync.selectedCyclePool {
            let expired = pool.buckets.isEmpty
                ? isPast(pool.cycleResetAt)
                : pool.buckets.allSatisfy { $0.resetDate.map { $0 <= now } ?? false }
            cachedContent(poolCard(pool), expired: expired)
        } else if let fallback = summary?.fallbackGroup {
            cachedContent(fallbackCard(fallback), expired: isPast(fallback.cycleResetAt))
        } else if remoteSync.isRefreshingCycleSummary {
            statusCard(symbol: "arrow.triangle.2.circlepath", tint: palette.accent, title: "正在获取团队本期数据", detail: nil)
                .frame(minHeight: 96)
        } else if remoteSync.cycleEndpointUnsupported {
            statusCard(symbol: "arrow.up.circle", tint: palette.muted, title: "面板服务端暂不支持团队本期", detail: "升级面板后即可查看，下方为本机本期统计")
        } else if remoteSync.cycleSummaryError != nil {
            let authError = remoteSync.cycleSummaryError?.contains("鉴权失败") == true
            statusCard(symbol: "exclamationmark.triangle", tint: palette.amber, title: authError ? "推送 Token 无效或已撤销" : "暂时无法获取团队本期数据", detail: "网络或服务暂不可用")
                .overlay(alignment: .trailing) { retryButton }
        } else {
            statusCard(symbol: "person.2", tint: palette.accent, title: "等待首次上报后获取团队本期数据", detail: "完成一次远程推送后会自动刷新")
        }
    }

    @ViewBuilder
    private func poolCard(_ pool: RemoteCyclePool) -> some View {
        let buckets = pool.buckets.sorted { $0.group.order < $1.group.order }
        let usage = pool.currentUsage(at: now)
        let single = buckets.count == 1 ? buckets.first : nil
        let reset = single?.resetTime ?? single?.cycleResetAt ?? pool.cycleResetAt
        let legacyExpired = buckets.isEmpty && pool.cycleSource == "live_quota" && isPast(reset)
        let projected = legacyExpired || (single?.state(at: now) == .resetIdle && isPast(reset))
        VStack(alignment: .leading, spacing: 0) {
            header(
                title: pool.poolName,
                color: palette.memberColor(for: pool.poolColor),
                plan: planLabel(pool.planType),
                resetAt: buckets.count > 1 || isPast(reset) ? nil : reset,
                source: buckets.count > 1 ? nil : single?.cycleSource ?? pool.cycleSource,
                canSwitch: summary?.canSwitchPools == true && (summary?.pools.count ?? 0) > 1,
                pools: summary?.pools ?? []
            )
            summaryBlock(
                total: usage.total,
                participantCount: pool.participantCount,
                cycleStart: projected ? reset : single?.cycleStart ?? pool.cycleStart,
                cycleEnd: projected ? nil : pool.cycleEnd,
                resetAt: projected ? nil : reset,
                source: pool.cycleSource,
                usedFraction: legacyExpired ? nil : pool.overallUsedFraction,
                remainingFraction: legacyExpired ? nil : pool.overallRemainingFraction,
                buckets: buckets
            )
            CycleMembers(participants: usage.members, buckets: buckets, now: now)
                .id(pool.poolID)
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 10)
        .panelCard(palette)
        .accessibilityElement(children: .contain)
    }

    @ViewBuilder
    private func fallbackCard(_ group: RemoteCycleFallbackGroup) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            header(title: "全组", color: palette.muted, plan: "未建订阅池", resetAt: group.cycleResetAt, source: "calendar_week", canSwitch: false, pools: [])
            summaryBlock(
                total: group.cycleTotalTokens,
                participantCount: group.participantCount,
                cycleStart: group.cycleStart,
                cycleEnd: group.cycleEnd,
                resetAt: group.cycleResetAt,
                source: group.cycleSource,
                usedFraction: nil,
                remainingFraction: nil,
                buckets: []
            )
            Text("面板尚未配置订阅池，按全组使用人汇总")
                .font(.system(size: 11))
                .foregroundStyle(palette.faint)
                .padding(.top, 5)
            CycleMembers(participants: group.participants, buckets: [], now: now)
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 10)
        .panelCard(palette)
    }

    private func header(title: String, color: Color, plan: String?, resetAt: String?, source: String?, canSwitch: Bool, pools: [RemoteCyclePool]) -> some View {
        HStack(spacing: 6) {
            if canSwitch {
                Menu {
                    ForEach(pools) { pool in
                        Button {
                            remoteSync.selectCyclePool(pool.poolID)
                        } label: {
                            HStack {
                                Text("\(pool.poolName) · \(planLabel(pool.planType) ?? "套餐")")
                                if pool.poolID == remoteSync.selectedCyclePoolID { Image(systemName: "checkmark") }
                                if pool.isCurrentDevicePool { Text("（本机）").foregroundStyle(palette.faint) }
                            }
                        }
                    }
                } label: {
                    HStack(spacing: 6) {
                        Circle().fill(color).frame(width: 8, height: 8)
                        Text(title).font(.system(size: 13, weight: .semibold)).lineLimit(1)
                        Image(systemName: "chevron.down").font(.system(size: 8, weight: .bold))
                    }
                    .foregroundStyle(palette.foreground)
                }
                .menuStyle(.borderlessButton)
                .menuIndicator(.hidden)
                .lineLimit(1)
            } else {
                Circle().fill(color).frame(width: 8, height: 8)
                Text(title)
                    .font(.system(size: 13, weight: .semibold))
                    .lineLimit(1)
                    .truncationMode(.tail)
            }
            if let plan { TagLabel(text: plan) }
            Spacer(minLength: 6)
            if source != "calendar_week", let resetAt, let reset = RemoteSyncDateFormatting.parseISO8601(resetAt) {
                Text("\(formatResetCountdown(reset.timeIntervalSince(now)))后重置")
                    .font(.system(size: 11.5))
                    .foregroundStyle(palette.muted)
                    .monospacedDigit()
                    .lineLimit(1)
                    .help("重置时间 \(shortDate(reset))")
            } else if source == "calendar_week" {
                Text("按自然周")
                    .font(.system(size: 11.5))
                    .foregroundStyle(palette.muted)
            }
            Button {
                remoteSync.refreshCycleSummary(force: true)
            } label: {
                if remoteSync.isRefreshingCycleSummary {
                    ProgressView().controlSize(.mini)
                } else {
                    Image(systemName: "arrow.clockwise").font(.system(size: 11, weight: .medium))
                }
            }
            .buttonStyle(PanelIconButtonStyle(size: 22))
            .disabled(remoteSync.isRefreshingCycleSummary)
            .accessibilityLabel("刷新团队本期数据")
            .help("刷新团队本期数据  ⌘R")
        }
        .frame(height: 22)
    }

    private func isPast(_ text: String?) -> Bool {
        text.flatMap(RemoteSyncDateFormatting.parseISO8601).map { $0 <= now } ?? false
    }

    private func cachedContent<Content: View>(_ content: Content, expired: Bool) -> some View {
        let cachedAt = summary.flatMap { RemoteSyncDateFormatting.parseISO8601($0.generatedAt) }
        return VStack(alignment: .leading, spacing: 0) {
            if remoteSync.cycleSummaryError != nil {
                Text(expired ? "上期数据（已重置）" : "离线 · 数据更新于 \(cachedAt.map { shortClock($0) } ?? "未知")")
                    .font(.system(size: 11))
                    .foregroundStyle(palette.amber)
                    .padding(.horizontal, 10)
                    .padding(.vertical, 6)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .background(palette.amber.opacity(0.1), in: RoundedRectangle(cornerRadius: 7))
                    .padding(.bottom, 6)
            }
            content.opacity(expired ? 0.6 : 1)
        }
    }

    @ViewBuilder
    private func summaryBlock(
        total: Int,
        participantCount: Int,
        cycleStart: String?,
        cycleEnd: String?,
        resetAt: String?,
        source: String?,
        usedFraction: Double?,
        remainingFraction: Double?,
        buckets: [RemoteCycleBucket]
    ) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 6) {
            Text(formatTokens(Decimal(total), compact: compactNumbers))
                .font(.system(size: 28, weight: .semibold))
                .monospacedDigit()
                .kerning(-0.5)
                .lineLimit(1)
                .minimumScaleFactor(0.55)
                .onTapGesture { compactNumbers.toggle() }
                .help("\(exactTokensText(Decimal(total)))\n点击切换 K/M ↔ 精确")
                .accessibilityAddTraits(.isButton)
            Text("tokens")
                .font(.system(size: 12))
                .foregroundStyle(palette.muted)
            Spacer(minLength: 4)
            Text("全池 · \(participantCount) 人")
                .font(.system(size: 11.5))
                .foregroundStyle(palette.muted)
        }
        .padding(.top, 10)
        if buckets.count > 1 {
            Text("按模型族独立计周期")
                .font(.system(size: 11.5))
                .foregroundStyle(palette.secondary)
                .padding(.top, 4)
        } else if source == "calendar_week" {
            Text("暂无周额度数据 · 按自然周一 00:00 起算")
                .font(.system(size: 11.5))
                .foregroundStyle(palette.faint)
                .padding(.top, 4)
        } else {
            Text(cycleRangeText(start: cycleStart, end: cycleEnd, resetAt: resetAt))
                .font(.system(size: 11.5))
                .foregroundStyle(palette.secondary)
                .monospacedDigit()
                .padding(.top, 4)
        }
        if !buckets.isEmpty {
            VStack(alignment: .leading, spacing: 10) {
                ForEach(buckets) { bucket in
                    CycleFamilyBlock(bucket: bucket, participantCount: participantCount, now: now)
                }
            }
            .padding(.top, 10)
        } else if let usedFraction {
            let remaining = remainingFraction ?? 1 - usedFraction
            Text("周额度 · 已用 \(formatPercent(usedFraction)) · 剩 \(formatPercent(remaining))")
                .font(.system(size: 11.5)).foregroundStyle(palette.muted)
                .padding(.top, 10)
            CycleQuotaBar(used: usedFraction, segments: [], count: participantCount, state: .active)
                .padding(.top, 5)
        }
    }

    private func statusCard(symbol: String, tint: Color, title: String, detail: String?) -> some View {
        HStack(spacing: 8) {
            IconTile(symbol: symbol, tint: tint)
            VStack(alignment: .leading, spacing: 2) {
                Text(title).font(.system(size: 12, weight: .medium))
                if let detail {
                    Text(detail).font(.system(size: 11)).foregroundStyle(palette.muted).lineLimit(2)
                }
            }
            Spacer(minLength: 4)
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 10)
        .panelCard(palette)
    }

    private var retryButton: some View {
        Button("重试") { remoteSync.refreshCycleSummary(force: true) }
            .buttonStyle(PanelTextButtonStyle())
            .padding(.trailing, 10)
    }

    private func cycleRangeText(start: String?, end: String?, resetAt: String?) -> String {
        let left = start.flatMap(RemoteSyncDateFormatting.parseISO8601).map(shortDate) ?? "未知"
        let right = resetAt.flatMap(RemoteSyncDateFormatting.parseISO8601).map(shortDate)
            ?? end.flatMap(RemoteSyncDateFormatting.parseISO8601).map(shortDate)
        return right.map { "\(left) 起 · 至 \($0)" } ?? "\(left) 起"
    }

    private func shortClock(_ date: Date) -> String {
        let c = UsageCalendar.shanghai.dateComponents([.hour, .minute], from: date)
        return String(format: "%02d:%02d", c.hour ?? 0, c.minute ?? 0)
    }

    private func planLabel(_ value: String?) -> String? {
        guard let value, !value.isEmpty else { return nil }
        switch value.lowercased() {
        case "ultra", "ultra_20x": return "Ultra 20x"
        case "ultra_5x": return "Ultra 5x"
        case "custom": return "自定义"
        case "pro": return "Pro"
        case "free": return "Free"
        default: return String(value.capitalized.prefix(10))
        }
    }
}

private func shortDate(_ date: Date) -> String {
    let c = UsageCalendar.shanghai.dateComponents([.month, .day, .hour, .minute], from: date)
    return String(format: "%02d/%02d %02d:%02d", c.month ?? 0, c.day ?? 0, c.hour ?? 0, c.minute ?? 0)
}

private extension CycleFamily {
    var label: String {
        switch self {
        case .gemini: "Gemini"
        case .claudeGPT: "Claude · GPT"
        case .other: "其他"
        }
    }

    var order: Int { Self.allCases.firstIndex(of: self) ?? 2 }

    func tint(_ palette: PanelPalette) -> Color {
        switch self {
        case .gemini: palette.gemini
        case .claudeGPT: palette.claude
        case .other: palette.other
        }
    }
}

private extension RemoteCycleBucket {
    var group: CycleFamily { CycleFamily(model: family) }
}

/// Keep hundredths when rounding would hide a small share or split a 5.25% quota.
private func cyclePercent(_ fraction: Double) -> String {
    if fraction > 0 && fraction < 0.0001 { return "<0.01%" }
    return fraction.formatted(.percent.precision(.fractionLength(1...2)).locale(Locale(identifier: "zh_CN")))
}

private func formatUSD(_ value: Double) -> String {
    "$" + value.formatted(.number.grouping(.automatic).precision(.fractionLength(value < 1000 ? 2 : 0))
        .locale(Locale(identifier: "en_US")))
}

private func amount(_ tokens: Int, _ usd: Double?, estimate: Bool = false) -> String {
    let prefix = estimate ? "≈ " : ""
    return prefix + TokenFormatter.compact(Decimal(tokens)) + (usd.map { " · " + prefix + formatUSD($0) } ?? "")
}

private extension RemoteCyclePrevious {
    var caption: String {
        if let cycleTokens, cycleTokens > 0 {
            let label = exhaustedAt == nil ? "上期实耗" : "上期用完 · 实耗"
            return "\(label) \(amount(cycleTokens, cycleAPICostUSD))"
        }
        return usedFraction.map { "上期用去 \(formatPercent($0))" } ?? "上期暂无消耗"
    }

    var detail: String {
        let start = cycleStart.flatMap(RemoteSyncDateFormatting.parseISO8601).map(shortDate) ?? "—"
        let end = cycleEnd.flatMap(RemoteSyncDateFormatting.parseISO8601).map(shortDate) ?? "—"
        return "上期 \(start) ~ \(end) · \(caption) · \(TokenFormatter.exact(cycleTokens ?? 0)) tokens"
    }
}

private struct CycleFamilyBlock: View {
    let bucket: RemoteCycleBucket
    let participantCount: Int
    let now: Date
    @Environment(\.palette) private var palette

    private var state: CycleState { bucket.state(at: now) }
    private var used: Double {
        switch state {
        case .resetIdle, .calendarWeek: 0
        case .exhausted: 1
        case .active: bucket.usedFraction ?? (1 - (bucket.remainingFraction ?? 1))
        }
    }

    private var countdown: String {
        guard let reset = bucket.resetDate else { return "" }
        let seconds = reset.timeIntervalSince(now)
        return seconds < 60 ? "即将重置" : "\(formatResetCountdown(seconds))后重置"
    }

    private var reading: String {
        switch state {
        case .calendarWeek: return ""
        case .resetIdle: return "剩 100%"
        case .exhausted: return countdown.isEmpty ? "剩 0%" : "剩 0% · " + countdown
        case .active:
            let remaining = bucket.remainingFraction.map { "剩 \(cyclePercent($0))" } ?? "暂无余量"
            return countdown.isEmpty ? remaining : "\(remaining) · \(countdown)"
        }
    }

    private var tone: Color {
        if state == .resetIdle { return palette.green }
        if used >= 0.8 { return palette.red }
        return used >= 0.6 ? palette.amber : palette.muted
    }

    private var caption: String {
        switch state {
        case .calendarWeek: return "暂无周额度 · 按自然周一 00:00 起算"
        case .resetIdle: return "已刷新 · 暂未消耗"
        case .exhausted: return "已用完 · 实耗 " + amount(bucket.cycleTokens ?? 0, bucket.cycleAPICostUSD)
        case .active:
            guard let estimate = bucket.estimatedFullWeekTokens else {
                return used > 0 ? "暂无足够日志估算满周用量" : "本期暂未消耗"
            }
            return "满周估 " + amount(estimate, bucket.estimatedFullWeekAPICostUSD, estimate: true)
        }
    }

    private var startText: String {
        let start = bucket.cycleStart.flatMap(RemoteSyncDateFormatting.parseISO8601)
        if state == .resetIdle, let reset = bucket.resetDate, reset <= now { return "\(shortDate(reset)) 起" }
        return start.map { "\(shortDate($0)) 起" } ?? ""
    }

    private var timeText: String {
        if state == .calendarWeek { return "" }
        if state == .exhausted, let time = bucket.exhaustedAt.flatMap(RemoteSyncDateFormatting.parseISO8601) {
            return "\(shortDate(time)) 用完"
        }
        return startText
    }

    var body: some View {
        let previous = state == .resetIdle ? bucket.previous(at: now) : nil
        let low = state == .active && bucket.lowConfidence
        let spoken = [bucket.group.label, state == .active ? "本期已用 \(cyclePercent(used))" : "",
                      reading, caption, low ? "样本少" : "", timeText, previous?.caption ?? ""]
            .filter { !$0.isEmpty }.joined(separator: "，")
        VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 6) {
                Circle().fill(bucket.group.tint(palette)).frame(width: 6, height: 6)
                Text(bucket.group.label).font(.system(size: 12, weight: .semibold))
                switch state {
                case .active: EmptyView()
                case .resetIdle: TagLabel(text: "已刷新", color: palette.green)
                case .exhausted: TagLabel(text: "已用完", color: palette.red)
                case .calendarWeek: TagLabel(text: "按自然周")
                }
                Spacer(minLength: 6)
                Text(reading).font(.system(size: 11.5)).foregroundStyle(tone).minimumScaleFactor(0.9)
                    .layoutPriority(1)
            }
            if state != .calendarWeek {
                CycleQuotaBar(used: used, segments: bucket.segments, count: participantCount, state: state)
                    .padding(.top, 5)
            }
            HStack(spacing: 6) {
                HStack(spacing: 3) {
                    Text(caption).foregroundStyle(state == .exhausted ? palette.foreground : palette.secondary)
                    if low { Text("· 样本少").foregroundStyle(palette.faint) }
                }
                .font(.system(size: 11.5, weight: low ? .medium : .regular))
                .minimumScaleFactor(0.9)
                .layoutPriority(1)
                Spacer(minLength: 0)
                Text(timeText).font(.system(size: 11)).foregroundStyle(palette.faint).fixedSize()
            }
            .padding(.top, 4)
            .help(low ? "已用不足 5%，估算波动较大" : "\(startText) · \(caption)")
            if let previous {
                Text(previous.caption).font(.system(size: 11)).foregroundStyle(palette.faint)
                    .padding(.top, 2).help(previous.detail)
            }
        }
        .lineLimit(1)
        .monospacedDigit()
        .accessibilityElement(children: .combine)
        .accessibilityLabel(spoken.replacingOccurrences(of: "≈", with: "约")
            .replacingOccurrences(of: "$", with: "美元 "))
    }
}

private struct CycleQuotaBar: View {
    let used: Double
    let segments: [RemoteCycleBucketSegment]
    let count: Int
    let state: CycleState
    @Environment(\.palette) private var palette

    var body: some View {
        GeometryReader { geometry in
            let width = geometry.size.width
            let filled = width * min(1, max(0, used))
            let parts = segments.filter { $0.shareOfUsed > 0 }
            ZStack(alignment: .leading) {
                Capsule().fill(state == .exhausted ? palette.red.opacity(0.14) : palette.segmentTrack)
                if filled > 0 {
                    if parts.isEmpty {
                        Capsule().fill(palette.accent.opacity(0.62)).frame(width: filled)
                    } else {
                        let available = max(0, filled - CGFloat(parts.count - 1))
                        HStack(spacing: 1) {
                            ForEach(parts) { segment in
                                Rectangle().fill(palette.memberColor(for: segment.userColor))
                                    .frame(width: max(2, available * segment.shareOfUsed))
                            }
                        }
                        .frame(width: filled, alignment: .leading)
                        .clipShape(Capsule())
                    }
                }
                if state == .exhausted {
                    Capsule().strokeBorder(palette.red.opacity(0.5), lineWidth: 1)
                }
                if count >= 2 && state != .resetIdle {
                    Path { path in
                        let x = width / CGFloat(count)
                        path.move(to: CGPoint(x: x, y: -2))
                        path.addLine(to: CGPoint(x: x, y: 8))
                    }
                    .stroke(palette.secondary.opacity(0.55), style: StrokeStyle(lineWidth: 1, dash: [2, 2]))
                }
            }
        }
        .frame(height: 6)
        .help(state == .resetIdle ? "已刷新，本期暂未消耗" :
            "已用 \(formatPercent(used))" + (count >= 2 ? " · 虚线为人均 \(formatPercent(1 / Double(count)))" : ""))
    }
}

private struct CycleMembers: View {
    let participants: [RemoteCycleParticipant]
    let buckets: [RemoteCycleBucket]
    let now: Date
    @State private var memberFamily = "all"
    @State private var showAllMembers = false
    @Environment(\.palette) private var palette

    private var header: some View {
        let title = Text("本期成员 · \(participants.count)")
            .font(.system(size: 11.5))
            .foregroundStyle(palette.muted)
        let items = [("all", "全部")] + buckets.map { ($0.family, $0.group.label) }
        let picker = PanelSegmented(items: items, selection: $memberFamily, compact: true)
            .accessibilityElement(children: .contain)
            .accessibilityLabel("按模型族查看本期成员")
        return ViewThatFits(in: .horizontal) {
            if buckets.count > 1 {
                HStack(spacing: 6) { title.fixedSize(); Spacer(minLength: 0); picker.fixedSize() }
                VStack(alignment: .leading, spacing: 5) { title; picker }
            } else {
                title
            }
        }
    }

    var body: some View {
        let selected = buckets.first { $0.family == memberFamily }
        let sorted = participants.sorted {
            let lhs = $0.tokens(in: selected)
            let rhs = $1.tokens(in: selected)
            return lhs != rhs ? lhs > rhs : $0.userName.localizedStandardCompare($1.userName) == .orderedAscending
        }
        let visible = sorted.enumerated().filter { showAllMembers || $0.offset < 5 || $0.element.isSelf }
        let emptyBucket = selected ?? (buckets.count == 1 ? buckets.first : nil)
        let idle = emptyBucket?.state(at: now) == .resetIdle
        let lacksLogs = !idle && ((emptyBucket?.usedFraction ?? 0) > 0 || (emptyBucket?.cycleTokens ?? 0) > 0
            || emptyBucket?.state(at: now) == .exhausted)
        VStack(alignment: .leading, spacing: 0) {
            PanelSeparator().padding(.horizontal, -14).padding(.top, 10)
            header.padding(.top, 9)
            if (selected != nil && idle) || (sorted.first?.tokens(in: selected) ?? 0) == 0 {
                let name = emptyBucket.map { "\($0.group.label) " } ?? ""
                VStack(spacing: 3) {
                    let message = idle ? "已刷新 · 本期暂未消耗" : "本期暂未消耗"
                    Text(name + (lacksLogs ? "已使用 · 暂缺成员上报日志" : message))
                        .font(.system(size: 12)).foregroundStyle(palette.muted)
                    if let previous = emptyBucket?.previous(at: now) {
                        Text(previous.caption).font(.system(size: 11)).foregroundStyle(palette.faint)
                            .lineLimit(1).help(previous.detail)
                    }
                }
                .frame(maxWidth: .infinity, minHeight: 44)
                .accessibilityElement(children: .combine)
            } else {
                ForEach(visible, id: \.element.id) { index, member in
                    CycleMemberRow(member: member, rank: index + 1, selected: selected, buckets: buckets, now: now)
                }
                if sorted.count > visible.count || (showAllMembers && sorted.count > 5) {
                    Button {
                        withAnimation(Motion.ease(0.34)) { showAllMembers.toggle() }
                    } label: {
                        HStack(spacing: 6) {
                            Text(showAllMembers ? "收起" : "展开其余 \(sorted.count - visible.count) 人")
                            Image(systemName: "chevron.down")
                                .font(.system(size: 9, weight: .bold))
                                .rotationEffect(.degrees(showAllMembers ? 180 : 0))
                        }
                        .font(.system(size: 12)).foregroundStyle(palette.muted)
                        .frame(maxWidth: .infinity).padding(.vertical, 7)
                    }
                    .buttonStyle(.plain)
                }
            }
        }
        .onChange(of: buckets.map(\.family)) {
            if selected == nil || buckets.count < 2 { memberFamily = "all" }
        }
    }
}

private extension RemoteCycleParticipant {
    func tokens(in bucket: RemoteCycleBucket?) -> Int {
        guard let bucket else { return cycleTokens }
        return byFamily[bucket.family]?.tokens ?? 0
    }
}

private struct CycleMemberRow: View {
    let member: RemoteCycleParticipant
    let rank: Int
    let selected: RemoteCycleBucket?
    let buckets: [RemoteCycleBucket]
    let now: Date
    @AppStorage(PanelDefaults.compactNumbers) private var compactNumbers = true
    @Environment(\.palette) private var palette

    private var quotas: [(family: CycleFamily, value: Double)] {
        buckets.compactMap { bucket in
            guard bucket.state(at: now) != .calendarWeek,
                  let stats = member.byFamily[bucket.family], stats.tokens > 0,
                  let quota = stats.shareOfQuota else { return nil }
            return (bucket.group, quota)
        }
    }

    var body: some View {
        let tokens = member.tokens(in: selected)
        let isZero = tokens == 0
        let stats = selected.flatMap { member.byFamily[$0.family] }
        let share = selected == nil ? member.shareOfUsed : stats?.shareOfUsed ?? 0
        let quota = buckets.count < 2 ? quotas.first?.value ?? member.shareOfWeeklyQuota : stats?.shareOfQuota
        let detail = selected.map { "占 \($0.group.label) 已用" } ?? "占总用量"
        let quotaBucket = selected ?? (buckets.count == 1 ? buckets.first : nil)
        let weekly = quotaBucket?.state(at: now) == .calendarWeek ? nil : quota.map { "占整周 \(cyclePercent($0))" }
        let spoken = weekly ?? (selected == nil ? quotas : [])
            .map { "\($0.family.label) 占整周 \(cyclePercent($0.value))" }.joined(separator: "，")
        VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 6) {
                Text("\(rank)").font(.system(size: 10.5, design: .monospaced))
                    .frame(width: 14, alignment: .trailing)
                Circle()
                    .strokeBorder(palette.faint, lineWidth: isZero ? 1 : 0)
                    .background(Circle().fill(isZero ? .clear : palette.memberColor(for: member.userColor)))
                    .frame(width: 7, height: 7)
                Text(member.userName).font(.system(size: 12.5, weight: member.isSelf ? .semibold : .medium))
                if member.isSelf { TagLabel(text: "我", tinted: true) }
                Spacer(minLength: 4)
                Text((selected == nil ? "占总用量 " : "占已用 ") + formatPercent(share))
                    .font(.system(size: 11, weight: .semibold))
                    .foregroundStyle(isZero ? palette.faint : member.isSelf ? palette.accent : palette.foreground)
                    .fixedSize()
            }
            .foregroundStyle(isZero ? palette.faint : palette.foreground)
            HStack(spacing: 6) {
                Text("\(formatTokens(Decimal(tokens), compact: compactNumbers)) tokens")
                    .foregroundStyle(isZero ? palette.faint : palette.muted)
                    .help(exactTokensText(Decimal(tokens)))
                Spacer(minLength: 0)
                if let weekly, !isZero || selected != nil {
                    Text(weekly)
                } else if selected == nil, !isZero {
                    ForEach(quotas.prefix(2), id: \.family) { item in
                        HStack(spacing: 3) {
                            Circle().fill(item.family.tint(palette)).frame(width: 5, height: 5)
                            Text(cyclePercent(item.value))
                        }
                        .help("\(item.family.label) 占整周 \(cyclePercent(item.value))")
                    }
                    if quotas.count > 2 { Text("+\(quotas.count - 2)") }
                }
            }
            .font(.system(size: 11)).foregroundStyle(palette.faint)
            ShareBar(share: share, tint: palette.memberColor(for: member.userColor), progress: 1)
                .padding(.leading, 29).padding(.top, 5).padding(.bottom, 2)
        }
        .lineLimit(1)
        .monospacedDigit()
        .padding(.horizontal, 6)
        .padding(.vertical, 5)
        .background(member.isSelf ? palette.accentSoft.opacity(0.55) : .clear, in: RoundedRectangle(cornerRadius: 6, style: .continuous))
        .accessibilityElement(children: .combine)
        .accessibilityLabel("\(member.userName)\(member.isSelf ? "（我）" : "")，本期 \(tokens) tokens，\(detail) \(formatPercent(share))，\(spoken)")
    }
}
