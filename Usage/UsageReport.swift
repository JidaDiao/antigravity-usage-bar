import Foundation

enum UsageCalendar {
    static let shanghai: Calendar = {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = TimeZone(identifier: "Asia/Shanghai")
            ?? TimeZone(secondsFromGMT: 8 * 3600)
            ?? .gmt
        calendar.locale = Locale(identifier: "zh_CN")
        return calendar
    }()

    static func startOfISOWeek(for date: Date) -> Date {
        let day = shanghai.component(.weekday, from: date)
        let daysFromMonday = (day + 5) % 7
        return shanghai.date(byAdding: .day, value: -daysFromMonday, to: shanghai.startOfDay(for: date))
            ?? shanghai.startOfDay(for: date)
    }
}

enum UsageRange: String, CaseIterable, Identifiable, Sendable {
    case cycle = "本期"
    case today = "今天"
    case last24Hours = "24h"
    case week = "7 天"
    case month = "30 天"
    case all = "全部"

    var id: Self { self }
    var isHourly: Bool { self == .today || self == .last24Hours }
    var chartUnit: Calendar.Component { isHourly ? .hour : .day }

    func interval(containing now: Date, calendar: Calendar, cycleStart: Date? = nil) -> Range<Date>? {
        let today = calendar.startOfDay(for: now)
        let daysBack: Int
        switch self {
        case .cycle:
            let start = cycleStart ?? UsageCalendar.startOfISOWeek(for: now)
            let end = now.addingTimeInterval(1)
            return start < end ? start..<end : nil
        case .today: daysBack = 0
        case .last24Hours:
            guard let currentHour = calendar.dateInterval(of: .hour, for: now)?.start,
                  let start = calendar.date(byAdding: .hour, value: -23, to: currentHour),
                  let end = calendar.date(byAdding: .hour, value: 1, to: currentHour),
                  start < end else {
                return nil
            }
            return start..<end
        case .week: daysBack = 6
        case .month: daysBack = 29
        case .all: return nil
        }
        guard let start = calendar.date(byAdding: .day, value: -daysBack, to: today),
              let end = calendar.date(byAdding: .day, value: 1, to: today),
              start < end else {
            return nil
        }
        return start..<end
    }
}

struct UsageSubtotal: Equatable, Sendable {
    var tokens = TokenCounts()
    var responses = 0
    var toolCalls = 0
    var userPrompts = 0

    mutating func add(_ counts: TokenCounts, toolCalls: Int = 0) {
        tokens += counts
        responses += 1
        self.toolCalls += toolCalls
    }

    mutating func merge(_ other: UsageSubtotal) {
        tokens += other.tokens
        responses += other.responses
        toolCalls += other.toolCalls
        userPrompts += other.userPrompts
    }
}

struct UsageGroup: Identifiable, Equatable, Sendable {
    let id: String?
    let subtotal: UsageSubtotal

    var name: String { id ?? "未知模型" }
}

struct UsagePoint: Identifiable, Equatable, Sendable {
    let time: Date
    let total: Decimal

    var id: Date { time }
}

struct UsageToolSummary: Identifiable, Equatable, Sendable {
    let name: String
    let count: Int

    var id: String { name }
}

struct UsageStep: Identifiable, Equatable, Sendable {
    let id: String
    let time: Date
    let stepIndex: Int?
    let model: String?
    let tokens: TokenCounts
    let toolCalls: [String]

    var modelName: String { model ?? "未知模型" }

    var toolSummaries: [UsageToolSummary] {
        var counts: [String: Int] = [:]
        var order: [String] = []
        for tool in toolCalls {
            if counts[tool] == nil {
                order.append(tool)
            }
            counts[tool, default: 0] += 1
        }
        return order.map { UsageToolSummary(name: $0, count: counts[$0] ?? 1) }
    }
}

struct UsageSubagent: Identifiable, Equatable, Sendable {
    let id: String
    let source: UsageSource
    let sessionID: String
    let displayName: String
    let title: String?
    let agentName: String?
    let subtotal: UsageSubtotal
    let steps: [UsageStep]
    let totalStepCount: Int
    let lastActivityAt: Date
}

struct UsageTask: Identifiable, Equatable, Sendable {
    let id: String
    let source: UsageSource
    let sessionID: String
    let displayTitle: String
    let agentName: String?
    let parentTitle: String?
    let directSubtotal: UsageSubtotal
    let totalSubtotal: UsageSubtotal
    let steps: [UsageStep]
    let totalStepCount: Int
    let subagents: [UsageSubagent]
    let lastActivityAt: Date
}

struct UsageReport: Equatable, Sendable {
    static let maxStoredSteps = 200

    let range: UsageRange
    let cycleStart: Date?
    let overall: UsageSubtotal
    let models: [UsageGroup]
    let sources: [UsageGroup]
    let tasks: [UsageTask]
    let series: [UsagePoint]
    let chartInterval: Range<Date>?
    /// Per-bucket subtotals keyed by bucket start (hour for today, day otherwise); drives chart hover details.
    let bucketSubtotals: [Date: UsageSubtotal]
    let precomputedChart: UsageChart
    private let precomputedChartHourInterval: Range<Date>?

    private struct SessionAccumulator {
        let key: SessionKey
        var subtotal = UsageSubtotal()
        var steps: [(sequence: Int, step: UsageStep)] = []
        var lastActivityAt: Date
    }

    init(
        responses: [UsageResponse],
        userInputs: [UsageUserInput] = [],
        sessionMetadata: [SessionKey: SessionMetadata] = [:],
        range: UsageRange,
        now: Date,
        cycleStart: Date? = nil
    ) {
        let calendar = UsageCalendar.shanghai
        let resolvedCycleStart = range == .cycle
            ? (cycleStart ?? UsageCalendar.startOfISOWeek(for: now))
            : cycleStart
        let interval = range.interval(containing: now, calendar: calendar, cycleStart: resolvedCycleStart)
        var overall = UsageSubtotal()
        var models: [String?: UsageSubtotal] = [:]
        var sources: [String?: UsageSubtotal] = [:]
        var buckets: [Date: UsageSubtotal] = [:]
        var sessions: [SessionKey: SessionAccumulator] = [:]
        var sessionPrompts: [SessionKey: Int] = [:]

        for input in userInputs where interval?.contains(input.time) ?? true {
            overall.userPrompts += 1
            let key = SessionKey(source: input.source, sessionID: input.sessionID)
            sessionPrompts[key, default: 0] += 1
        }

        for (sequence, response) in responses.enumerated() where interval?.contains(response.time) ?? true {
            let toolCount = response.toolCalls.count
            overall.add(response.tokens, toolCalls: toolCount)
            models[response.model, default: UsageSubtotal()].add(response.tokens, toolCalls: toolCount)
            sources[response.source.rawValue, default: UsageSubtotal()].add(response.tokens, toolCalls: toolCount)
            let component: Calendar.Component = Self.chartUnit(for: range, now: now, cycleStart: resolvedCycleStart) == .hour ? .hour : .day
            if let start = calendar.dateInterval(of: component, for: response.time)?.start {
                buckets[start, default: UsageSubtotal()].add(response.tokens, toolCalls: toolCount)
            }

            let key = SessionKey(source: response.source, sessionID: response.sessionID)
            let stepID = "\(response.source.rawValue):\(response.sessionID):\(response.stepIndex ?? sequence):\(sequence)"
            let step = UsageStep(
                id: stepID,
                time: response.time,
                stepIndex: response.stepIndex,
                model: response.model,
                tokens: response.tokens,
                toolCalls: response.toolCalls
            )
            if var existing = sessions[key] {
                existing.subtotal.add(response.tokens, toolCalls: toolCount)
                existing.steps.append((sequence, step))
                if response.time > existing.lastActivityAt {
                    existing.lastActivityAt = response.time
                }
                sessions[key] = existing
            } else {
                var accumulator = SessionAccumulator(
                    key: key,
                    subtotal: UsageSubtotal(),
                    steps: [(sequence, step)],
                    lastActivityAt: response.time
                )
                accumulator.subtotal.add(response.tokens, toolCalls: toolCount)
                sessions[key] = accumulator
            }
        }

        for (key, promptCount) in sessionPrompts {
            sessions[key]?.subtotal.userPrompts = promptCount
        }

        self.range = range
        self.cycleStart = resolvedCycleStart
        self.overall = overall
        self.models = Self.sortedGroups(models)
        self.sources = Self.sortedGroups(sources)
        self.tasks = Self.buildTasks(sessions: sessions, metadata: sessionMetadata)
        bucketSubtotals = buckets
        series = buckets.map { UsagePoint(time: $0.key, total: $0.value.tokens.total) }.sorted { $0.time < $1.time }
        let resolvedChartInterval: Range<Date>?
        if let interval {
            resolvedChartInterval = interval
        } else if let first = series.first,
                  let last = series.last,
                  let end = calendar.date(byAdding: .day, value: 1, to: last.time),
                  first.time < end {
            resolvedChartInterval = first.time..<end
        } else {
            resolvedChartInterval = nil
        }
        chartInterval = resolvedChartInterval
        precomputedChartHourInterval = calendar.dateInterval(of: .hour, for: now).flatMap { interval in
            interval.start < interval.end ? (interval.start..<interval.end) : nil
        }
        precomputedChart = Self.buildChart(
            range: range,
            chartInterval: resolvedChartInterval,
            bucketSubtotals: buckets,
            now: now,
            calendar: calendar,
            cycleStart: resolvedCycleStart
        )
    }

    private static func sortedGroups(_ groups: [String?: UsageSubtotal]) -> [UsageGroup] {
        groups.map { UsageGroup(id: $0.key, subtotal: $0.value) }.sorted { lhs, rhs in
            let left = lhs.subtotal.tokens.total
            let right = rhs.subtotal.tokens.total
            if left != right { return left > right }
            if lhs.name != rhs.name { return lhs.name < rhs.name }
            return lhs.id == nil && rhs.id != nil
        }
    }

    private static func buildTasks(
        sessions: [SessionKey: SessionAccumulator],
        metadata: [SessionKey: SessionMetadata]
    ) -> [UsageTask] {
        var childrenByRoot: [SessionKey: [SessionKey]] = [:]
        var rootKeys: [SessionKey] = []

        for key in sessions.keys {
            if let root = highestActiveAncestor(of: key, activeSessions: sessions, metadata: metadata) {
                childrenByRoot[root, default: []].append(key)
            } else {
                rootKeys.append(key)
            }
        }

        return rootKeys.compactMap { rootKey -> UsageTask? in
            guard let root = sessions[rootKey] else { return nil }
            let meta = metadata[rootKey]
            let (rootSteps, rootTotalSteps) = sortedSteps(root.steps)
            var totalSubtotal = root.subtotal
            var lastActivityAt = root.lastActivityAt

            let subagents: [UsageSubagent] = (childrenByRoot[rootKey] ?? []).compactMap { childKey in
                guard let child = sessions[childKey] else { return nil }
                let childMeta = metadata[childKey]
                totalSubtotal.merge(child.subtotal)
                if child.lastActivityAt > lastActivityAt {
                    lastActivityAt = child.lastActivityAt
                }
                let displayName = childMeta?.agentName
                    ?? childMeta?.title
                    ?? shortSessionLabel(childKey.sessionID)
                let (childSteps, childTotalSteps) = sortedSteps(child.steps)
                return UsageSubagent(
                    id: "\(childKey.source.rawValue):\(childKey.sessionID)",
                    source: childKey.source,
                    sessionID: childKey.sessionID,
                    displayName: displayName,
                    title: childMeta?.title,
                    agentName: childMeta?.agentName,
                    subtotal: child.subtotal,
                    steps: childSteps,
                    totalStepCount: childTotalSteps,
                    lastActivityAt: child.lastActivityAt
                )
            }.sorted { lhs, rhs in
                if lhs.lastActivityAt != rhs.lastActivityAt { return lhs.lastActivityAt > rhs.lastActivityAt }
                if lhs.subtotal.tokens.total != rhs.subtotal.tokens.total {
                    return lhs.subtotal.tokens.total > rhs.subtotal.tokens.total
                }
                return lhs.id < rhs.id
            }

            let parentTitle: String?
            if let parentID = meta?.parentSessionID {
                parentTitle = metadata[SessionKey(source: rootKey.source, sessionID: parentID)]?.title
            } else {
                parentTitle = nil
            }

            let standaloneAgentName = meta?.parentSessionID != nil ? meta?.agentName : nil
            let displayTitle: String
            if let title = meta?.title {
                displayTitle = title
            } else if let agentName = meta?.agentName {
                displayTitle = "子任务 · \(agentName)"
            } else {
                displayTitle = shortSessionLabel(rootKey.sessionID)
            }

            return UsageTask(
                id: "\(rootKey.source.rawValue):\(rootKey.sessionID)",
                source: rootKey.source,
                sessionID: rootKey.sessionID,
                displayTitle: displayTitle,
                agentName: standaloneAgentName,
                parentTitle: parentTitle,
                directSubtotal: root.subtotal,
                totalSubtotal: totalSubtotal,
                steps: rootSteps,
                totalStepCount: rootTotalSteps,
                subagents: subagents,
                lastActivityAt: lastActivityAt
            )
        }.sorted { lhs, rhs in
            if lhs.lastActivityAt != rhs.lastActivityAt { return lhs.lastActivityAt > rhs.lastActivityAt }
            if lhs.totalSubtotal.tokens.total != rhs.totalSubtotal.tokens.total {
                return lhs.totalSubtotal.tokens.total > rhs.totalSubtotal.tokens.total
            }
            return lhs.id < rhs.id
        }
    }

    private static func highestActiveAncestor(
        of key: SessionKey,
        activeSessions: [SessionKey: SessionAccumulator],
        metadata: [SessionKey: SessionMetadata]
    ) -> SessionKey? {
        var visited: Set<String> = [key.sessionID]
        var currentID = key.sessionID
        var foundAncestor: SessionKey?

        while let parentID = metadata[SessionKey(source: key.source, sessionID: currentID)]?.parentSessionID,
              visited.insert(parentID).inserted {
            let parentKey = SessionKey(source: key.source, sessionID: parentID)
            if activeSessions[parentKey] != nil {
                foundAncestor = parentKey
            }
            currentID = parentID
        }
        return foundAncestor
    }

    private static func sortedSteps(_ entries: [(sequence: Int, step: UsageStep)]) -> ([UsageStep], Int) {
        let ordered = entries.sorted { lhs, rhs in
            if lhs.step.time != rhs.step.time { return lhs.step.time > rhs.step.time }
            let leftIndex = lhs.step.stepIndex ?? -1
            let rightIndex = rhs.step.stepIndex ?? -1
            if leftIndex != rightIndex { return leftIndex > rightIndex }
            return lhs.sequence > rhs.sequence
        }
        return (Array(ordered.prefix(maxStoredSteps).map(\.step)), ordered.count)
    }

    private static func shortSessionLabel(_ sessionID: String) -> String {
        guard !sessionID.isEmpty else { return "未命名会话" }
        let prefix = String(sessionID.prefix(8))
        return "会话 \(prefix)"
    }
}

enum UsageChartUnit: Sendable {
    case hour
    case day
    case week
}

struct UsageChartBucket: Identifiable, Equatable, Sendable {
    let start: Date
    let end: Date
    let subtotal: UsageSubtotal
    let isCurrent: Bool
    let isFuture: Bool

    var id: Date { start }
}

struct UsageChart: Equatable, Sendable {
    let unit: UsageChartUnit
    let buckets: [UsageChartBucket]

    static let empty = UsageChart(unit: .day, buckets: [])
}

struct UsageChartAxisScale: Equatable, Sendable {
    let top: Double
    let topLabel: String
    let midLabel: String

    /// Computes clean top/mid Y-axis bounds and labels for integer token counts.
    /// Empty charts omit numeric labels instead of showing misleading `1` / `1`, and small positive
    /// peaks snap to even integers so `top` and `top / 2` never round to the same label.
    static func resolve(peak: Double) -> UsageChartAxisScale {
        guard peak > 0, peak.isFinite else {
            return UsageChartAxisScale(top: 0, topLabel: "", midLabel: "")
        }
        let padded = peak * 1.06
        let top = niceMax(padded.isFinite ? padded : peak)
        let topLabel = TokenFormatter.compactAxis(top)
        let rawMidLabel = TokenFormatter.compactAxis(top / 2)
        let midLabel = rawMidLabel == topLabel ? "" : rawMidLabel
        return UsageChartAxisScale(top: top, topLabel: topLabel, midLabel: midLabel)
    }

    static func niceMax(_ value: Double) -> Double {
        guard value > 0, value.isFinite else { return 0 }
        if value < 10 {
            return [2.0, 4.0, 6.0, 8.0, 10.0].first { value <= $0 } ?? 10.0
        }
        if value < 100 {
            return [10.0, 12.0, 16.0, 20.0, 24.0, 30.0, 40.0, 50.0, 60.0, 80.0, 100.0].first { value <= $0 } ?? 100.0
        }
        let exponent = pow(10, floor(log10(value)))
        let mantissa = value / exponent
        let step = [1.0, 1.2, 1.5, 2.0, 2.5, 3.0, 4.0, 5.0, 6.0, 8.0, 10.0].first { mantissa <= $0 } ?? 10.0
        let scaled = step * exponent
        return scaled.isFinite ? scaled : value
    }
}

extension UsageReport {
    /// Beyond this many days the "all" range switches to weekly bars so each bar stays readable.
    static let maxDailyChartBuckets = 45
    private static let maxChartBuckets = 400

    static func chartUnit(for range: UsageRange, now: Date, cycleStart: Date?) -> UsageChartUnit {
        guard range == .cycle else { return range.isHourly ? .hour : .day }
        let elapsed = cycleStart.map { max(0, now.timeIntervalSince($0)) } ?? 0
        return elapsed <= 48 * 60 * 60 ? .hour : .day
    }

    /// Continuous buckets across the chart interval, including empty and future slots.
    func chart(range: UsageRange, now: Date, calendar: Calendar = UsageCalendar.shanghai) -> UsageChart {
        if range == self.range,
           calendar == UsageCalendar.shanghai,
           let hourInterval = precomputedChartHourInterval,
           hourInterval.contains(now) {
            return precomputedChart
        }
        return Self.buildChart(
            range: range,
            chartInterval: chartInterval,
            bucketSubtotals: bucketSubtotals,
            now: now,
            calendar: calendar,
            cycleStart: cycleStart
        )
    }

    private static func buildChart(
        range: UsageRange,
        chartInterval: Range<Date>?,
        bucketSubtotals: [Date: UsageSubtotal],
        now: Date,
        calendar: Calendar,
        cycleStart: Date?
    ) -> UsageChart {
        guard let interval = chartInterval else { return .empty }

        var unit = Self.chartUnit(for: range, now: now, cycleStart: cycleStart)
        var lowerBound = interval.lowerBound
        if unit == .day,
           let days = calendar.dateComponents([.day], from: interval.lowerBound, to: interval.upperBound).day,
           days > Self.maxDailyChartBuckets,
           let weekStart = calendar.dateInterval(of: .weekOfYear, for: interval.lowerBound)?.start {
            unit = .week
            lowerBound = weekStart
        }

        let component: Calendar.Component
        switch unit {
        case .hour: component = .hour
        case .day: component = .day
        case .week: component = .weekOfYear
        }

        lowerBound = calendar.dateInterval(of: component, for: lowerBound)?.start ?? lowerBound

        let entries = bucketSubtotals.sorted { $0.key < $1.key }
        var entryIndex = 0
        while entryIndex < entries.count, entries[entryIndex].key < lowerBound {
            entryIndex += 1
        }
        var buckets: [UsageChartBucket] = []
        var cursor = lowerBound
        while cursor < interval.upperBound,
              buckets.count < Self.maxChartBuckets,
              let next = calendar.date(byAdding: component, value: 1, to: cursor),
              next > cursor {
            var subtotal = UsageSubtotal()
            while entryIndex < entries.count, entries[entryIndex].key < next {
                subtotal.merge(entries[entryIndex].value)
                entryIndex += 1
            }
            buckets.append(UsageChartBucket(
                start: cursor,
                end: next,
                subtotal: subtotal,
                isCurrent: cursor <= now && now < next,
                isFuture: cursor > now
            ))
            cursor = next
        }
        return UsageChart(unit: unit, buckets: buckets)
    }
}
