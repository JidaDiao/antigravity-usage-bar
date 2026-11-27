import AppKit
import Charts
import ServiceManagement
import SwiftUI

struct UsagePanel: View {
    enum Breakdown: String, CaseIterable, Identifiable {
        case model = "模型"
        case task = "任务"
        case source = "来源"

        var id: Self { self }
    }

    let store: UsageStore
    @State private var range = UsageRange.today
    @State private var breakdown: Breakdown
    @State private var expandedTasks: Set<String>
    @State private var expandedSubagents: Set<String>
    @State private var fullStepTasks: Set<String> = []
    @State private var fullStepSubagents: Set<String> = []
    @State private var loginStatus = SMAppService.Status.notRegistered
    @State private var loginError: String?
    @AppStorage("compactTokenNumbers") private var compactNumbers = true

    init(
        store: UsageStore,
        initialBreakdown: Breakdown = .model,
        initialExpandedTasks: Set<String> = [],
        initialExpandedSubagents: Set<String> = []
    ) {
        self.store = store
        _breakdown = State(initialValue: initialBreakdown)
        _expandedTasks = State(initialValue: initialExpandedTasks)
        _expandedSubagents = State(initialValue: initialExpandedSubagents)
    }

    private let accent = Color(red: 0.67, green: 0.62, blue: 1)
    private let surface = Color(red: 0.12, green: 0.13, blue: 0.17)
    private let locale = Locale(identifier: "zh_CN")
    private var report: UsageReport? { store.snapshot?.reports[range] }

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            header
            accountSection
            Picker("时间范围", selection: $range) {
                ForEach(UsageRange.allCases) { value in
                    Text(value.rawValue).tag(value)
                }
            }
            .pickerStyle(.segmented)
            .labelsHidden()

            if let report {
                summary(report.overall)
                UsageTrend(report: report, range: range, accent: accent)
                breakdownList(report)
                if let snapshot = store.snapshot, snapshot.readFailures > 0 {
                    Label("部分日志读取失败，将自动重试", systemImage: "exclamationmark.triangle")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
            } else {
                HStack(spacing: 8) {
                    ProgressView().controlSize(.small)
                    Text("正在读取本机记录").foregroundStyle(.secondary)
                }
                .frame(maxWidth: .infinity, minHeight: 180)
            }

            Divider()
            footer
        }
        .padding(16)
        .frame(width: 400)
        .background(Color(red: 0.08, green: 0.09, blue: 0.12).ignoresSafeArea())
        .tint(accent)
        .onAppear {
            updateLoginStatus()
            store.setPanelVisible(true)
        }
        .onDisappear {
            store.setPanelVisible(false)
        }
        .onChange(of: range) {
            fullStepTasks.removeAll()
            fullStepSubagents.removeAll()
        }
        .onChange(of: report?.tasks.map(\.id) ?? []) { _, activeTaskIDs in
            let activeSet = Set(activeTaskIDs)
            expandedTasks.formIntersection(activeSet)
            fullStepTasks.formIntersection(activeSet)
            let activeSubagentIDs = Set(report?.tasks.flatMap { $0.subagents.map(\.id) } ?? [])
            expandedSubagents.formIntersection(activeSubagentIDs)
            fullStepSubagents.formIntersection(activeSubagentIDs)
        }
        .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in
            updateLoginStatus()
        }
    }

    private var header: some View {
        HStack {
            Text("Antigravity Usage Bar")
                .font(.headline)
            Spacer()
            Button {
                Task { await store.refresh(forceAccount: true) }
            } label: {
                Image(systemName: "arrow.clockwise")
                    .frame(width: 22, height: 22)
            }
            .buttonStyle(.borderless)
            .disabled(store.isRefreshing)
            .help("刷新用量和账号")
            .accessibilityLabel("刷新用量和账号")
        }
    }

    private var accountSection: some View {
        VStack(alignment: .leading, spacing: 5) {
            Label("登录账号", systemImage: "person.crop.circle")
                .font(.caption.weight(.medium))
            if let accounts = store.appAccounts {
                if accounts.isEmpty {
                    Text("App · 当前账号不可用")
                        .foregroundStyle(.secondary)
                } else {
                    ForEach(accounts, id: \.self) { account in
                        VStack(alignment: .leading, spacing: 2) {
                            Text("App · \(account.name)")
                                .fontWeight(.medium)
                            Text(account.email)
                                .foregroundStyle(.secondary)
                                .textSelection(.enabled)
                        }
                        .accessibilityElement(children: .combine)
                    }
                }
            } else {
                Text("App · 正在读取账号")
                    .foregroundStyle(.secondary)
            }
            Text("CLI · 当前账号不可用")
                .foregroundStyle(.secondary)
        }
        .font(.caption)
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private func summary(_ usage: UsageSubtotal) -> some View {
        VStack(alignment: .leading, spacing: 11) {
            VStack(alignment: .leading, spacing: 3) {
                HStack(alignment: .center) {
                    Text("总 Token")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                    Spacer()
                    Button {
                        compactNumbers.toggle()
                    } label: {
                        Text(compactNumbers ? "K/M" : "精确")
                            .font(.caption2.weight(.medium))
                            .foregroundStyle(.secondary)
                            .padding(.horizontal, 7)
                            .padding(.vertical, 2)
                            .background(.white.opacity(0.07), in: Capsule())
                    }
                    .buttonStyle(.plain)
                    .help(compactNumbers ? "当前为紧凑单位（K/M/B/T），点击切换精确个位" : "当前为精确个位，点击切换紧凑单位（K/M/B/T）")
                }
                HStack(alignment: .firstTextBaseline, spacing: 6) {
                    Text(formatTokens(usage.tokens.total))
                        .font(.system(size: 32, weight: .semibold, design: .monospaced))
                        .lineLimit(1)
                        .minimumScaleFactor(0.45)
                        .contentTransition(.numericText())
                    Text("tokens")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
                .help("总计 \(exactTokensText(usage.tokens.total))")
            }
            HStack(alignment: .top, spacing: 12) {
                metric("输入", value: formatTokens(usage.tokens.input), help: "输入 \(exactTokensText(usage.tokens.input))")
                metric("输出", value: formatTokens(usage.tokens.output), help: "输出 \(exactTokensText(usage.tokens.output))")
                metric("缓存", value: formatTokens(usage.tokens.cache), help: "缓存读取 \(exactTokensText(usage.tokens.cache))")
            }
            Divider()
            HStack(alignment: .top, spacing: 12) {
                metric(
                    "模型调用",
                    value: TokenFormatter.exact(usage.responses),
                    help: usage.userPrompts > 0
                        ? "任务中每轮模型响应总次数（含子任务）；用户提问 \(TokenFormatter.exact(usage.userPrompts)) 次"
                        : "任务中每轮模型响应总次数（含子任务）"
                )
                metric(
                    "工具调用",
                    value: TokenFormatter.exact(usage.toolCalls),
                    help: "模型响应中触发的工具调用总次数"
                )
                metric(
                    "缓存占输入",
                    value: usage.tokens.cacheShare.map {
                        $0.formatted(.percent.precision(.fractionLength(1)).locale(locale))
                    } ?? "—",
                    help: "缓存 ÷（输入 + 缓存）"
                )
            }
        }
        .padding(12)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(surface, in: RoundedRectangle(cornerRadius: 10))
        .overlay(RoundedRectangle(cornerRadius: 10).strokeBorder(.white.opacity(0.065)))
    }

    private func metric(_ label: String, value: String, help: String? = nil) -> some View {
        VStack(alignment: .leading, spacing: 3) {
            Text(label)
                .font(.caption)
                .foregroundStyle(.secondary)
            Text(value)
                .font(.subheadline.weight(.semibold).monospacedDigit())
                .lineLimit(1)
                .minimumScaleFactor(0.55)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .help(help ?? "")
        .accessibilityElement(children: .combine)
    }

    private func breakdownList(_ report: UsageReport) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Picker("用量明细", selection: $breakdown) {
                ForEach(Breakdown.allCases) { item in
                    Text(item.rawValue).tag(item)
                }
            }
            .pickerStyle(.segmented)
            .labelsHidden()

            switch breakdown {
            case .model:
                groupList(report.models, total: report.overall.tokens.total)
            case .source:
                groupList(report.sources, total: report.overall.tokens.total)
            case .task:
                taskList(report.tasks, total: report.overall.tokens.total)
            }
        }
    }

    @ViewBuilder
    private func groupList(_ groups: [UsageGroup], total: Decimal) -> some View {
        if groups.isEmpty {
            Text("暂无用量明细")
                .font(.caption)
                .foregroundStyle(.secondary)
                .frame(maxWidth: .infinity, minHeight: 36)
        } else {
            ScrollView {
                LazyVStack(spacing: 0) {
                    ForEach(groups) { group in
                        groupRow(group, total: total)
                    }
                }
                .padding(.trailing, groups.count > 3 ? 10 : 0)
            }
            .frame(height: CGFloat(min(groups.count, 3)) * 44)
        }
    }

    @ViewBuilder
    private func taskList(_ tasks: [UsageTask], total: Decimal) -> some View {
        if tasks.isEmpty {
            Text("该范围内暂无任务记录")
                .font(.caption)
                .foregroundStyle(.secondary)
                .frame(maxWidth: .infinity, minHeight: 36)
        } else {
            let hasExpanded = tasks.contains { expandedTasks.contains($0.id) }
            let listHeight: CGFloat = hasExpanded ? 270 : min(CGFloat(tasks.count) * 56, 224)
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 6) {
                    ForEach(tasks) { task in
                        taskRow(task, total: total)
                    }
                }
                .padding(.trailing, tasks.count > 3 || hasExpanded ? 8 : 0)
            }
            .frame(height: listHeight)
        }
    }

    private func groupRow(_ group: UsageGroup, total: Decimal) -> some View {
        let subtotal = group.subtotal
        let share = total > 0 ? subtotal.tokens.total / total : 0
        return VStack(alignment: .leading, spacing: 4) {
            HStack(spacing: 10) {
                Text(group.name.isEmpty ? "—" : group.name)
                    .font(.caption.weight(.medium))
                    .lineLimit(2)
                    .help(group.name)
                Spacer(minLength: 2)
                Text("\(TokenFormatter.exact(subtotal.responses)) 次")
                    .font(.caption2.monospacedDigit())
                    .foregroundStyle(.secondary)
                    .fixedSize()
                    .help(
                        subtotal.toolCalls > 0
                            ? "模型调用 \(TokenFormatter.exact(subtotal.responses)) 次 · 工具调用 \(TokenFormatter.exact(subtotal.toolCalls)) 次"
                            : "模型调用 \(TokenFormatter.exact(subtotal.responses)) 次"
                    )
                Text(formatTokens(subtotal.tokens.total))
                    .font(.caption.weight(.semibold).monospacedDigit())
                    .lineLimit(1)
                    .layoutPriority(1)
                    .help(exactTokensText(subtotal.tokens.total))
            }
            progressBar(share: share)
        }
        .frame(height: 44)
        .accessibilityElement(children: .combine)
    }

    private func taskRow(_ task: UsageTask, total: Decimal) -> some View {
        let isExpanded = expandedTasks.contains(task.id)
        let subtotal = task.totalSubtotal
        let share = total > 0 ? subtotal.tokens.total / total : 0

        return VStack(alignment: .leading, spacing: 6) {
            Button {
                if isExpanded {
                    expandedTasks.remove(task.id)
                } else {
                    expandedTasks.insert(task.id)
                }
            } label: {
                VStack(alignment: .leading, spacing: 4) {
                    HStack(spacing: 6) {
                        Image(systemName: isExpanded ? "chevron.down" : "chevron.right")
                            .font(.system(size: 9, weight: .semibold))
                            .foregroundStyle(.secondary)
                            .frame(width: 10)
                        Text(task.displayTitle)
                            .font(.caption.weight(.semibold))
                            .lineLimit(1)
                            .truncationMode(.tail)
                            .help(task.displayTitle)
                        if task.agentName != nil {
                            badge("子任务", tinted: true)
                        }
                        if task.source == .cli {
                            badge("CLI", tinted: false)
                        }
                        Spacer(minLength: 4)
                        Text(formatTokens(subtotal.tokens.total))
                            .font(.caption.weight(.semibold).monospacedDigit())
                            .lineLimit(1)
                            .layoutPriority(1)
                            .help(exactTokensText(subtotal.tokens.total))
                    }
                    HStack(spacing: 6) {
                        Text(taskSubtitle(task))
                            .font(.caption2.monospacedDigit())
                            .foregroundStyle(.secondary)
                            .lineLimit(1)
                        Spacer(minLength: 4)
                        Text(activityTime(task.lastActivityAt))
                            .font(.caption2.monospacedDigit())
                            .foregroundStyle(.tertiary)
                    }
                    .padding(.leading, 16)
                    progressBar(share: share)
                        .padding(.leading, 16)
                }
                .padding(.vertical, 4)
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)

            if isExpanded {
                taskDetail(task)
            }
        }
    }

    private func taskDetail(_ task: UsageTask) -> some View {
        let subtotal = task.totalSubtotal
        let showAll = fullStepTasks.contains(task.id)
        let stepLimit = 25
        let visibleSteps = showAll ? task.steps : Array(task.steps.prefix(stepLimit))

        return VStack(alignment: .leading, spacing: 8) {
            VStack(alignment: .leading, spacing: 3) {
                HStack(spacing: 8) {
                    Text("入 \(formatTokens(subtotal.tokens.input))")
                        .help("输入 \(exactTokensText(subtotal.tokens.input))")
                    Text("出 \(formatTokens(subtotal.tokens.output))")
                        .help("输出 \(exactTokensText(subtotal.tokens.output))")
                    Text("缓 \(formatTokens(subtotal.tokens.cache))")
                        .help("缓存读取 \(exactTokensText(subtotal.tokens.cache))")
                    Spacer(minLength: 2)
                    if let share = subtotal.tokens.cacheShare {
                        Text("缓存 \(share.formatted(.percent.precision(.fractionLength(1)).locale(locale)))")
                    }
                }
                .font(.system(size: 10, design: .monospaced))
                .foregroundStyle(.secondary)

                if let parentTitle = task.parentTitle {
                    Text("所属主任务：\(parentTitle)")
                        .font(.caption2)
                        .foregroundStyle(.tertiary)
                        .lineLimit(1)
                }
            }

            if !task.subagents.isEmpty {
                VStack(alignment: .leading, spacing: 6) {
                    Text("子任务（\(task.subagents.count)）")
                        .font(.caption2.weight(.semibold))
                        .foregroundStyle(.secondary)
                    ForEach(task.subagents) { subagent in
                        subagentSection(subagent)
                    }
                }
            }

            if !task.steps.isEmpty {
                VStack(alignment: .leading, spacing: 6) {
                    Text(task.subagents.isEmpty ? "调用过程（\(task.totalStepCount) 次）" : "主会话调用（\(task.totalStepCount) 次）")
                        .font(.caption2.weight(.semibold))
                        .foregroundStyle(.secondary)
                    ForEach(visibleSteps) { step in
                        stepRow(step)
                    }
                    if !showAll, task.steps.count > stepLimit {
                        Button("显示全部 \(task.steps.count) 次调用") {
                            fullStepTasks.insert(task.id)
                        }
                        .buttonStyle(.link)
                        .font(.caption2)
                    }
                    if showAll, task.totalStepCount > task.steps.count {
                        Text("仅展示最近 \(task.steps.count) / \(task.totalStepCount) 次调用")
                            .font(.caption2)
                            .foregroundStyle(.tertiary)
                    }
                }
            }
        }
        .padding(10)
        .background(Color.white.opacity(0.035), in: RoundedRectangle(cornerRadius: 8))
        .overlay(RoundedRectangle(cornerRadius: 8).strokeBorder(.white.opacity(0.06)))
    }

    private func subagentSection(_ subagent: UsageSubagent) -> some View {
        let isExpanded = expandedSubagents.contains(subagent.id)
        let showAll = fullStepSubagents.contains(subagent.id)
        let stepLimit = 25
        let visibleSteps = showAll ? subagent.steps : Array(subagent.steps.prefix(stepLimit))
        return VStack(alignment: .leading, spacing: 5) {
            Button {
                if isExpanded {
                    expandedSubagents.remove(subagent.id)
                } else {
                    expandedSubagents.insert(subagent.id)
                }
            } label: {
                HStack(spacing: 5) {
                    Image(systemName: isExpanded ? "chevron.down" : "chevron.right")
                        .font(.system(size: 8, weight: .semibold))
                        .foregroundStyle(.secondary)
                        .frame(width: 9)
                    Text(subagent.displayName)
                        .font(.caption2.weight(.semibold))
                        .lineLimit(1)
                    Spacer(minLength: 4)
                    Text(subagentSummary(subagent))
                        .font(.caption2.monospacedDigit())
                        .foregroundStyle(.secondary)
                    Text(formatTokens(subagent.subtotal.tokens.total))
                        .font(.caption2.weight(.semibold).monospacedDigit())
                        .help(exactTokensText(subagent.subtotal.tokens.total))
                }
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)

            if isExpanded {
                VStack(alignment: .leading, spacing: 5) {
                    ForEach(visibleSteps) { step in
                        stepRow(step)
                    }
                    if !showAll, subagent.steps.count > stepLimit {
                        Button("显示全部 \(subagent.steps.count) 次调用") {
                            fullStepSubagents.insert(subagent.id)
                        }
                        .buttonStyle(.link)
                        .font(.caption2)
                    }
                    if showAll, subagent.totalStepCount > subagent.steps.count {
                        Text("仅展示最近 \(subagent.steps.count) / \(subagent.totalStepCount) 次子任务调用")
                            .font(.caption2)
                            .foregroundStyle(.tertiary)
                    }
                }
                .padding(.leading, 12)
            }
        }
        .padding(.leading, 8)
        .overlay(alignment: .leading) {
            Capsule()
                .fill(accent.opacity(0.65))
                .frame(width: 2)
        }
    }

    private func stepRow(_ step: UsageStep) -> some View {
        let toolText = formattedTools(step.toolSummaries)
        return VStack(alignment: .leading, spacing: 2) {
            HStack(spacing: 5) {
                Text(stepTime(step.time))
                    .font(.system(size: 10, design: .monospaced))
                    .foregroundStyle(.secondary)
                if let index = step.stepIndex {
                    Text("#\(index)")
                        .font(.system(size: 10, design: .monospaced))
                        .foregroundStyle(.tertiary)
                }
                Text(step.modelName)
                    .font(.system(size: 10))
                    .foregroundStyle(.secondary)
                    .lineLimit(1)
                    .truncationMode(.middle)
                    .help(step.modelName)
                Spacer(minLength: 4)
                Text(formatTokens(step.tokens.total))
                    .font(.system(size: 10, weight: .semibold, design: .monospaced))
                    .lineLimit(1)
                    .layoutPriority(1)
            }
            HStack(spacing: 8) {
                Text("入 \(formatTokens(step.tokens.input))")
                Text("出 \(formatTokens(step.tokens.output))")
                Text("缓 \(formatTokens(step.tokens.cache))")
            }
            .font(.system(size: 9.5, design: .monospaced))
            .foregroundStyle(.tertiary)

            if !toolText.isEmpty {
                HStack(alignment: .top, spacing: 4) {
                    Image(systemName: "wrench.and.screwdriver")
                        .font(.system(size: 8.5))
                        .foregroundStyle(.secondary)
                        .padding(.top, 1.5)
                    Text(toolText)
                        .font(.system(size: 10))
                        .foregroundStyle(.secondary)
                        .lineLimit(2)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
        }
        .padding(.vertical, 3)
        .padding(.horizontal, 6)
        .background(Color.white.opacity(0.025), in: RoundedRectangle(cornerRadius: 6))
        .help(
            "总计 \(exactTokensText(step.tokens.total))\n" +
            "输入 \(exactTokensText(step.tokens.input)) · 输出 \(exactTokensText(step.tokens.output)) · 缓存 \(exactTokensText(step.tokens.cache))"
        )
    }

    private func progressBar(share: Decimal) -> some View {
        let clamped = max(0, min(1, NSDecimalNumber(decimal: share).doubleValue))
        return GeometryReader { geometry in
            ZStack(alignment: .leading) {
                Capsule().fill(.white.opacity(0.09))
                Capsule()
                    .fill(accent)
                    .frame(width: geometry.size.width * clamped)
            }
        }
        .frame(height: 3)
        .accessibilityHidden(true)
    }

    private func badge(_ text: String, tinted: Bool) -> some View {
        Text(text)
            .font(.system(size: 9, weight: .medium))
            .foregroundStyle(tinted ? accent : .secondary)
            .padding(.horizontal, 5)
            .padding(.vertical, 1)
            .background(
                (tinted ? accent.opacity(0.16) : Color.white.opacity(0.08)),
                in: Capsule()
            )
            .fixedSize()
    }

    private func taskSubtitle(_ task: UsageTask) -> String {
        var parts: [String] = []
        if task.totalSubtotal.userPrompts > 0 {
            parts.append("提问 \(TokenFormatter.exact(task.totalSubtotal.userPrompts))")
        }
        parts.append("调用 \(TokenFormatter.exact(task.totalSubtotal.responses))")
        if task.totalSubtotal.toolCalls > 0 {
            parts.append("工具 \(TokenFormatter.exact(task.totalSubtotal.toolCalls))")
        }
        if !task.subagents.isEmpty {
            parts.append("\(task.subagents.count) 子任务")
        }
        return parts.joined(separator: " · ")
    }

    private func subagentSummary(_ subagent: UsageSubagent) -> String {
        if subagent.subtotal.toolCalls > 0 {
            return "\(subagent.subtotal.responses) 次 · \(subagent.subtotal.toolCalls) 工具"
        }
        return "\(subagent.subtotal.responses) 次"
    }

    private func formattedTools(_ summaries: [UsageToolSummary]) -> String {
        summaries.map { item in
            item.count > 1 ? "\(item.name) ×\(item.count)" : item.name
        }.joined(separator: ", ")
    }

    private func activityTime(_ date: Date) -> String {
        let parts = UsageCalendar.shanghai.dateComponents([.month, .day, .hour, .minute], from: date)
        let hour = String(format: "%02d", parts.hour ?? 0)
        let minute = String(format: "%02d", parts.minute ?? 0)
        if range == .today {
            return "\(hour):\(minute)"
        }
        return "\(parts.month ?? 1)/\(parts.day ?? 1) \(hour):\(minute)"
    }

    private func stepTime(_ date: Date) -> String {
        let parts = UsageCalendar.shanghai.dateComponents([.month, .day, .hour, .minute, .second], from: date)
        let hour = String(format: "%02d", parts.hour ?? 0)
        let minute = String(format: "%02d", parts.minute ?? 0)
        let second = String(format: "%02d", parts.second ?? 0)
        if range == .today {
            return "\(hour):\(minute):\(second)"
        }
        return "\(parts.month ?? 1)/\(parts.day ?? 1) \(hour):\(minute)"
    }

    private var footer: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Toggle("登录时启动", isOn: Binding(
                    get: { loginStatus == .enabled || loginStatus == .requiresApproval },
                    set: setLoginItem
                ))
                .toggleStyle(.switch)
                .controlSize(.small)
                .disabled(loginStatus == .notFound)

                Spacer()
                Button("退出") {
                    NSApplication.shared.terminate(nil)
                }
                .buttonStyle(.borderless)
                .foregroundStyle(.secondary)
            }
            if loginStatus == .requiresApproval {
                Button("在系统设置中允许登录时启动") {
                    SMAppService.openSystemSettingsLoginItems()
                }
                .buttonStyle(.link)
                .font(.caption)
            }
            if let loginError {
                Text(loginError)
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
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

    private func formatTokens(_ value: Decimal) -> String {
        compactNumbers ? TokenFormatter.compact(value) : TokenFormatter.exact(value)
    }

    private func exactTokensText(_ value: Decimal) -> String {
        "\(TokenFormatter.exact(value)) tokens"
    }
}

private struct UsageTrend: View {
    let report: UsageReport
    let range: UsageRange
    let accent: Color

    private let calendar = UsageCalendar.shanghai

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(alignment: .firstTextBaseline) {
                Text("用量走势")
                    .font(.subheadline.weight(.semibold))
                Spacer()
                Text(range == .today ? "每小时 · 上海时间" : "每日 · 上海时间")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
            if let interval = report.chartInterval, !report.series.isEmpty {
                chart(interval)
                    .frame(height: 106)
            } else {
                Text("该范围内暂无响应记录")
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .frame(maxWidth: .infinity, minHeight: 106)
            }
        }
    }

    private func chart(_ interval: Range<Date>) -> some View {
        let peak = report.series.map(\.total).max() ?? 0
        return Chart(report.series) { point in
            BarMark(
                x: .value("时间", point.time, unit: range.chartUnit, calendar: calendar),
                y: .value("Token", NSDecimalNumber(decimal: point.total).doubleValue)
            )
            .foregroundStyle(accent.gradient)
            .cornerRadius(2)
        }
        .chartXScale(domain: interval.lowerBound...interval.upperBound)
        .chartYScale(domain: 0...max(1, NSDecimalNumber(decimal: peak).doubleValue * 1.12))
        .chartXAxis {
            AxisMarks(values: axisDates(interval)) { value in
                AxisValueLabel(centered: false) {
                    if let date = value.as(Date.self) {
                        Text(axisLabel(date)).monospacedDigit()
                    }
                }
            }
        }
        .chartYAxis {
            AxisMarks(position: .leading, values: .automatic(desiredCount: 3)) { value in
                AxisGridLine().foregroundStyle(.white.opacity(0.12))
                AxisValueLabel {
                    if let count = value.as(Double.self) {
                        Text(TokenFormatter.compactAxis(count))
                            .monospacedDigit()
                    }
                }
            }
        }
        .environment(\.calendar, calendar)
        .environment(\.timeZone, calendar.timeZone)
        .accessibilityLabel("Token 用量走势")
    }

    private func axisDates(_ interval: Range<Date>) -> [Date] {
        let units = calendar.dateComponents([range.chartUnit], from: interval.lowerBound, to: interval.upperBound)
        let count = units.value(for: range.chartUnit) ?? 0
        let step = max(1, Int(ceil(Double(count) / 5)))
        return stride(from: 0, to: count, by: step).compactMap {
            calendar.date(byAdding: range.chartUnit, value: $0, to: interval.lowerBound)
        }
    }

    private func axisLabel(_ date: Date) -> String {
        let parts = calendar.dateComponents([.hour, .month, .day], from: date)
        if range == .today {
            return "\(parts.hour ?? 0)时"
        }
        return "\(parts.month ?? 1)/\(parts.day ?? 1)"
    }
}
