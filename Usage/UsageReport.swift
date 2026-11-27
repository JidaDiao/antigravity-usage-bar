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
    let subagents: [UsageSubagent]
    let lastActivityAt: Date
    let models: [String]
}

struct UsageReport: Equatable, Sendable {
    let overall: UsageSubtotal
    let models: [UsageGroup]
    let sources: [UsageGroup]
    let tasks: [UsageTask]
    let series: [UsagePoint]
    let chartInterval: Range<Date>?

    private struct SessionAccumulator {
        let key: SessionKey
        var subtotal = UsageSubtotal()
        var steps: [(sequence: Int, step: UsageStep)] = []
        var modelTotals: [String: Decimal] = [:]
        var lastActivityAt: Date
    }

    init(
        responses: [UsageResponse],
        userInputs: [UsageUserInput] = [],
        sessionMetadata: [SessionKey: SessionMetadata] = [:],
        range: UsageRange,
        now: Date
    ) {
        let calendar = UsageCalendar.shanghai
        let interval = range.interval(containing: now, calendar: calendar)
        var overall = UsageSubtotal()
        var models: [String?: UsageSubtotal] = [:]
        var sources: [String?: UsageSubtotal] = [:]
        var buckets: [Date: Decimal] = [:]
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
            let start = calendar.dateInterval(of: range.chartUnit, for: response.time)!.start
            buckets[start, default: 0] += response.tokens.total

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
                existing.modelTotals[step.modelName, default: 0] += response.tokens.total
                if response.time > existing.lastActivityAt {
                    existing.lastActivityAt = response.time
                }
                sessions[key] = existing
            } else {
                var accumulator = SessionAccumulator(
                    key: key,
                    subtotal: UsageSubtotal(),
                    steps: [(sequence, step)],
                    modelTotals: [step.modelName: response.tokens.total],
                    lastActivityAt: response.time
                )
                accumulator.subtotal.add(response.tokens, toolCalls: toolCount)
                sessions[key] = accumulator
            }
        }

        for (key, promptCount) in sessionPrompts {
            sessions[key]?.subtotal.userPrompts = promptCount
        }

        self.overall = overall
        self.models = Self.sortedGroups(models)
        self.sources = Self.sortedGroups(sources)
        self.tasks = Self.buildTasks(sessions: sessions, metadata: sessionMetadata)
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
            let rootSteps = sortedSteps(root.steps)
            var totalSubtotal = root.subtotal
            var lastActivityAt = root.lastActivityAt
            var combinedModels = root.modelTotals

            let subagents: [UsageSubagent] = (childrenByRoot[rootKey] ?? []).compactMap { childKey in
                guard let child = sessions[childKey] else { return nil }
                let childMeta = metadata[childKey]
                totalSubtotal.merge(child.subtotal)
                if child.lastActivityAt > lastActivityAt {
                    lastActivityAt = child.lastActivityAt
                }
                for (model, tokens) in child.modelTotals {
                    combinedModels[model, default: 0] += tokens
                }
                let displayName = childMeta?.agentName
                    ?? childMeta?.title
                    ?? shortSessionLabel(childKey.sessionID)
                return UsageSubagent(
                    id: "\(childKey.source.rawValue):\(childKey.sessionID)",
                    source: childKey.source,
                    sessionID: childKey.sessionID,
                    displayName: displayName,
                    title: childMeta?.title,
                    agentName: childMeta?.agentName,
                    subtotal: child.subtotal,
                    steps: sortedSteps(child.steps),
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

            let orderedModels = combinedModels.sorted { lhs, rhs in
                if lhs.value != rhs.value { return lhs.value > rhs.value }
                return lhs.key < rhs.key
            }.map(\.key)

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
                subagents: subagents,
                lastActivityAt: lastActivityAt,
                models: orderedModels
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

    private static func sortedSteps(_ entries: [(sequence: Int, step: UsageStep)]) -> [UsageStep] {
        entries.sorted { lhs, rhs in
            if lhs.step.time != rhs.step.time { return lhs.step.time > rhs.step.time }
            let leftIndex = lhs.step.stepIndex ?? -1
            let rightIndex = rhs.step.stepIndex ?? -1
            if leftIndex != rightIndex { return leftIndex > rightIndex }
            return lhs.sequence > rhs.sequence
        }.map(\.step)
    }

    private static func shortSessionLabel(_ sessionID: String) -> String {
        guard !sessionID.isEmpty else { return "未命名会话" }
        let prefix = String(sessionID.prefix(8))
        return "会话 \(prefix)"
    }
}
