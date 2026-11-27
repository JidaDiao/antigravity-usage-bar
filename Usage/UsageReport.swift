import Foundation

enum UsageCalendar {
    static let shanghai: Calendar = {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = TimeZone(identifier: "Asia/Shanghai")!
        calendar.locale = Locale(identifier: "zh_CN")
        return calendar
    }()
}

enum UsageRange: String, CaseIterable, Identifiable, Sendable {
    case today = "今天"
    case week = "7 天"
    case month = "30 天"
    case all = "全部"

    var id: Self { self }
    var chartUnit: Calendar.Component { self == .today ? .hour : .day }

    func interval(containing now: Date, calendar: Calendar) -> Range<Date>? {
        let today = calendar.startOfDay(for: now)
        let daysBack: Int
        switch self {
        case .today: daysBack = 0
        case .week: daysBack = 6
        case .month: daysBack = 29
        case .all: return nil
        }
        let start = calendar.date(byAdding: .day, value: -daysBack, to: today)!
        let end = calendar.date(byAdding: .day, value: 1, to: today)!
        return start..<end
    }
}

struct UsageSubtotal: Equatable, Sendable {
    var tokens = TokenCounts()
    var responses = 0

    mutating func add(_ counts: TokenCounts) {
        tokens += counts
        responses += 1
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

struct UsageReport: Equatable, Sendable {
    let overall: UsageSubtotal
    let models: [UsageGroup]
    let sources: [UsageGroup]
    let series: [UsagePoint]
    let chartInterval: Range<Date>?

    init(responses: [UsageResponse], range: UsageRange, now: Date) {
        let calendar = UsageCalendar.shanghai
        let interval = range.interval(containing: now, calendar: calendar)
        var overall = UsageSubtotal()
        var models: [String?: UsageSubtotal] = [:]
        var sources: [String?: UsageSubtotal] = [:]
        var buckets: [Date: Decimal] = [:]

        for response in responses where interval?.contains(response.time) ?? true {
            overall.add(response.tokens)
            models[response.model, default: UsageSubtotal()].add(response.tokens)
            sources[response.source.rawValue, default: UsageSubtotal()].add(response.tokens)
            let start = calendar.dateInterval(of: range.chartUnit, for: response.time)!.start
            buckets[start, default: 0] += response.tokens.total
        }

        self.overall = overall
        self.models = Self.sortedGroups(models)
        self.sources = Self.sortedGroups(sources)
        series = buckets.map { UsagePoint(time: $0.key, total: $0.value) }.sorted { $0.time < $1.time }
        if let interval {
            chartInterval = interval
        } else if let first = series.first, let last = series.last {
            let end = calendar.date(byAdding: .day, value: 1, to: last.time)!
            chartInterval = first.time..<end
        } else {
            chartInterval = nil
        }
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
}
