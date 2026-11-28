import SwiftUI

// MARK: - Model / source rows

struct GroupRow: View {
    let title: String
    let variant: String?
    let symbol: String
    let tint: Color
    let subtotal: UsageSubtotal
    let total: Decimal
    let compact: Bool
    let index: Int
    let appeared: Bool
    let help: String

    @Environment(\.palette) private var palette

    var body: some View {
        let share = total > 0 ? (subtotal.tokens.total / total).asDouble : 0
        VStack(spacing: 0) {
            HStack(alignment: .top, spacing: 10) {
                IconTile(symbol: symbol, tint: tint)
                VStack(alignment: .leading, spacing: 2) {
                    HStack(spacing: 6) {
                        Text(title)
                            .font(.system(size: 13, weight: .medium))
                            .lineLimit(1)
                            .truncationMode(.tail)
                        if let variant {
                            TagLabel(text: variant)
                        }
                    }
                    Text(PanelText.calls(subtotal))
                        .font(.system(size: 11.5))
                        .foregroundStyle(palette.muted)
                        .monospacedDigit()
                        .lineLimit(1)
                }
                Spacer(minLength: 8)
                VStack(alignment: .trailing, spacing: 2) {
                    Text(formatTokens(subtotal.tokens.total, compact: compact))
                        .font(.system(size: 13, weight: .semibold))
                        .monospacedDigit()
                        .contentTransition(.numericText(value: subtotal.tokens.total.asDouble))
                        .help(exactTokensText(subtotal.tokens.total))
                    Text(formatPercent(share))
                        .font(.system(size: 11.5))
                        .foregroundStyle(palette.faint)
                        .monospacedDigit()
                }
            }
            ShareBar(share: share, tint: tint, progress: appeared ? 1 : 0)
                .padding(.leading, 34)
                .padding(.top, 8)
                .animation(appeared ? Motion.ease(0.6).delay(0.28 + Double(min(index, 10)) * 0.032) : nil, value: appeared)
                .animation(Motion.ease(0.5), value: share)
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 10)
        .contentShape(Rectangle())
        .modifier(HoverHighlight())
        .help(help)
        .entrance(index: index, appeared: appeared)
        .accessibilityElement(children: .combine)
    }
}

// MARK: - Task rows

struct TaskRow: View {
    let task: UsageTask
    let total: Decimal
    let range: UsageRange
    let compact: Bool
    let isExpanded: Bool
    let index: Int
    let appeared: Bool
    @Binding var expandedSubagents: Set<String>
    @Binding var fullSteps: Set<String>
    let onToggle: () -> Void

    @Environment(\.palette) private var palette

    var body: some View {
        let subtotal = task.totalSubtotal
        let share = total > 0 ? (subtotal.tokens.total / total).asDouble : 0
        VStack(spacing: 0) {
            Button(action: onToggle) {
                VStack(spacing: 0) {
                    HStack(alignment: .top, spacing: 10) {
                        Image(systemName: "chevron.right")
                            .font(.system(size: 9, weight: .bold))
                            .foregroundStyle(palette.faint)
                            .rotationEffect(.degrees(isExpanded ? 90 : 0))
                            .frame(width: 24, height: 18)
                        VStack(alignment: .leading, spacing: 2) {
                            HStack(spacing: 6) {
                                Text(task.displayTitle)
                                    .font(.system(size: 13, weight: .medium))
                                    .lineLimit(1)
                                    .truncationMode(.tail)
                                if task.agentName != nil {
                                    TagLabel(text: "子任务", tinted: true)
                                }
                                if task.source == .cli {
                                    TagLabel(text: "CLI")
                                }
                            }
                            Text(PanelText.taskSubtitle(task))
                                .font(.system(size: 11.5))
                                .foregroundStyle(palette.muted)
                                .monospacedDigit()
                                .lineLimit(1)
                        }
                        Spacer(minLength: 8)
                        VStack(alignment: .trailing, spacing: 2) {
                            Text(formatTokens(subtotal.tokens.total, compact: compact))
                                .font(.system(size: 13, weight: .semibold))
                                .monospacedDigit()
                                .contentTransition(.numericText(value: subtotal.tokens.total.asDouble))
                                .help(exactTokensText(subtotal.tokens.total))
                            Text(PanelTime.activity(task.lastActivityAt, range: range))
                                .font(.system(size: 11.5))
                                .foregroundStyle(palette.faint)
                                .monospacedDigit()
                        }
                    }
                    ShareBar(share: share, tint: palette.accent, progress: appeared ? 1 : 0)
                        .padding(.leading, 34)
                        .padding(.top, 8)
                        .animation(appeared ? Motion.ease(0.6).delay(0.28 + Double(min(index, 10)) * 0.032) : nil, value: appeared)
                        .animation(Motion.ease(0.5), value: share)
                }
                .padding(.horizontal, 12)
                .padding(.vertical, 10)
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .modifier(HoverHighlight())
            .help(task.displayTitle)
            .accessibilityValue(isExpanded ? "已展开" : "已收起")

            if isExpanded {
                TaskDetail(
                    task: task,
                    range: range,
                    compact: compact,
                    expandedSubagents: $expandedSubagents,
                    fullSteps: $fullSteps
                )
                .transition(.opacity.combined(with: .offset(y: -4)))
            }
        }
        .background(isExpanded ? palette.hover : .clear)
        .entrance(index: index, appeared: appeared)
    }
}

private struct TaskDetail: View {
    let task: UsageTask
    let range: UsageRange
    let compact: Bool
    @Binding var expandedSubagents: Set<String>
    @Binding var fullSteps: Set<String>

    @Environment(\.palette) private var palette
    private let stepLimit = 5

    var body: some View {
        let tokens = task.totalSubtotal.tokens
        VStack(alignment: .leading, spacing: 0) {
            CompositionBar(tokens: tokens, height: 4)
            HStack(spacing: 10) {
                pair("入", tokens.input, help: "输入")
                pair("出", tokens.output, help: "输出")
                pair("缓", tokens.cache, help: "缓存读取")
                Spacer(minLength: 4)
                if let share = tokens.cacheShare {
                    Text("缓存 \(formatPercent(share.asDouble))")
                        .help("缓存 ÷（输入 + 缓存）")
                }
            }
            .font(.system(size: 11))
            .foregroundStyle(palette.muted)
            .monospacedDigit()
            .padding(.top, 6)

            if let parentTitle = task.parentTitle {
                Text("所属主任务：\(parentTitle)")
                    .font(.system(size: 11))
                    .foregroundStyle(palette.faint)
                    .lineLimit(1)
                    .padding(.top, 6)
            }

            if !task.subagents.isEmpty {
                sectionTitle("子任务 · \(task.subagents.count)")
                ForEach(task.subagents) { subagent in
                    SubagentRow(
                        subagent: subagent,
                        range: range,
                        compact: compact,
                        isExpanded: expandedSubagents.contains(subagent.id),
                        showAll: fullSteps.contains(subagent.id),
                        stepLimit: stepLimit,
                        onToggle: {
                            withAnimation(Motion.ease(0.3)) {
                                if expandedSubagents.contains(subagent.id) {
                                    expandedSubagents.remove(subagent.id)
                                } else {
                                    expandedSubagents.insert(subagent.id)
                                }
                            }
                        },
                        onShowAll: { fullSteps.insert(subagent.id) }
                    )
                }
            }

            if !task.steps.isEmpty {
                sectionTitle(
                    task.subagents.isEmpty
                        ? "调用过程 · 共 \(TokenFormatter.exact(task.totalStepCount)) 次"
                        : "主会话调用 · 共 \(TokenFormatter.exact(task.totalStepCount)) 次"
                )
                StepList(
                    steps: task.steps,
                    totalCount: task.totalStepCount,
                    range: range,
                    compact: compact,
                    showAll: fullSteps.contains(task.id),
                    limit: stepLimit,
                    onShowAll: { fullSteps.insert(task.id) }
                )
            }
        }
        .padding(.leading, 46)
        .padding(.trailing, 12)
        .padding(.top, 2)
        .padding(.bottom, 12)
    }

    private func pair(_ label: String, _ value: Decimal, help: String) -> some View {
        HStack(spacing: 3) {
            Text(label)
            Text(TokenFormatter.compact(value))
                .fontWeight(.medium)
                .foregroundStyle(palette.secondary)
        }
        .help("\(help) \(exactTokensText(value))")
    }

    private func sectionTitle(_ text: String) -> some View {
        Text(text)
            .font(.system(size: 11, weight: .semibold))
            .foregroundStyle(palette.secondary)
            .padding(.top, 12)
            .padding(.bottom, 4)
    }
}

private struct SubagentRow: View {
    let subagent: UsageSubagent
    let range: UsageRange
    let compact: Bool
    let isExpanded: Bool
    let showAll: Bool
    let stepLimit: Int
    let onToggle: () -> Void
    let onShowAll: () -> Void

    @Environment(\.palette) private var palette

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            Button(action: onToggle) {
                HStack(spacing: 6) {
                    Image(systemName: "chevron.right")
                        .font(.system(size: 8, weight: .bold))
                        .foregroundStyle(palette.faint)
                        .rotationEffect(.degrees(isExpanded ? 90 : 0))
                        .frame(width: 10)
                    Circle().fill(palette.accent).frame(width: 6, height: 6)
                    Text(subagent.displayName)
                        .font(.system(size: 12, weight: .medium))
                        .lineLimit(1)
                    Spacer(minLength: 4)
                    Text(summary)
                        .font(.system(size: 11))
                        .foregroundStyle(palette.muted)
                        .monospacedDigit()
                    Text(formatTokens(subagent.subtotal.tokens.total, compact: compact))
                        .font(.system(size: 12, weight: .semibold))
                        .monospacedDigit()
                        .frame(minWidth: 44, alignment: .trailing)
                        .help(exactTokensText(subagent.subtotal.tokens.total))
                }
                .padding(.vertical, 5)
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)

            if isExpanded {
                StepList(
                    steps: subagent.steps,
                    totalCount: subagent.totalStepCount,
                    range: range,
                    compact: compact,
                    showAll: showAll,
                    limit: stepLimit,
                    onShowAll: onShowAll
                )
                .padding(.leading, 16)
                .padding(.bottom, 4)
                .transition(.opacity)
            }
        }
    }

    private var summary: String {
        let subtotal = subagent.subtotal
        if subtotal.toolCalls > 0 {
            return "\(TokenFormatter.exact(subtotal.responses)) 次 · \(TokenFormatter.exact(subtotal.toolCalls)) 工具"
        }
        return "\(TokenFormatter.exact(subtotal.responses)) 次"
    }
}

private struct StepList: View {
    let steps: [UsageStep]
    let totalCount: Int
    let range: UsageRange
    let compact: Bool
    let showAll: Bool
    let limit: Int
    let onShowAll: () -> Void

    @Environment(\.palette) private var palette

    var body: some View {
        let visible = showAll ? steps : Array(steps.prefix(limit))
        VStack(alignment: .leading, spacing: 0) {
            VStack(alignment: .leading, spacing: 0) {
                ForEach(Array(visible.enumerated()), id: \.element.id) { index, step in
                    StepRow(step: step, isLatest: index == 0, range: range, compact: compact)
                }
            }
            .padding(.leading, 12)
            .background(alignment: .leading) {
                Rectangle()
                    .fill(palette.line)
                    .frame(width: 1)
                    .padding(.vertical, 9)
                    .offset(x: 2.5)
            }

            if !showAll, steps.count > limit {
                Button("显示全部 \(steps.count) 次调用") {
                    withAnimation(Motion.ease(0.3)) { onShowAll() }
                }
                .buttonStyle(PanelLinkButtonStyle())
            }
            if showAll, totalCount > steps.count {
                Text("仅展示最近 \(steps.count) / \(TokenFormatter.exact(totalCount)) 次调用")
                    .font(.system(size: 11))
                    .foregroundStyle(palette.faint)
                    .padding(.top, 4)
            }
        }
    }
}

private struct StepRow: View {
    let step: UsageStep
    let isLatest: Bool
    let range: UsageRange
    let compact: Bool

    @Environment(\.palette) private var palette

    var body: some View {
        let name = ModelDisplayName(id: step.model)
        let tools = step.toolSummaries
            .map { $0.count > 1 ? "\($0.name) ×\($0.count)" : $0.name }
            .joined(separator: ", ")
        VStack(alignment: .leading, spacing: 2) {
            HStack(alignment: .firstTextBaseline, spacing: 6) {
                Text(PanelTime.step(step.time, range: range))
                    .font(.system(size: 10.5, design: .monospaced))
                    .foregroundStyle(palette.muted)
                if let index = step.stepIndex {
                    Text("#\(index)")
                        .font(.system(size: 10.5, design: .monospaced))
                        .foregroundStyle(palette.faint)
                }
                Text(name.variant.map { "\(name.name) · \($0)" } ?? name.name)
                    .font(.system(size: 11.5))
                    .foregroundStyle(palette.secondary)
                    .lineLimit(1)
                    .truncationMode(.middle)
                    .help(step.modelName)
                Spacer(minLength: 4)
                Text(formatTokens(step.tokens.total, compact: compact))
                    .font(.system(size: 11.5, weight: .semibold))
                    .monospacedDigit()
                    .lineLimit(1)
                    .layoutPriority(1)
            }
            Text("入 \(TokenFormatter.compact(step.tokens.input)) · 出 \(TokenFormatter.compact(step.tokens.output)) · 缓 \(TokenFormatter.compact(step.tokens.cache))")
                .font(.system(size: 10.5))
                .foregroundStyle(palette.faint)
                .monospacedDigit()
                .lineLimit(1)
            if !tools.isEmpty {
                HStack(alignment: .top, spacing: 4) {
                    Image(systemName: "wrench.and.screwdriver")
                        .font(.system(size: 8.5))
                        .foregroundStyle(palette.faint)
                        .padding(.top, 2)
                    Text(tools)
                        .font(.system(size: 10.5, design: .monospaced))
                        .foregroundStyle(palette.muted)
                        .lineLimit(2)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
        }
        .padding(.vertical, 5)
        .frame(maxWidth: .infinity, alignment: .leading)
        .overlay(alignment: .topLeading) {
            Circle()
                .fill(isLatest ? palette.accentSoft : palette.card)
                .overlay(Circle().strokeBorder(isLatest ? palette.accent : palette.faint, lineWidth: 1.5))
                .frame(width: 6, height: 6)
                .offset(x: -12, y: 10)
        }
        .help(
            "总计 \(exactTokensText(step.tokens.total))\n" +
            "输入 \(exactTokensText(step.tokens.input)) · 输出 \(exactTokensText(step.tokens.output)) · 缓存 \(exactTokensText(step.tokens.cache))"
        )
    }
}

// MARK: - Text helpers

enum PanelText {
    static func calls(_ subtotal: UsageSubtotal) -> String {
        if subtotal.toolCalls > 0 {
            return "\(TokenFormatter.exact(subtotal.responses)) 次调用 · \(TokenFormatter.exact(subtotal.toolCalls)) 次工具"
        }
        return "\(TokenFormatter.exact(subtotal.responses)) 次调用"
    }

    static func taskSubtitle(_ task: UsageTask) -> String {
        let subtotal = task.totalSubtotal
        var parts: [String] = []
        if subtotal.userPrompts > 0 {
            parts.append("提问 \(TokenFormatter.exact(subtotal.userPrompts))")
        }
        parts.append("调用 \(TokenFormatter.exact(subtotal.responses))")
        if subtotal.toolCalls > 0 {
            parts.append("工具 \(TokenFormatter.exact(subtotal.toolCalls))")
        }
        if !task.subagents.isEmpty {
            parts.append("\(task.subagents.count) 个子任务")
        }
        return parts.joined(separator: " · ")
    }
}

enum PanelTime {
    private static let calendar = UsageCalendar.shanghai

    static func activity(_ date: Date, range: UsageRange) -> String {
        let parts = calendar.dateComponents([.month, .day, .hour, .minute], from: date)
        let time = String(format: "%02d:%02d", parts.hour ?? 0, parts.minute ?? 0)
        return range == .today ? time : "\(parts.month ?? 1)/\(parts.day ?? 1) \(time)"
    }

    static func step(_ date: Date, range: UsageRange) -> String {
        let parts = calendar.dateComponents([.month, .day, .hour, .minute, .second], from: date)
        if range == .today {
            return String(format: "%02d:%02d:%02d", parts.hour ?? 0, parts.minute ?? 0, parts.second ?? 0)
        }
        return "\(parts.month ?? 1)/\(parts.day ?? 1) " + String(format: "%02d:%02d", parts.hour ?? 0, parts.minute ?? 0)
    }
}
