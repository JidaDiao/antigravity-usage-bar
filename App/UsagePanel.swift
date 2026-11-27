import AppKit
import Charts
import ServiceManagement
import SwiftUI

struct UsagePanel: View {
    private enum Breakdown: String, CaseIterable, Identifiable {
        case model = "模型"
        case source = "来源"

        var id: Self { self }
    }

    let store: UsageStore
    @State private var range = UsageRange.today
    @State private var breakdown = Breakdown.model
    @State private var loginStatus = SMAppService.Status.notRegistered
    @State private var loginError: String?

    private let accent = Color(red: 0.67, green: 0.62, blue: 1)
    private let surface = Color(red: 0.12, green: 0.13, blue: 0.17)
    private let locale = Locale(identifier: "zh_CN")
    private var report: UsageReport? { store.snapshot?.reports[range] }

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            header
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
        .frame(width: 360)
        .background(Color(red: 0.08, green: 0.09, blue: 0.12).ignoresSafeArea())
        .tint(accent)
        .onAppear(perform: updateLoginStatus)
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
                Task { await store.refresh() }
            } label: {
                Image(systemName: "arrow.clockwise")
                    .frame(width: 22, height: 22)
            }
            .buttonStyle(.borderless)
            .disabled(store.isRefreshing)
            .help("刷新用量")
            .accessibilityLabel("刷新用量")
        }
    }

    private func summary(_ usage: UsageSubtotal) -> some View {
        VStack(alignment: .leading, spacing: 11) {
            VStack(alignment: .leading, spacing: 3) {
                Text("总 Token")
                    .font(.caption)
                    .foregroundStyle(.secondary)
                Text(number(usage.tokens.total))
                    .font(.system(size: 32, weight: .semibold, design: .monospaced))
                    .lineLimit(1)
                    .minimumScaleFactor(0.45)
                    .contentTransition(.numericText())
            }
            HStack(alignment: .top, spacing: 12) {
                metric("输入", value: number(usage.tokens.input))
                metric("输出", value: number(usage.tokens.output))
                metric("缓存", value: number(usage.tokens.cache))
            }
            Divider()
            HStack(alignment: .top, spacing: 12) {
                metric("响应次数", value: usage.responses.formatted(.number.locale(locale)))
                metric("缓存占输入", value: usage.tokens.cacheShare.map {
                    $0.formatted(.percent.precision(.fractionLength(1)).locale(locale))
                } ?? "—")
                .help("缓存 ÷（输入 + 缓存）")
            }
        }
        .padding(12)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(surface, in: RoundedRectangle(cornerRadius: 10))
        .overlay(RoundedRectangle(cornerRadius: 10).strokeBorder(.white.opacity(0.065)))
    }

    private func metric(_ label: String, value: String) -> some View {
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
        .accessibilityElement(children: .combine)
    }

    private func breakdownList(_ report: UsageReport) -> some View {
        let groups = breakdown == .model ? report.models : report.sources
        return VStack(alignment: .leading, spacing: 7) {
            Picker("用量明细", selection: $breakdown) {
                ForEach(Breakdown.allCases) { item in
                    Text(item.rawValue).tag(item)
                }
            }
            .pickerStyle(.segmented)
            .labelsHidden()

            if groups.isEmpty {
                Text("暂无用量明细")
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .frame(maxWidth: .infinity, minHeight: 36)
            } else {
                ScrollView {
                    LazyVStack(spacing: 0) {
                        ForEach(groups) { group in
                            groupRow(group, total: report.overall.tokens.total)
                        }
                    }
                    .padding(.trailing, groups.count > 3 ? 10 : 0)
                }
                .frame(height: CGFloat(min(groups.count, 3)) * 44)
            }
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
                Text("\(subtotal.responses.formatted(.number.locale(locale))) 次")
                    .font(.caption2.monospacedDigit())
                    .foregroundStyle(.secondary)
                    .fixedSize()
                Text(number(subtotal.tokens.total))
                    .font(.caption.weight(.semibold).monospacedDigit())
                    .lineLimit(1)
                    .layoutPriority(1)
            }
            GeometryReader { geometry in
                ZStack(alignment: .leading) {
                    Capsule().fill(.white.opacity(0.09))
                    Capsule()
                        .fill(accent)
                        .frame(width: geometry.size.width * NSDecimalNumber(decimal: share).doubleValue)
                }
            }
            .frame(height: 3)
            .accessibilityHidden(true)
        }
        .frame(height: 44)
        .accessibilityElement(children: .combine)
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

    private func number(_ value: Decimal) -> String {
        value.formatted(.number.locale(locale))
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
                        Text(count.formatted(.number.notation(.compactName).locale(Locale(identifier: "zh_CN"))))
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
