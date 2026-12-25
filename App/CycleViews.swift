import SwiftUI

struct CycleSummaryCard: View {
    let remoteSync: RemoteSyncManager
    let now: Date
    let onOpenRemoteSettings: (() -> Void)?

    @Environment(\.palette) private var palette
    @State private var showAllMembers = false
    @State private var expandedBuckets = false

    private var summary: RemoteCycleSummary? { remoteSync.latestCycleSummary }
    private var selectedPool: RemoteCyclePool? {
        guard let summary else { return nil }
        if let id = remoteSync.selectedCyclePoolID {
            return summary.pools.first { $0.poolID == id }
        }
        return summary.selectedPool
    }

    var body: some View {
        if !remoteSync.shouldPreferCycle {
            statusCard(symbol: "arrow.up.circle", tint: palette.accent, title: "开启远程推送后可查看团队本期用量", detail: "在设置 › 远程推送中导入面板配置")
                .overlay(alignment: .trailing) {
                    Button("去设置") { onOpenRemoteSettings?() }
                        .buttonStyle(PanelTextButtonStyle())
                        .padding(.trailing, 10)
                }
        } else if let pool = selectedPool {
            cachedContent(poolCard(pool), resetAt: pool.cycleResetAt)
        } else if let fallback = summary?.fallbackGroup {
            cachedContent(fallbackCard(fallback), resetAt: fallback.cycleResetAt)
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
        VStack(alignment: .leading, spacing: 0) {
            header(
                title: pool.poolName,
                color: palette.memberColor(for: pool.poolColor),
                plan: planLabel(pool.planType),
                resetAt: effectiveResetAt(for: pool),
                source: pool.cycleSource,
                canSwitch: summary?.canSwitchPools == true && (summary?.pools.count ?? 0) > 1,
                pools: summary?.pools ?? []
            )
            summaryBlock(
                total: pool.cycleTotalTokens,
                participantCount: pool.participantCount,
                cycleStart: pool.cycleStart,
                cycleEnd: pool.cycleEnd,
                resetAt: pool.cycleResetAt,
                source: pool.cycleSource,
                hasWeeklyQuota: pool.hasWeeklyQuota,
                usedFraction: pool.overallUsedFraction,
                remainingFraction: pool.overallRemainingFraction,
                buckets: pool.buckets
            )
            memberBlock(pool.participants, total: pool.cycleTotalTokens)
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
                hasWeeklyQuota: false,
                usedFraction: nil,
                remainingFraction: nil,
                buckets: []
            )
            Text("面板尚未配置订阅池，按全组使用人汇总")
                .font(.system(size: 11))
                .foregroundStyle(palette.faint)
                .padding(.top, 5)
            memberBlock(group.participants, total: group.cycleTotalTokens)
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 10)
        .panelCard(palette)
    }

    private func header(title: String, color: Color, plan: String?, resetAt: String?, source: String?, canSwitch: Bool, pools: [RemoteCyclePool]) -> some View {
        HStack(spacing: 6) {
            if canSwitch, let pools = summary?.pools {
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
                .fixedSize()
            } else {
                Circle().fill(color).frame(width: 8, height: 8)
                Text(title)
                    .font(.system(size: 13, weight: .semibold))
                    .lineLimit(1)
                    .truncationMode(.tail)
            }
            if let plan { TagLabel(text: plan) }
            Spacer(minLength: 6)
            if let source, source == "live_quota", let resetAt, let reset = RemoteSyncDateFormatting.parseISO8601(resetAt) {
                Text("\(formatResetCountdown(reset.timeIntervalSince(now)))后重置")
                    .font(.system(size: 11.5))
                    .foregroundStyle(palette.muted)
                    .monospacedDigit()
                    .lineLimit(1)
                    .help("重置时间 \(shortDate(reset))")
            } else {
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
            .help("刷新团队本期数据  ⌘R")
        }
        .frame(height: 22)
    }

    private func effectiveResetAt(for pool: RemoteCyclePool) -> String? {
        if let reset = pool.cycleResetAt { return reset }
        guard pool.cycleSource == "live_quota" else { return nil }
        let candidates: [(Date, String)] = pool.buckets.compactMap { bucket in
            guard let reset = bucket.cycleResetAt,
                  let date = RemoteSyncDateFormatting.parseISO8601(reset), date > now else { return nil }
            return (date, reset)
        }
        return candidates.min(by: { $0.0 < $1.0 })?.1
    }

    private func cachedContent<Content: View>(_ content: Content, resetAt: String?) -> some View {
        let cachedAt = summary.flatMap { RemoteSyncDateFormatting.parseISO8601($0.generatedAt) }
        let expired = resetAt.flatMap(RemoteSyncDateFormatting.parseISO8601).map { $0 < now } ?? false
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
        hasWeeklyQuota: Bool,
        usedFraction: Double?,
        remainingFraction: Double?,
        buckets: [RemoteCycleBucket]
    ) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 6) {
            Text(TokenFormatter.compact(Decimal(total)))
                .font(.system(size: 28, weight: .semibold))
                .monospacedDigit()
                .kerning(-0.5)
                .lineLimit(1)
                .minimumScaleFactor(0.55)
            Text("tokens")
                .font(.system(size: 12))
                .foregroundStyle(palette.muted)
            Spacer(minLength: 4)
            Text("全池 · \(participantCount) 人")
                .font(.system(size: 11.5))
                .foregroundStyle(palette.muted)
        }
        .padding(.top, 10)
        if let source, source == "calendar_week" {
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
        if hasWeeklyQuota, let usedFraction, let remainingFraction {
            quotaBar(used: usedFraction, remaining: remainingFraction, participantCount: participantCount, buckets: buckets)
                .padding(.top, 10)
        }
        if buckets.count > 1 {
            Button {
                withAnimation(Motion.ease(0.24)) { expandedBuckets.toggle() }
            } label: {
                HStack(spacing: 5) {
                    Text("按模型族")
                    Image(systemName: "chevron.right")
                        .font(.system(size: 9, weight: .bold))
                        .rotationEffect(.degrees(expandedBuckets ? 90 : 0))
                }
                .font(.system(size: 11))
                .foregroundStyle(palette.muted)
            }
            .buttonStyle(.plain)
            .padding(.top, 7)
            if expandedBuckets {
                VStack(alignment: .leading, spacing: 6) {
                    ForEach(buckets) { bucket in
                        HStack(spacing: 6) {
                            Circle().fill(palette.tint(for: family(bucket.family))).frame(width: 6, height: 6)
                            Text(bucketLabel(bucket.family))
                                .font(.system(size: 11.5))
                            Spacer()
                            Text(bucket.remainingFraction.map { "剩 \(formatPercent($0))" } ?? "暂无余量")
                                .font(.system(size: 11))
                                .foregroundStyle(palette.muted)
                                .monospacedDigit()
                        }
                    }
                }
                .padding(.top, 6)
            }
        }
    }

    private func quotaBar(used: Double, remaining: Double, participantCount: Int, buckets: [RemoteCycleBucket]) -> some View {
        VStack(alignment: .leading, spacing: 5) {
            HStack {
                Text("周额度").font(.system(size: 11.5)).foregroundStyle(palette.muted)
                Spacer()
                Text("已用 \(formatPercent(used)) · 剩 \(formatPercent(remaining))")
                    .font(.system(size: 11.5))
                    .foregroundStyle(palette.muted)
                    .monospacedDigit()
            }
            GeometryReader { geometry in
                ZStack(alignment: .leading) {
                    Capsule().fill(palette.segmentTrack)
                    Capsule().fill(palette.accent.opacity(0.62))
                        .frame(width: geometry.size.width * min(max(used, 0), 1))
                    if participantCount >= 2 {
                        Rectangle()
                            .stroke(style: StrokeStyle(lineWidth: 1, dash: [2, 2]))
                            .foregroundStyle(palette.secondary.opacity(0.55))
                            .frame(width: 1, height: 10)
                            .offset(x: geometry.size.width / CGFloat(participantCount))
                    }
                }
            }
            .frame(height: 6)
            .help("本期全池已用 \(formatPercent(used))，剩余 \(formatPercent(remaining)) · 人均 \(participantCount > 0 ? formatPercent(1 / Double(participantCount)) : "—")")
        }
    }

    private func memberBlock(_ participants: [RemoteCycleParticipant], total: Int) -> some View {
        let sorted = participants.sorted {
            if $0.cycleTokens != $1.cycleTokens { return $0.cycleTokens > $1.cycleTokens }
            return $0.userName.localizedStandardCompare($1.userName) == .orderedAscending
        }
        let mine = sorted.first(where: \.isSelf)
        let visible: [(member: RemoteCycleParticipant, rank: Int)] = {
            guard sorted.count > 5, !showAllMembers else {
                return sorted.enumerated().map { ($0.element, $0.offset + 1) }
            }
            var indexes = Set(sorted.indices.prefix(5))
            if let mine, let mineIndex = sorted.firstIndex(where: { $0.id == mine.id }) {
                indexes.insert(mineIndex)
            }
            return sorted.enumerated().compactMap { item in
                indexes.contains(item.offset) ? (item.element, item.offset + 1) : nil
            }
        }()
        return VStack(alignment: .leading, spacing: 0) {
            PanelSeparator().padding(.horizontal, -14).padding(.top, 10)
            Text("本期成员 · \(participants.count)")
                .font(.system(size: 11.5))
                .foregroundStyle(palette.muted)
                .padding(.top, 9)
            if participants.isEmpty {
                Text("本期暂无成员用量")
                    .font(.system(size: 12))
                    .foregroundStyle(palette.muted)
                    .frame(maxWidth: .infinity, minHeight: 44)
            } else {
                ForEach(visible, id: \.member.id) { item in
                    CycleMemberRow(member: item.member, rank: item.rank, total: total, palette: palette)
                }
                if sorted.count > 5 {
                    Button {
                        withAnimation(Motion.ease(0.34)) { showAllMembers.toggle() }
                    } label: {
                        HStack(spacing: 6) {
                            Text(showAllMembers ? "收起" : "展开其余 \(sorted.count - visible.count) 人")
                            Image(systemName: "chevron.down")
                                .font(.system(size: 9, weight: .bold))
                                .rotationEffect(.degrees(showAllMembers ? 180 : 0))
                        }
                        .font(.system(size: 12))
                        .foregroundStyle(palette.muted)
                        .frame(maxWidth: .infinity)
                        .padding(.vertical, 7)
                    }
                    .buttonStyle(.plain)
                }
            }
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

    private func shortDate(_ date: Date) -> String {
        let c = UsageCalendar.shanghai.dateComponents([.month, .day, .hour, .minute], from: date)
        return String(format: "%02d/%02d %02d:%02d", c.month ?? 0, c.day ?? 0, c.hour ?? 0, c.minute ?? 0)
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
        default: return value.capitalized
        }
    }

    private func bucketLabel(_ family: String) -> String {
        switch family.lowercased() {
        case "gemini": return "Gemini"
        case "claude_gpt", "3p", "claude", "gpt": return "Claude · GPT"
        default: return "其他"
        }
    }

    private func family(_ value: String) -> ModelFamily {
        switch value.lowercased() {
        case "gemini": return .gemini
        case "claude_gpt", "claude": return .claude
        case "gpt": return .gpt
        default: return .other
        }
    }
}

private struct CycleMemberRow: View {
    let member: RemoteCycleParticipant
    let rank: Int
    let total: Int
    let palette: PanelPalette

    var body: some View {
        let share = total > 0 ? Double(member.cycleTokens) / Double(total) : 0
        let isZero = member.cycleTokens == 0
        VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 6) {
                Text("\(rank)")
                    .font(.system(size: 10.5, design: .monospaced))
                    .foregroundStyle(isZero ? palette.faint : palette.foreground)
                    .frame(width: 14, alignment: .trailing)
                Circle()
                    .strokeBorder(isZero ? palette.faint : palette.memberColor(for: member.userColor), lineWidth: isZero ? 1 : 0)
                    .background(Circle().fill(isZero ? .clear : palette.memberColor(for: member.userColor)))
                    .frame(width: 7, height: 7)
                Text(member.userName)
                    .font(.system(size: 12.5, weight: member.isSelf ? .semibold : .medium))
                    .foregroundStyle(isZero ? palette.faint : palette.foreground)
                    .lineLimit(1)
                if member.isSelf { TagLabel(text: "我", tinted: true) }
                Spacer(minLength: 4)
                Text("占总用量 \(formatPercent(share))")
                    .font(.system(size: 11, weight: .semibold))
                    .foregroundStyle(member.isSelf ? palette.accent : (isZero ? palette.faint : palette.foreground))
                    .monospacedDigit()
            }
            HStack {
                Text("\(TokenFormatter.compact(Decimal(member.cycleTokens))) tokens")
                    .font(.system(size: 11))
                    .foregroundStyle(palette.muted)
                    .monospacedDigit()
                Spacer()
                if let quota = member.shareOfWeeklyQuota, !isZero {
                    Text("占整周 \(formatPercent(quota))")
                        .font(.system(size: 11))
                        .foregroundStyle(palette.faint)
                        .monospacedDigit()
                }
            }
            ShareBar(share: share, tint: palette.memberColor(for: member.userColor), progress: 1)
                .padding(.leading, 29)
                .padding(.top, 5)
                .padding(.bottom, 2)
        }
        .padding(.horizontal, 6)
        .padding(.vertical, 5)
        .background(member.isSelf ? palette.accentSoft.opacity(0.55) : .clear, in: RoundedRectangle(cornerRadius: 6, style: .continuous))
        .contentShape(Rectangle())
        .accessibilityElement(children: .combine)
        .accessibilityLabel("\(member.userName)，本期 \(member.cycleTokens) tokens，占总用量 \(formatPercent(share))\(member.shareOfWeeklyQuota.map { "，占整周 \(formatPercent($0))" } ?? "")")
    }
}
