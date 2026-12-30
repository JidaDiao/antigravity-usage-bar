import Darwin
import Foundation
import os
import SQLite3
import XCTest

private final class MockAccountURLProtocol: URLProtocol, @unchecked Sendable {
    static let handlerLock = OSAllocatedUnfairLock<(@Sendable (URLRequest) throws -> (HTTPURLResponse, Data))?>(initialState: nil)

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

    override func startLoading() {
        let handler = Self.handlerLock.withLock { $0 }
        guard let handler else {
            client?.urlProtocol(self, didFailWithError: URLError(.badURL))
            return
        }
        do {
            let (response, data) = try handler(request)
            client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
            client?.urlProtocol(self, didLoad: data)
            client?.urlProtocolDidFinishLoading(self)
        } catch {
            client?.urlProtocol(self, didFailWithError: error)
        }
    }

    override func stopLoading() {}
}

@MainActor
final class UsageTests: XCTestCase {
    private let now = Date(timeIntervalSince1970: 1_767_312_000) // 2026-01-02 00:00 UTC
    private let model = "MODEL_GOOGLE_GEMINI_INTERNAL_BYOM"

    func testAccountIdentityRequiresReportedNameAndEmail() throws {
        let decoder = JSONDecoder()
        let identity = try decoder.decode(AppAccountIdentity.self, from: Data(
            #"{"name":" 测试账号 ","email":"developer@example.test","ignored":"other"}"#.utf8
        ))
        XCTAssertEqual(identity.name, "测试账号")
        XCTAssertEqual(identity.email, "developer@example.test")

        for identity in [
            #"{"email":"developer@example.test"}"#,
            #"{"name":"测试账号","email":"  "}"#,
            #"{"name":"测试账号","email":"developer@example.test\nextra"}"#,
        ] {
            XCTAssertThrowsError(try decoder.decode(AppAccountIdentity.self, from: Data(identity.utf8)))
        }
    }

    func testOnlyCompleteResponseLinesWithTokenFieldsAreCounted() {
        let lines = [
            #"{"type":"USER_INPUT","created_at":"2026-01-02T01:00:00Z","input_tokens":999}"#,
            response("2026-01-02T01:00:00Z", fields: ""),
            #"{"type":"PLANNER_RESPONSE","created_at":"2026-01-02T01:00:00Z","input_tokens":null}"#,
            "{malformed",
            response("2026-01-02T01:00:00Z", fields: #","cache_read_tokens":9,"thinking":{},"content":false,"tool_calls":17"#),
            response("2026-01-02T01:00:00.125Z", fields: #","input_tokens":0,"output_tokens":0,"cache_read_tokens":0"#),
            response("2026-01-02T01:00:00Z", fields: #","output_tokens":1234"#),
        ]
        let responses = TranscriptParser.parse(Data(lines.joined(separator: "\r\n").utf8), source: .cli)
        XCTAssertEqual(responses.count, 2)
        XCTAssertEqual(responses.map(\.model), [model, model])
        XCTAssertEqual(responses.map(\.source), [.cli, .cli])
        XCTAssertEqual(responses.map(\.tokens), [TokenCounts(cache: 9), TokenCounts()])
        XCTAssertEqual(responses.last?.time.timeIntervalSince1970.truncatingRemainder(dividingBy: 1), 0.125)

        let report = UsageReport(responses: responses, range: .all, now: now)
        XCTAssertEqual(report.overall.tokens.total, 9)
        XCTAssertEqual(report.overall.tokens.cacheShare, 1)
        XCTAssertEqual(report.overall.responses, 2)
        XCTAssertNil(TokenCounts(output: 8).cacheShare)
        XCTAssertEqual(TokenCounts(input: 10, output: 90, cache: 30).cacheShare, Decimal(string: "0.75"))
    }

    func testShanghaiDayAndHourBoundaries() throws {
        let timestamps = [
            "2025-12-03T15:59:59Z", // Outside the rolling 30 local days.
            "2025-12-03T16:00:00Z",
            "2025-12-26T15:59:59Z", // Outside the rolling 7 local days.
            "2025-12-26T16:00:00Z",
            "2026-01-01T15:59:59Z",
            "2026-01-01T16:00:00Z",
            "2026-01-01T16:30:00Z",
            "2026-01-01T17:00:00Z",
            "2026-01-02T16:00:00Z", // Start of the next Shanghai day.
        ]
        let data = timestamps.map { response($0, fields: #","input_tokens":1"#) }.joined(separator: "\n") + "\n"
        let responses = TranscriptParser.parse(Data(data.utf8), source: .app)
        let localDay = try Date.ISO8601FormatStyle().parse("2026-01-01T16:00:00Z")
        let today = UsageReport(responses: responses, range: .today, now: now)
        let week = UsageReport(responses: responses, range: .week, now: now)
        let month = UsageReport(responses: responses, range: .month, now: now)
        let all = UsageReport(responses: responses, range: .all, now: now)

        XCTAssertEqual(today.chartInterval?.lowerBound, localDay)
        XCTAssertEqual(today.overall.responses, 3)
        XCTAssertEqual(today.series, [
            UsagePoint(time: localDay, total: 2),
            UsagePoint(time: localDay.addingTimeInterval(3600), total: 1),
        ])
        XCTAssertEqual(week.overall.responses, 5)
        XCTAssertEqual(week.series.last, UsagePoint(time: localDay, total: 3))
        XCTAssertEqual(month.overall.responses, 7)
        XCTAssertEqual(all.overall.responses, 9)
    }

    func testScannerKeepsSameSessionSeparateAcrossSourcesAndOnlyReadsAllowedFiles() async throws {
        let root = try makeTemporaryRoot()
        defer { try? FileManager.default.removeItem(at: root) }
        let app = "antigravity/brain/same-session/.system_generated/logs/transcript_full.jsonl"
        let cli = "antigravity-cli/brain/same-session/.system_generated/logs/transcript_full.jsonl"
        let appLine = response("2026-01-01T16:30:00Z", fields: #","input_tokens":10,"output_tokens":1"#) + "\n"
        let cliLine = response("2026-01-01T16:30:00Z", fields: #","cache_read_tokens":20"#) + "\n"
        try write(appLine, to: app, under: root)
        try write(cliLine, to: cli, under: root)
        try write(appLine, to: "antigravity-ide/brain/session/.system_generated/logs/transcript_full.jsonl", under: root)
        try write(appLine, to: "antigravity/brain/session/transcript_full.jsonl", under: root)
        try write(appLine, to: "antigravity-cli/settings.json", under: root)
        let cliRoot = root.appending(path: "antigravity-cli")
        try FileManager.default.createSymbolicLink(
            at: cliRoot.appending(path: "transcript_full.jsonl"),
            withDestinationURL: root.appending(path: app)
        )
        try FileManager.default.createSymbolicLink(
            at: cliRoot.appending(path: "linked-directory"),
            withDestinationURL: root.appending(path: "antigravity-ide")
        )

        let scanner = TranscriptScanner(geminiRoot: root)
        let refreshed = await scanner.refresh(now: now)
        let snapshot = try XCTUnwrap(refreshed)
        let report = try XCTUnwrap(snapshot.reports[.all])
        XCTAssertEqual(snapshot.fileCount, 2)
        XCTAssertEqual(snapshot.readFailures, 0)
        XCTAssertEqual(report.overall.tokens, TokenCounts(input: 10, output: 1, cache: 20))
        XCTAssertEqual(report.overall.responses, 2)
        XCTAssertEqual(report.models.map(\.name), [model])
        XCTAssertEqual(report.sources.map(\.name), ["CLI", "App"])
        XCTAssertEqual(report.sources.map(\.subtotal.responses), [1, 1])
    }

    func testScannerUpdatesForCompletedLinesRewritesAndRemovedFiles() async throws {
        let root = try makeTemporaryRoot()
        defer { try? FileManager.default.removeItem(at: root) }
        let scanner = TranscriptScanner(geminiRoot: root)
        let path = "antigravity-cli/logs/transcript_full.jsonl"
        let record = response("2026-01-01T16:30:00Z", fields: #","input_tokens":1"#)
        let initial = await scanner.refresh(now: now)
        XCTAssertEqual(initial?.fileCount, 0)
        try write(record, to: path, under: root)
        let incomplete = await scanner.refresh(now: now)
        XCTAssertEqual(incomplete?.fileCount, 1)
        XCTAssertEqual(incomplete?.reports[.all]?.overall.responses, 0)
        try write(record + "\n", to: path, under: root)
        let complete = await scanner.refresh(now: now)
        XCTAssertEqual(complete?.reports[.all]?.overall.tokens.total, 1)
        let unchanged = await scanner.refresh(now: now)
        XCTAssertNil(unchanged)

        let replacement = response("2026-01-01T16:30:00Z", fields: #","input_tokens":2"#) + "\n"
        try write(replacement, to: path, under: root)
        let rewritten = await scanner.refresh(now: now)
        XCTAssertEqual(rewritten?.reports[.all]?.overall.tokens.total, 2)
        let nextDay = await scanner.refresh(now: now.addingTimeInterval(86_400))
        XCTAssertEqual(nextDay?.reports[.today]?.overall.responses, 0)
        XCTAssertEqual(nextDay?.reports[.all]?.overall.responses, 1)

        try FileManager.default.removeItem(at: root.appending(path: path))
        let removed = await scanner.refresh(now: now.addingTimeInterval(86_400))
        XCTAssertEqual(removed?.fileCount, 0)
        XCTAssertEqual(removed?.reports[.all]?.overall.responses, 0)
    }

    func testTokenFormatterCompactExactAndBoundaryPromotion() {
        XCTAssertEqual(TokenFormatter.compact(0), "0")
        XCTAssertEqual(TokenFormatter.compact(999), "999")
        XCTAssertEqual(TokenFormatter.compact(1_000), "1K")
        XCTAssertEqual(TokenFormatter.compact(1_500), "1.5K")
        XCTAssertEqual(TokenFormatter.compact(23_207), "23.21K")
        XCTAssertEqual(TokenFormatter.compact(294_757), "294.8K")
        XCTAssertEqual(TokenFormatter.compact(999_960), "1M")
        XCTAssertEqual(TokenFormatter.compact(5_000_000), "5M")
        XCTAssertEqual(TokenFormatter.compact(14_509_447), "14.51M")
        XCTAssertEqual(TokenFormatter.compact(999_960_000), "1B")
        XCTAssertEqual(TokenFormatter.compact(1_234_567_890), "1.23B")
        XCTAssertEqual(TokenFormatter.compact(1_500_000_000_000), "1.5T")
        XCTAssertEqual(TokenFormatter.exact(Decimal(14_509_447)), "14,509,447")
        XCTAssertEqual(TokenFormatter.exact(43), "43")

        XCTAssertEqual(TokenFormatter.compactAxis(0), "0")
        XCTAssertEqual(TokenFormatter.compactAxis(500), "500")
        XCTAssertEqual(TokenFormatter.compactAxis(5_000_000), "5M")
        XCTAssertEqual(TokenFormatter.compactAxis(15_000_000), "15M")
        XCTAssertEqual(TokenFormatter.compactAxis(999_960), "1M")
        XCTAssertEqual(TokenFormatter.compactAxis(999.6), "1K")
        XCTAssertEqual(TokenFormatter.compact(Decimal(string: "999.6")!), "1K")
        XCTAssertEqual(TokenFormatter.compactAxis(.nan), "0")
    }

    func testChartAxisScaleOmitsEmptyLabelsAndAvoidsDuplicateSmallTicks() {
        for invalid in [0.0, -5.0, .nan, .infinity] {
            let scale = UsageChartAxisScale.resolve(peak: invalid)
            XCTAssertEqual(scale.top, 0)
            XCTAssertEqual(scale.topLabel, "")
            XCTAssertEqual(scale.midLabel, "")
        }

        let tiny = UsageChartAxisScale.resolve(peak: 1)
        XCTAssertEqual(tiny.top, 2)
        XCTAssertEqual(tiny.topLabel, "2")
        XCTAssertEqual(tiny.midLabel, "1")

        let small = UsageChartAxisScale.resolve(peak: 4)
        XCTAssertEqual(small.top, 6)
        XCTAssertEqual(small.topLabel, "6")
        XCTAssertEqual(small.midLabel, "3")

        let teens = UsageChartAxisScale.resolve(peak: 14)
        XCTAssertEqual(teens.top, 16)
        XCTAssertEqual(teens.topLabel, "16")
        XCTAssertEqual(teens.midLabel, "8")

        let large = UsageChartAxisScale.resolve(peak: 14_509_447)
        XCTAssertEqual(large.top, 20_000_000)
        XCTAssertEqual(large.topLabel, "20M")
        XCTAssertEqual(large.midLabel, "10M")

        // Sweep small integer peaks and every order of magnitude to ensure top/mid labels never collide.
        let samples: [Double] = (1...120).map(Double.init) + [500, 999, 1_000, 2_500, 12_345, 999_960, 5_000_000, 1_500_000_000]
        for peak in samples {
            let scale = UsageChartAxisScale.resolve(peak: peak)
            XCTAssertGreaterThanOrEqual(scale.top, peak, "top should cover peak \(peak)")
            XCTAssertFalse(scale.topLabel.isEmpty, "topLabel should be non-empty for peak \(peak)")
            XCTAssertFalse(scale.midLabel.isEmpty, "midLabel should be non-empty for peak \(peak)")
            XCTAssertNotEqual(scale.topLabel, scale.midLabel, "topLabel and midLabel collided for peak \(peak)")
        }
    }

    func testTranscriptParserExtractsToolCallsStepIndexAndUserInputs() {
        let lines = [
            #"{"type":"USER_INPUT","step_index":0,"created_at":"2026-01-01T16:10:00Z","input_tokens":999}"#,
            response(
                "2026-01-01T16:10:01Z",
                fields: #","step_index":1,"input_tokens":100,"output_tokens":50,"cache_read_tokens":200,"tool_calls":[{"name":"edit_file"},{"name":"read_file"},{"name":"edit_file"},{"name":"  "},{}]"#
            ),
            response(
                "2026-01-01T16:10:05Z",
                fields: #","step_index":4,"input_tokens":20,"tool_calls":17"#
            ),
            "",
        ]
        let parsed = TranscriptParser.parseTranscript(
            Data(lines.joined(separator: "\n").utf8),
            source: .app,
            sessionID: "session-alpha"
        )
        XCTAssertEqual(parsed.userInputs.count, 1)
        XCTAssertEqual(parsed.userInputs.first?.sessionID, "session-alpha")
        XCTAssertEqual(parsed.responses.count, 2)
        XCTAssertEqual(parsed.responses[0].stepIndex, 1)
        XCTAssertEqual(parsed.responses[0].toolCalls, ["edit_file", "read_file", "edit_file"])
        XCTAssertEqual(parsed.responses[1].stepIndex, 4)
        XCTAssertEqual(parsed.responses[1].toolCalls, [])

        let report = UsageReport(responses: parsed.responses, userInputs: parsed.userInputs, range: .today, now: now)
        XCTAssertEqual(report.overall.userPrompts, 1)
        XCTAssertEqual(report.overall.responses, 2)
        XCTAssertEqual(report.overall.toolCalls, 3)
        XCTAssertEqual(report.tasks.count, 1)
        XCTAssertEqual(report.tasks[0].steps.map(\.stepIndex), [4, 1])
        XCTAssertEqual(
            report.tasks[0].steps.last?.toolSummaries,
            [UsageToolSummary(name: "edit_file", count: 2), UsageToolSummary(name: "read_file", count: 1)]
        )
    }

    func testReportGroupsSubagentsHandlesOrphansAndGuardsCycles() throws {
        let t1 = try Date.ISO8601FormatStyle().parse("2026-01-01T16:10:00Z")
        let t2 = try Date.ISO8601FormatStyle().parse("2026-01-01T16:11:00Z")
        let t3 = try Date.ISO8601FormatStyle().parse("2026-01-01T16:12:00Z")
        let t4 = try Date.ISO8601FormatStyle().parse("2026-01-01T16:13:00Z")

        let responses = [
            UsageResponse(time: t1, model: "gemini-4-neon", source: .app, tokens: TokenCounts(input: 100, output: 20, cache: 800), sessionID: "root", stepIndex: 1, toolCalls: ["invoke_subagent"]),
            UsageResponse(time: t2, model: "gemini-4-flash", source: .app, tokens: TokenCounts(input: 50, output: 10, cache: 100), sessionID: "child", stepIndex: 1, toolCalls: ["read_file", "read_file"]),
            UsageResponse(time: t3, model: "claude-opus", source: .app, tokens: TokenCounts(input: 40, output: 5, cache: 0), sessionID: "orphan", stepIndex: 1, toolCalls: []),
            UsageResponse(time: t4, model: "gemini-4-neon", source: .app, tokens: TokenCounts(input: 10, output: 2, cache: 0), sessionID: "cycle-a", stepIndex: 1, toolCalls: []),
        ]
        let metadata: [SessionKey: SessionMetadata] = [
            SessionKey(source: .app, sessionID: "root"): SessionMetadata(title: "主任务", parentSessionID: nil, agentName: nil),
            SessionKey(source: .app, sessionID: "child"): SessionMetadata(title: nil, parentSessionID: "root", agentName: "research"),
            SessionKey(source: .app, sessionID: "inactive-parent"): SessionMetadata(title: "昨天的任务", parentSessionID: nil, agentName: nil),
            SessionKey(source: .app, sessionID: "orphan"): SessionMetadata(title: nil, parentSessionID: "inactive-parent", agentName: "browser"),
            SessionKey(source: .app, sessionID: "cycle-a"): SessionMetadata(title: "循环测试", parentSessionID: "cycle-b", agentName: nil),
            SessionKey(source: .app, sessionID: "cycle-b"): SessionMetadata(title: "循环B", parentSessionID: "cycle-a", agentName: nil),
        ]

        let report = UsageReport(responses: responses, sessionMetadata: metadata, range: .today, now: now)
        XCTAssertEqual(report.tasks.count, 3)

        let totalFromTasks = report.tasks.reduce(Decimal(0)) { $0 + $1.totalSubtotal.tokens.total }
        XCTAssertEqual(totalFromTasks, report.overall.tokens.total)
        XCTAssertEqual(report.tasks.reduce(0) { $0 + $1.totalSubtotal.responses }, report.overall.responses)
        XCTAssertEqual(report.tasks.reduce(0) { $0 + $1.totalSubtotal.toolCalls }, report.overall.toolCalls)

        let rootTask = try XCTUnwrap(report.tasks.first { $0.sessionID == "root" })
        XCTAssertEqual(rootTask.displayTitle, "主任务")
        XCTAssertEqual(rootTask.directSubtotal.responses, 1)
        XCTAssertEqual(rootTask.totalSubtotal.responses, 2)
        XCTAssertEqual(rootTask.totalSubtotal.toolCalls, 3)
        XCTAssertEqual(rootTask.totalSubtotal.tokens.total, 1080)
        XCTAssertEqual(rootTask.subagents.count, 1)
        XCTAssertEqual(rootTask.subagents[0].displayName, "research")
        XCTAssertEqual(rootTask.subagents[0].subtotal.tokens.total, 160)

        let orphanTask = try XCTUnwrap(report.tasks.first { $0.sessionID == "orphan" })
        XCTAssertEqual(orphanTask.displayTitle, "子任务 · browser")
        XCTAssertEqual(orphanTask.agentName, "browser")
        XCTAssertEqual(orphanTask.parentTitle, "昨天的任务")
    }

    func testScannerReadsSQLiteMetadataAndRefreshesWhenWALUpdates() async throws {
        let root = try makeTemporaryRoot()
        defer { try? FileManager.default.removeItem(at: root) }

        let parentPath = "antigravity/brain/parent-1/.system_generated/logs/transcript_full.jsonl"
        let childPath = "antigravity/brain/child-1/.system_generated/logs/transcript_full.jsonl"
        let parentLog = [
            #"{"type":"USER_INPUT","step_index":0,"created_at":"2026-01-01T16:20:00Z"}"#,
            response("2026-01-01T16:20:01Z", fields: #","step_index":1,"input_tokens":1000,"output_tokens":200,"tool_calls":[{"name":"invoke_subagent"}]"#),
            "",
        ].joined(separator: "\n")
        let childLog = response(
            "2026-01-01T16:20:05Z",
            fields: #","step_index":1,"input_tokens":500,"cache_read_tokens":300,"tool_calls":[{"name":"read_file"}]"#
        ) + "\n"
        try write(parentLog, to: parentPath, under: root)
        try write(childLog, to: childPath, under: root)

        let dbURL = root.appending(path: "antigravity/conversation_summaries.db")
        try writeSummariesDatabase(
            at: dbURL,
            rows: [
                ("parent-1", "优化 macOS 统计面板", "", ""),
                ("child-1", "", "parent-1", "research"),
            ]
        )

        let scanner = TranscriptScanner(geminiRoot: root)
        let firstRefresh = await scanner.refresh(now: now)
        let first = try XCTUnwrap(firstRefresh)
        let report = try XCTUnwrap(first.reports[.today])
        XCTAssertEqual(report.overall.userPrompts, 1)
        XCTAssertEqual(report.overall.responses, 2)
        XCTAssertEqual(report.overall.toolCalls, 2)
        XCTAssertEqual(report.tasks.count, 1)
        XCTAssertEqual(report.tasks[0].displayTitle, "优化 macOS 统计面板")
        XCTAssertEqual(report.tasks[0].subagents.map(\.displayName), ["research"])
        XCTAssertEqual(report.tasks[0].totalSubtotal.tokens.total, 2000)

        let unchangedRefresh = await scanner.refresh(now: now)
        XCTAssertNil(unchangedRefresh)

        try updateSummaryTitle(at: dbURL, conversationID: "parent-1", title: "已更新标题")
        let updatedRefresh = await scanner.refresh(now: now)
        let refreshed = try XCTUnwrap(updatedRefresh)
        XCTAssertEqual(refreshed.reports[.today]?.tasks.first?.displayTitle, "已更新标题")
    }

    func testSessionMetadataReaderRetriesAfterTransientReadFailure() async throws {
        let root = try makeTemporaryRoot()
        defer { try? FileManager.default.removeItem(at: root) }

        let parentPath = "antigravity/brain/parent-1/.system_generated/logs/transcript_full.jsonl"
        try write(response("2026-01-01T16:20:01Z", fields: #","input_tokens":100"#) + "\n", to: parentPath, under: root)
        let dbURL = root.appending(path: "antigravity/conversation_summaries.db")
        try writeSummariesDatabase(at: dbURL, rows: [("parent-1", "旧标题", "", "")])

        let scanner = TranscriptScanner(geminiRoot: root)
        let initialRefresh = await scanner.refresh(now: now)
        let initial = try XCTUnwrap(initialRefresh)
        XCTAssertEqual(initial.reports[.today]?.tasks.first?.displayTitle, "旧标题")

        try updateSummaryTitle(at: dbURL, conversationID: "parent-1", title: "恢复后标题")
        let dbPath = dbURL.path(percentEncoded: false)
        XCTAssertEqual(chmod(dbPath, 0o000), 0)
        defer { _ = chmod(dbPath, 0o644) }

        // Read fails while unreadable, preserving the old title without advancing the cached stamp.
        let failed = await scanner.refresh(now: now)
        XCTAssertNil(failed)

        // Restoring read permission without changing file size/mtime must trigger a retry on the next poll.
        XCTAssertEqual(chmod(dbPath, 0o644), 0)
        let recoveredRefresh = await scanner.refresh(now: now)
        let recovered = try XCTUnwrap(recoveredRefresh)
        XCTAssertEqual(recovered.reports[.today]?.tasks.first?.displayTitle, "恢复后标题")
    }

    func testTranscriptParserHandlesNanosecondsOffsetsAndSkipsLargeNonUsageLines() {
        let hugePayload = String(repeating: "x", count: 8192)
        let lines = [
            #"{"type":"TOOL_RESULT","created_at":"2026-01-01T16:10:00Z","content":"\#(hugePayload)"}"#,
            response("2026-01-01T16:10:01.123456789Z", fields: #","input_tokens":12"#),
            response("2026-01-02T00:10:02+0800", fields: #","output_tokens":34"#),
            response("2026-01-01T16:10:03Z", fields: #","input_tokens":-5"#),
            "",
        ]
        let parsed = TranscriptParser.parseTranscript(Data(lines.joined(separator: "\n").utf8), source: .app, sessionID: "s1")
        XCTAssertEqual(parsed.responses.count, 2)
        XCTAssertEqual(parsed.responses[0].tokens.input, 12)
        XCTAssertEqual(parsed.responses[1].tokens.output, 34)
    }

    func testReportCapsStoredStepsAndHandlesExtremeTimestamps() throws {
        let base = try Date.ISO8601FormatStyle().parse("2026-01-01T16:00:00Z")
        let extreme = try Date.ISO8601FormatStyle().parse("9999-12-31T23:59:59Z")
        var responses = (0..<210).map { idx in
            UsageResponse(
                time: base.addingTimeInterval(Double(idx)),
                model: model,
                source: .app,
                tokens: TokenCounts(input: 1),
                sessionID: "long-session",
                stepIndex: idx
            )
        }
        responses.append(
            UsageResponse(
                time: extreme,
                model: model,
                source: .app,
                tokens: TokenCounts(input: 5),
                sessionID: "extreme-session",
                stepIndex: 0
            )
        )

        let todayReport = UsageReport(responses: responses, range: .today, now: now)
        let longTask = try XCTUnwrap(todayReport.tasks.first { $0.sessionID == "long-session" })
        XCTAssertEqual(longTask.totalStepCount, 210)
        XCTAssertEqual(longTask.steps.count, UsageReport.maxStoredSteps)
        XCTAssertEqual(longTask.steps.first?.stepIndex, 209)

        let allReport = UsageReport(responses: responses, range: .all, now: now)
        XCTAssertEqual(allReport.overall.responses, 211)
    }

    func testAppAccountReaderValidatesPermissionsAndReadsMockSession() async throws {
        let root = try makeTemporaryRoot()
        defer { try? FileManager.default.removeItem(at: root) }

        let daemonDir = root.appending(path: "antigravity/daemon", directoryHint: .isDirectory)
        try FileManager.default.createDirectory(at: daemonDir, withIntermediateDirectories: true)
        let pid = getpid()

        func writeEndpoint(_ name: String, token: String, mode: mode_t) throws -> URL {
            let url = daemonDir.appending(path: name)
            let payload = #"{"pid":\#(pid),"httpPort":45123,"csrfToken":"\#(token)"}"#
            try Data(payload.utf8).write(to: url)
            XCTAssertEqual(chmod(url.path(percentEncoded: false), mode), 0)
            return url
        }

        let valid = try writeEndpoint("ls_aaaa.json", token: "tok-1", mode: 0o600)
        _ = try writeEndpoint("hub_bbbb.json", token: "tok-dup", mode: 0o600)
        _ = try writeEndpoint("ls_cccc.json", token: "tok-2", mode: 0o600)
        _ = try writeEndpoint("ls_dddd.json", token: "tok-2", mode: 0o660) // Group-writable: must reject.
        try FileManager.default.createSymbolicLink(at: daemonDir.appending(path: "ls_eeee.json"), withDestinationURL: valid)

        MockAccountURLProtocol.handlerLock.withLock { handler in
            handler = { request in
                let token = request.value(forHTTPHeaderField: "x-codeium-csrf-token")
                let json: String
                switch token {
                case "tok-1": json = #"{"userStatus":{"name":"Alice","email":"alice@example.test"}}"#
                case "tok-dup": json = #"{"userStatus":{"name":"Alice","email":"ALICE@example.test"}}"#
                case "tok-2": json = #"{"userStatus":{"name":"Bob","email":"bob@example.test"}}"#
                default: json = "{}"
                }
                let data = Data(json.utf8)
                let response = HTTPURLResponse(
                    url: request.url!,
                    statusCode: 200,
                    httpVersion: "HTTP/1.1",
                    headerFields: ["Content-Type": "application/json", "Content-Length": "\(data.count)"]
                )!
                return (response, data)
            }
        }
        defer { MockAccountURLProtocol.handlerLock.withLock { $0 = nil } }

        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [MockAccountURLProtocol.self]
        let mockSession = URLSession(configuration: config)
        defer { mockSession.invalidateAndCancel() }

        let reader = AppAccountReader(geminiRoot: root, session: mockSession)
        let accounts = await reader.currentAccounts()
        XCTAssertEqual(accounts.map(\.email), ["ALICE@example.test", "bob@example.test"])
    }

    func testAppAccountIdentityParsesDualShapeQuotaAndDegradesGracefully() throws {
        let decoder = JSONDecoder()

        let shapeA = #"""
        {
          "name": "Ultra Owner",
          "email": "owner@example.com",
          "userTier": { "id": "g1-ultra-tier", "name": "Google AI Ultra" },
          "quotaInfo": [
            {
              "displayName": "Gemini Models",
              "buckets": [
                { "bucketId": "gemini-5h", "window": "5h", "remainingFraction": 0.72, "resetTime": "2026-11-30T20:00:00Z" },
                { "bucketId": "gemini-weekly", "window": "weekly", "resetTime": "2026-12-06T00:00:00Z" }
              ]
            }
          ]
        }
        """#
        let parsedA = try decoder.decode(AppAccountIdentity.self, from: Data(shapeA.utf8))
        XCTAssertEqual(parsedA.tierID, "g1-ultra-tier")
        XCTAssertEqual(parsedA.tierName, "Google AI Ultra")
        XCTAssertEqual(parsedA.quota?.buckets.count, 2)
        XCTAssertEqual(parsedA.quota?.buckets[0].remainingFraction, 0.72)
        XCTAssertEqual(parsedA.quota?.buckets[1].remainingFraction, 0.0)

        let shapeB = #"""
        {
          "name": "Sub Member",
          "email": "sub@example.com",
          "planStatus": { "planInfo": { "planName": "Ultra" } },
          "cascadeModelConfigData": {
            "clientModelConfigs": [
              {
                "label": "Gemini 3.1 Pro (High)",
                "modelOrAlias": { "model": "MODEL_GOOGLE_GEMINI_3_1_PRO_HIGH" },
                "quotaInfo": { "remainingFraction": 0.45, "resetTime": "2099-01-01T00:00:00Z" }
              },
              {
                "label": "Gemini 3.1 Pro (Low)",
                "modelOrAlias": { "model": "MODEL_GOOGLE_GEMINI_3_1_PRO_LOW" },
                "quotaInfo": { "remainingFraction": 0.45, "resetTime": "2099-01-01T00:00:00Z" }
              },
              {
                "label": "Claude Opus 4.5",
                "modelOrAlias": { "model": "MODEL_ANTHROPIC_CLAUDE_OPUS_4_5" },
                "quotaInfo": { "resetTime": "2099-01-02T00:00:00Z" }
              }
            ]
          }
        }
        """#
        let parsedB = try decoder.decode(AppAccountIdentity.self, from: Data(shapeB.utf8))
        XCTAssertEqual(parsedB.tierName, "Ultra")
        XCTAssertEqual(parsedB.quota?.source, "model_configs_fallback")
        XCTAssertEqual(parsedB.quota?.buckets.count, 2)
        let claudeBucket = parsedB.quota?.buckets.first(where: { $0.label == "Claude and GPT models" })
        XCTAssertEqual(claudeBucket?.remainingFraction, 0.0)
        let geminiBucket = parsedB.quota?.buckets.first(where: { $0.label == "Gemini Models" })
        XCTAssertEqual(geminiBucket?.remainingFraction, 0.45)

        let malformed = #"{"name":"Safe","email":"safe@example.com","quotaInfo":"invalid","cascadeModelConfigData":123}"#
        let parsedMalformed = try decoder.decode(AppAccountIdentity.self, from: Data(malformed.utf8))
        XCTAssertEqual(parsedMalformed.email, "safe@example.com")
        XCTAssertNil(parsedMalformed.quota)

        // Cached remote sync accounts strip time-sensitive quota while preserving tier metadata.
        let cached = RemoteSyncAccount.normalized([RemoteSyncAccount(parsedA)], keepQuota: false)
        XCTAssertEqual(cached.first?.tierName, "Google AI Ultra")
        XCTAssertNil(cached.first?.quota)

        // Regression: Shape B models in the same family (including Orchestrator Argon/Carbon/Neon) merge into
        // canonical Gemini Models / Claude and GPT models buckets (min fraction + earliest reset).
        let edgeCase = #"""
        {
          "name": "Edge User",
          "email": "edge@example.com",
          "userTier": { "id": "tier-id", "name": "Ultra" },
          "cascadeModelConfigData": {
            "clientModelConfigs": [
              {
                "label": "Gemini 3.1 Pro",
                "modelOrAlias": { "model": "MODEL_GOOGLE_GEMINI_3_1_PRO" },
                "quotaInfo": { "remainingFraction": 0.80, "resetTime": "2099-01-05T00:00:00Z" }
              },
              {
                "label": "Orchestrator (Neon)",
                "modelOrAlias": { "model": "ORCHESTRATOR_NEON" },
                "quotaInfo": { "remainingFraction": 0.25, "resetTime": "2099-01-03T00:00:00Z" }
              },
              {
                "label": "GPT Bad Reset",
                "modelOrAlias": { "model": "MODEL_OPENAI_GPT_5" },
                "quotaInfo": { "remainingFraction": 0.5, "resetTime": "not-an-iso-timestamp" }
              },
              {
                "label": "Claude Invalid Only Reset",
                "modelOrAlias": { "model": "MODEL_ANTHROPIC_CLAUDE" },
                "quotaInfo": { "resetTime": "invalid-reset-should-drop" }
              }
            ]
          }
        }
        """#
        let parsedEdge = try decoder.decode(AppAccountIdentity.self, from: Data(edgeCase.utf8))
        XCTAssertEqual(parsedEdge.quota?.buckets.count, 2)
        let geminiEdge = parsedEdge.quota?.buckets.first(where: { $0.label == "Gemini Models" })
        XCTAssertEqual(geminiEdge?.remainingFraction, 0.25)
        XCTAssertEqual(geminiEdge?.resetTime, "2099-01-03T00:00:00Z")
        let thirdPartyEdge = parsedEdge.quota?.buckets.first(where: { $0.label == "Claude and GPT models" })
        XCTAssertEqual(thirdPartyEdge?.remainingFraction, 0.5)
        XCTAssertNil(thirdPartyEdge?.resetTime)

        let dailyShape = #"""
        {
          "name": "Daily User",
          "email": "daily@example.com",
          "quotaInfo": [
            {
              "displayName": "Daily Pool",
              "buckets": [
                { "bucketId": "b1", "window": "24_hour", "remainingFraction": 0.9, "resetTime": "not-iso" }
              ]
            }
          ]
        }
        """#
        let parsedDaily = try decoder.decode(AppAccountIdentity.self, from: Data(dailyShape.utf8))
        XCTAssertEqual(parsedDaily.quota?.buckets.first?.window, "daily")
        XCTAssertNil(parsedDaily.quota?.buckets.first?.resetTime)

        // RetrieveUserQuotaSummary parses weekly + 5h buckets even when weekly resets in <6h (bucketId/displayName hint).
        let summaryNow = try Date.ISO8601FormatStyle().parse("2026-12-01T00:00:00Z")
        let summaryJSON = #"""
        {
          "groups": [
            {
              "displayName": "Gemini Models",
              "buckets": [
                {
                  "bucketId": "gemini-weekly",
                  "displayName": "Weekly Limit",
                  "remainingFraction": 0.67,
                  "resetTime": "2026-12-01T03:00:00Z"
                },
                {
                  "bucketId": "gemini-5h",
                  "displayName": "5h Limit",
                  "window": "5h",
                  "remainingFraction": 0.98,
                  "resetTime": "2026-12-01T04:33:00Z"
                }
              ]
            },
            {
              "displayName": "Claude and GPT models",
              "buckets": [
                {
                  "bucketId": "3p-weekly",
                  "window": "weekly",
                  "remainingFraction": 0.64,
                  "resetTime": "2026-12-05T10:00:00Z"
                },
                {
                  "bucketId": "3p-5h",
                  "window": "5h",
                  "remainingFraction": 1.0
                }
              ]
            }
          ]
        }
        """#
        let parsedSummary = try XCTUnwrap(
            AppAccountIdentity.parseQuotaSummarySnapshot(from: Data(summaryJSON.utf8), now: summaryNow)
        )
        XCTAssertEqual(parsedSummary.source, "quota_summary")
        XCTAssertEqual(parsedSummary.buckets.count, 4)
        let gemWeekly = parsedSummary.buckets.first(where: { $0.label == "Gemini Models" && $0.window == "weekly" })
        XCTAssertEqual(gemWeekly?.remainingFraction, 0.67)
        let thirdParty5h = parsedSummary.buckets.first(where: { $0.label == "Claude and GPT models" && $0.window == "5h" })
        XCTAssertEqual(thirdParty5h?.remainingFraction, 1.0)
        XCTAssertNil(thirdParty5h?.resetTime)

        // Preferred quota keeps quota_summary over model_configs_fallback during multi-daemon dedup.
        let picked = AppAccountIdentity.preferredQuota(parsedB.quota, parsedSummary)
        XCTAssertEqual(picked?.source, "quota_summary")
        XCTAssertEqual(picked?.buckets.count, 4)

        // Regression: normalizeWindow word-boundary matching, 168_hours weekly priority, and resetDate before unknown enum.
        let boundaryJSON = #"""
        {
          "groups": [
            {
              "displayName": "Gemini Models",
              "buckets": [
                {
                  "bucketId": "550e8400-e29b-41d4-a716-446655447d00",
                  "remainingFraction": 0.90,
                  "resetTime": "2026-12-01T04:00:00Z"
                },
                {
                  "bucketId": "168_hours",
                  "remainingFraction": 0.65,
                  "resetTime": "2026-12-01T02:00:00Z"
                }
              ]
            },
            {
              "displayName": "Claude and GPT models",
              "buckets": [
                {
                  "bucketId": "b-unspecified",
                  "window": "QUOTA_WINDOW_UNSPECIFIED",
                  "remainingFraction": 0.55,
                  "resetTime": "2026-12-05T00:00:00Z"
                }
              ]
            }
          ]
        }
        """#
        let parsedBoundary = try XCTUnwrap(
            AppAccountIdentity.parseQuotaSummarySnapshot(from: Data(boundaryJSON.utf8), now: summaryNow)
        )
        let uuidBucket = parsedBoundary.buckets.first(where: { $0.bucketID == "550e8400-e29b-41d4-a716-446655447d00" })
        XCTAssertEqual(uuidBucket?.window, "5h")
        let h168Bucket = parsedBoundary.buckets.first(where: { $0.bucketID == "168_hours" })
        XCTAssertEqual(h168Bucket?.window, "weekly")
        let unspecifiedBucket = parsedBoundary.buckets.first(where: { $0.bucketID == "b-unspecified" })
        XCTAssertEqual(unspecifiedBucket?.window, "weekly")
    }

    func testAppAccountIdentityExtractsPreferredNameMultipliersAndTierFallback() throws {
        let decoder = JSONDecoder()

        let ultra20x = #"""
        {
          "name": "Ultra20",
          "email": "u20@example.com",
          "userTier": {
            "id": "g1-ultra-20x-tier",
            "name": "Google AI Ultra",
            "preferredName": "Google AI Ultra",
            "description": "Up to 20x higher usage limits"
          }
        }
        """#
        let parsed20x = try decoder.decode(AppAccountIdentity.self, from: Data(ultra20x.utf8))
        XCTAssertEqual(parsed20x.tierID, "g1-ultra-20x-tier")
        XCTAssertEqual(parsed20x.tierName, "Google AI Ultra 20x")

        let ultra5x = #"""
        {
          "name": "Ultra5",
          "email": "u5@example.com",
          "userTier": { "id": "g1-ultra-tier", "name": "Google AI Ultra" },
          "planStatus": { "planInfo": { "displayName": "Ultra", "description": "5x rate limit tier" } }
        }
        """#
        let parsed5x = try decoder.decode(AppAccountIdentity.self, from: Data(ultra5x.utf8))
        XCTAssertEqual(parsed5x.tierName, "Google AI Ultra 5x")

        let proWithNumbers = #"""
        {
          "name": "ProUser",
          "email": "pro@example.com",
          "userTier": { "id": "g1-pro-tier", "name": "Google AI Pro", "description": "15x 120x 5x" }
        }
        """#
        let parsedPro = try decoder.decode(AppAccountIdentity.self, from: Data(proWithNumbers.utf8))
        XCTAssertEqual(parsedPro.tierName, "Google AI Pro")

        let idOnly = #"""
        {
          "name": "IdOnly",
          "email": "idonly@example.com",
          "userTier": { "id": "g1-pro-tier" }
        }
        """#
        let parsedIDOnly = try decoder.decode(AppAccountIdentity.self, from: Data(idOnly.utf8))
        XCTAssertEqual(parsedIDOnly.tierID, "g1-pro-tier")
        XCTAssertEqual(parsedIDOnly.tierName, "Google AI Pro")
    }

    private func writeSummariesDatabase(at url: URL, rows: [(String, String, String, String)]) throws {
        var db: OpaquePointer?
        XCTAssertEqual(sqlite3_open(url.path(percentEncoded: false), &db), SQLITE_OK)
        defer { sqlite3_close(db) }
        XCTAssertEqual(
            sqlite3_exec(
                db,
                """
                PRAGMA journal_mode = WAL;
                CREATE TABLE conversation_summaries (
                    conversation_id TEXT PRIMARY KEY,
                    title TEXT NOT NULL DEFAULT '',
                    parent_conversation_id TEXT NOT NULL DEFAULT '',
                    agent_name TEXT NOT NULL DEFAULT ''
                );
                """,
                nil, nil, nil
            ),
            SQLITE_OK
        )
        let sql = "INSERT INTO conversation_summaries (conversation_id, title, parent_conversation_id, agent_name) VALUES (?, ?, ?, ?);"
        var stmt: OpaquePointer?
        XCTAssertEqual(sqlite3_prepare_v2(db, sql, -1, &stmt, nil), SQLITE_OK)
        defer { sqlite3_finalize(stmt) }
        let transient = unsafeBitCast(-1, to: sqlite3_destructor_type.self)
        for (id, title, parent, agent) in rows {
            sqlite3_reset(stmt)
            sqlite3_bind_text(stmt, 1, id, -1, transient)
            sqlite3_bind_text(stmt, 2, title, -1, transient)
            sqlite3_bind_text(stmt, 3, parent, -1, transient)
            sqlite3_bind_text(stmt, 4, agent, -1, transient)
            XCTAssertEqual(sqlite3_step(stmt), SQLITE_DONE)
        }
    }

    private func updateSummaryTitle(at url: URL, conversationID: String, title: String) throws {
        var db: OpaquePointer?
        XCTAssertEqual(sqlite3_open(url.path(percentEncoded: false), &db), SQLITE_OK)
        defer { sqlite3_close(db) }
        let sql = "UPDATE conversation_summaries SET title = ? WHERE conversation_id = ?;"
        var stmt: OpaquePointer?
        XCTAssertEqual(sqlite3_prepare_v2(db, sql, -1, &stmt, nil), SQLITE_OK)
        defer { sqlite3_finalize(stmt) }
        let transient = unsafeBitCast(-1, to: sqlite3_destructor_type.self)
        sqlite3_bind_text(stmt, 1, title, -1, transient)
        sqlite3_bind_text(stmt, 2, conversationID, -1, transient)
        XCTAssertEqual(sqlite3_step(stmt), SQLITE_DONE)
    }

    func testModelDisplayNamesAreReadable() {
        let cases: [(String?, String, String?, ModelFamily)] = [
            ("gemini-4-neon-xhigh", "Gemini 4 Neon", "xhigh", .gemini),
            ("MODEL_GOOGLE_GEMINI_INTERNAL_BYOM", "Gemini Internal", "BYOM", .gemini),
            ("claude-opus-5-5-high", "Claude Opus 5.5", "high", .claude),
            ("claude-3-5-sonnet-20241022", "Claude 3.5 Sonnet", nil, .claude),
            ("models/gemini-2.5-pro", "Gemini 2.5 Pro", nil, .gemini),
            ("openai/o3-mini", "O3 Mini", nil, .gpt),
            ("argon-1", "Argon 1", nil, .gemini),
            ("neon-preview", "Neon", "preview", .gemini),
            ("gpt-5.1-codex", "GPT 5.1 Codex", nil, .gpt),
            ("custom", "Custom", nil, .other),
            (nil, "未知模型", nil, .other),
            ("  ", "未知模型", nil, .other),
        ]
        for (id, name, variant, family) in cases {
            let display = ModelDisplayName(id: id)
            XCTAssertEqual(display.name, name, "\(id ?? "nil")")
            XCTAssertEqual(display.variant, variant, "\(id ?? "nil")")
            XCTAssertEqual(display.family, family, "\(id ?? "nil")")
        }
    }

    func testTodayChartHasContinuousHourlyBucketsWithCurrentAndFutureFlags() throws {
        let timestamps = ["2026-01-01T16:00:00Z", "2026-01-01T16:30:00Z", "2026-01-01T17:00:00Z"]
        let data = timestamps.map { response($0, fields: #","input_tokens":1,"tool_calls":[{"name":"run"}]"#) }
            .joined(separator: "\n") + "\n"
        let responses = TranscriptParser.parse(Data(data.utf8), source: .app)
        let report = UsageReport(responses: responses, range: .today, now: now)
        let chart = report.chart(range: .today, now: now)

        XCTAssertEqual(chart.unit, .hour)
        XCTAssertEqual(chart.buckets.count, 24)
        XCTAssertEqual(chart.buckets[0].subtotal.tokens.total, 2)
        XCTAssertEqual(chart.buckets[0].subtotal.responses, 2)
        XCTAssertEqual(chart.buckets[1].subtotal.tokens.total, 1)
        XCTAssertEqual(chart.buckets.map(\.subtotal.tokens.total).reduce(0, +), report.overall.tokens.total)
        // now = 2026-01-02 08:00 in Shanghai → bucket 8 is current, later hours are future.
        XCTAssertEqual(chart.buckets.firstIndex(where: \.isCurrent), 8)
        XCTAssertFalse(chart.buckets[8].isFuture)
        XCTAssertTrue(chart.buckets[9].isFuture)
        XCTAssertFalse(chart.buckets[7].isFuture)
    }

    func testAllRangeChartSwitchesToWeeksForLongHistories() throws {
        let timestamps = ["2025-09-01T02:00:00Z", "2025-11-15T02:00:00Z", "2026-01-01T17:00:00Z"]
        let data = timestamps.map { response($0, fields: #","input_tokens":5"#) }.joined(separator: "\n") + "\n"
        let responses = TranscriptParser.parse(Data(data.utf8), source: .app)
        let report = UsageReport(responses: responses, range: .all, now: now)
        let chart = report.chart(range: .all, now: now)

        XCTAssertEqual(chart.unit, .week)
        XCTAssertLessThanOrEqual(chart.buckets.count, 20)
        XCTAssertEqual(chart.buckets.map(\.subtotal.tokens.total).reduce(0, +), 15)
        XCTAssertLessThanOrEqual(try XCTUnwrap(chart.buckets.first).start, try XCTUnwrap(report.series.first).time)

        let short = UsageReport(responses: Array(responses.suffix(1)), range: .all, now: now)
        XCTAssertEqual(short.chart(range: .all, now: now).unit, .day)
    }

    func testLast24HoursRangeUsesRolling24HourWindowAndRefreshesAcrossHourBoundary() async throws {
        // now = 2026-01-02T00:00:00Z == 2026-01-02 08:00+08:00 (Shanghai)
        // Current hour: 08:00-09:00; 24-hour rolling window starts at 2026-01-01 09:00+08:00 (01:00Z)
        let timestamps = [
            "2026-01-01T00:59:59Z", // 2026-01-01 08:59:59+08:00 -> excluded
            "2026-01-01T01:00:00Z", // 2026-01-01 09:00:00+08:00 -> oldest included bucket (index 0)
            "2026-01-01T15:30:00Z", // 2026-01-01 23:30:00+08:00 -> yesterday late night
            "2026-01-02T00:30:00Z", // 2026-01-02 08:30:00+08:00 -> current hour (index 23)
            "2026-01-02T01:00:00Z", // 2026-01-02 09:00:00+08:00 -> future hour, excluded
        ]
        let data = timestamps.map { response($0, fields: #","input_tokens":10"#) }.joined(separator: "\n") + "\n"
        let responses = TranscriptParser.parse(Data(data.utf8), source: .app)

        let report = UsageReport(responses: responses, range: .last24Hours, now: now)
        XCTAssertEqual(report.overall.responses, 3)
        XCTAssertEqual(report.overall.tokens.total, 30)

        let chart = report.chart(range: .last24Hours, now: now)
        XCTAssertEqual(chart.unit, .hour)
        XCTAssertEqual(chart.buckets.count, 24)
        XCTAssertEqual(chart.buckets.first?.subtotal.tokens.total, 10)
        XCTAssertEqual(chart.buckets.last?.subtotal.tokens.total, 10)
        XCTAssertEqual(chart.buckets.map(\.subtotal.tokens.total).reduce(0, +), 30)
        XCTAssertTrue(try XCTUnwrap(chart.buckets.last).isCurrent)
        XCTAssertFalse(chart.buckets.contains(where: \.isFuture))

        // Verify TranscriptScanner rebuilds snapshot when crossing an hour boundary even without file changes.
        let root = try makeTemporaryRoot()
        defer { try? FileManager.default.removeItem(at: root) }
        let scanner = TranscriptScanner(geminiRoot: root)
        let path = "antigravity-cli/logs/transcript_full.jsonl"
        try write(response("2026-01-01T01:00:00Z", fields: #","input_tokens":10"#) + "\n", to: path, under: root)

        let first = await scanner.refresh(now: now)
        let snapAt08 = try XCTUnwrap(first)
        XCTAssertEqual(snapAt08.reports[.last24Hours]?.overall.tokens.total, 10)
        let sameHour = await scanner.refresh(now: now.addingTimeInterval(600))
        XCTAssertNil(sameHour) // same hour

        let nextHour = await scanner.refresh(now: now.addingTimeInterval(3600))
        let snapAt09 = try XCTUnwrap(nextHour)
        XCTAssertEqual(snapAt09.reports[.last24Hours]?.overall.tokens.total, 0)
    }

    func testIncrementalTailingHandlesActiveMidLineWritesAndTruncation() async throws {
        let root = try makeTemporaryRoot()
        defer { try? FileManager.default.removeItem(at: root) }

        let scanner = TranscriptScanner(geminiRoot: root)
        let path = "antigravity-cli/logs/transcript_full.jsonl"
        let fileURL = root.appending(path: path)
        try FileManager.default.createDirectory(at: fileURL.deletingLastPathComponent(), withIntermediateDirectories: true)

        let line1 = response("2026-01-01T16:30:00Z", fields: #","input_tokens":10"#) + "\n"
        let line2Full = response("2026-01-01T16:31:00Z", fields: #","input_tokens":25"#) + "\n"
        let splitIndex = line2Full.index(line2Full.startIndex, offsetBy: line2Full.count / 2)
        let line2FirstHalf = String(line2Full[..<splitIndex])
        let line2SecondHalf = String(line2Full[splitIndex...])

        // Initial write: complete line1 + incomplete first half of line2.
        try Data((line1 + line2FirstHalf).utf8).write(to: fileURL)
        let firstRefresh = await scanner.refresh(now: now)
        let firstSnap = try XCTUnwrap(firstRefresh)
        XCTAssertEqual(firstSnap.readFailures, 0)
        XCTAssertEqual(firstSnap.reports[.all]?.overall.responses, 1)
        XCTAssertEqual(firstSnap.reports[.all]?.overall.tokens.total, 10)

        // Append second half + newline -> incremental tail must pick up line2 without duplicating line1.
        let handle = try FileHandle(forWritingTo: fileURL)
        try handle.seekToEnd()
        try handle.write(contentsOf: Data(line2SecondHalf.utf8))
        try handle.close()

        let tailedRefresh = await scanner.refresh(now: now)
        let tailedSnap = try XCTUnwrap(tailedRefresh)
        XCTAssertEqual(tailedSnap.readFailures, 0)
        XCTAssertEqual(tailedSnap.reports[.all]?.overall.responses, 2)
        XCTAssertEqual(tailedSnap.reports[.all]?.overall.tokens.total, 35)

        // Truncate file to a smaller single record -> scanner must re-read from offset 0.
        let line3 = response("2026-01-01T16:32:00Z", fields: #","input_tokens":7"#) + "\n"
        try Data(line3.utf8).write(to: fileURL)
        let truncatedRefresh = await scanner.refresh(now: now)
        let truncatedSnap = try XCTUnwrap(truncatedRefresh)
        XCTAssertEqual(truncatedSnap.readFailures, 0)
        XCTAssertEqual(truncatedSnap.reports[.all]?.overall.responses, 1)
        XCTAssertEqual(truncatedSnap.reports[.all]?.overall.tokens.total, 7)
    }

    func testScannerRebuildsSnapshotWhenCycleStartChangesWithoutFileChanges() async throws {
        let root = try makeTemporaryRoot()
        defer { try? FileManager.default.removeItem(at: root) }
        let scanner = TranscriptScanner(geminiRoot: root)
        let path = "antigravity-cli/logs/transcript_full.jsonl"
        try write(response("2026-01-01T16:30:00Z", fields: #","input_tokens":10"#) + "\n", to: path, under: root)

        let firstStart = now.addingTimeInterval(-7 * 86_400)
        let secondStart = now.addingTimeInterval(-3 * 86_400)
        let first = await scanner.refresh(now: now, cycleStart: firstStart)
        XCTAssertNotNil(first)
        let secondSnapshot = await scanner.refresh(now: now, cycleStart: secondStart)
        let second = try XCTUnwrap(secondSnapshot)
        XCTAssertEqual(second.reports[.cycle]?.cycleStart, secondStart)
    }

    func testShapeBPreserves5hWindowWhenResetTimeIsInThePast() throws {
        let pastShapeB = #"""
        {
          "name": "Expired Window User",
          "email": "expired@example.com",
          "cascadeModelConfigData": {
            "clientModelConfigs": [
              {
                "label": "Gemini 3.1 Pro (High)",
                "modelOrAlias": { "model": "MODEL_GOOGLE_GEMINI_3_1_PRO_HIGH" },
                "quotaInfo": { "remainingFraction": 0.0, "resetTime": "2000-01-01T00:00:00Z" }
              }
            ]
          }
        }
        """#
        let parsed = try JSONDecoder().decode(AppAccountIdentity.self, from: Data(pastShapeB.utf8))
        let bucket = try XCTUnwrap(parsed.quota?.buckets.first)
        XCTAssertEqual(bucket.label, "Gemini Models")
        XCTAssertEqual(bucket.window, "5h")
        XCTAssertEqual(bucket.remainingFraction, 0.0)
    }

    func testCycleRangeIsFirstAndChartSwitchesAtFortyEightHours() throws {
        XCTAssertEqual(UsageRange.allCases.first, .cycle)
        XCTAssertEqual(UsageRange.last24Hours.rawValue, "24h")
        let cycleStart = now.addingTimeInterval(-48 * 3600)
        let responseTime = now.addingTimeInterval(-3600)
        let response = UsageResponse(
            time: responseTime,
            model: model,
            source: .app,
            tokens: TokenCounts(input: 10, output: 5),
            sessionID: "cycle",
            toolCalls: []
        )
        let hourly = UsageReport(responses: [response], range: .cycle, now: now, cycleStart: cycleStart)
        XCTAssertEqual(hourly.cycleStart, cycleStart)
        XCTAssertEqual(hourly.chart(range: .cycle, now: now).unit, .hour)

        let daily = UsageReport(responses: [response], range: .cycle, now: now, cycleStart: now.addingTimeInterval(-49 * 3600))
        XCTAssertEqual(daily.chart(range: .cycle, now: now).unit, .day)
    }

    func testCycleChartBucketsAlignNonBoundaryStartsAndConserveTokens() throws {
        let shortStart = now.addingTimeInterval(-47 * 3600 - 17 * 60)
        let longStart = now.addingTimeInterval(-49 * 3600 - 17 * 60)
        let responses = [
            UsageResponse(time: shortStart.addingTimeInterval(10 * 60), model: model, source: .app, tokens: TokenCounts(input: 10), sessionID: "short", toolCalls: []),
            UsageResponse(time: shortStart.addingTimeInterval(24 * 3600 + 10 * 60), model: model, source: .app, tokens: TokenCounts(output: 20), sessionID: "short", toolCalls: []),
        ]
        for start in [shortStart, longStart] {
            let report = UsageReport(responses: responses, range: .cycle, now: now, cycleStart: start)
            let chart = report.chart(range: .cycle, now: now)
            XCTAssertEqual(chart.buckets.reduce(0) { $0 + $1.subtotal.tokens.total }, report.overall.tokens.total)
            XCTAssertEqual(chart.buckets.first?.start, UsageCalendar.shanghai.dateInterval(of: chart.unit == .hour ? .hour : .day, for: start)?.start)
        }
    }

    func testISOWeekFallbackStartsMondayInShanghai() throws {
        for dateText in ["2026-12-25T12:00:00+08:00", "2026-12-27T12:00:00+08:00"] {
            let date = try XCTUnwrap(RemoteSyncDateFormatting.parseISO8601(dateText))
            let window = LocalCycleWindows(accounts: [], now: date)[.other]
            XCTAssertEqual(RemoteSyncDateFormatting.iso8601Shanghai(window.start), "2026-12-21T00:00:00+08:00")
        }
    }

    func testWeeklyCycleStartUsesLiveQuotaThenCalendarFallback() throws {
        let futureReset = now.addingTimeInterval(3 * 86_400)
        let recentReset = now.addingTimeInterval(-3 * 86_400)
        let oldReset = now.addingTimeInterval(-8 * 86_400)
        func account(reset: Date) -> AppAccountIdentity {
            AppAccountIdentity(
                name: "Cycle User",
                email: "cycle@example.com",
                quota: AppAccountQuotaSnapshot(
                    observedAt: RemoteSyncDateFormatting.iso8601Shanghai(now),
                    source: "test",
                    buckets: [AppAccountQuotaBucket(
                        bucketID: "weekly",
                        label: "Weekly",
                        window: "weekly",
                        remainingFraction: 0.5,
                        resetTime: RemoteSyncDateFormatting.iso8601Shanghai(reset)
                    )]
                )
            )
        }

        let beforeReset = LocalCycleWindows(accounts: [account(reset: futureReset)], now: now)[.gemini]
        XCTAssertEqual(beforeReset.state, .active)
        XCTAssertEqual(beforeReset.start, min(futureReset.addingTimeInterval(-7 * 86_400), now))

        let afterReset = LocalCycleWindows(accounts: [account(reset: recentReset)], now: now)[.gemini]
        XCTAssertEqual(afterReset.state, .resetIdle)
        XCTAssertEqual(afterReset.start, recentReset)

        let fallback = LocalCycleWindows(accounts: [account(reset: oldReset)], now: now)[.gemini]
        XCTAssertEqual(fallback.state, .calendarWeek)
        XCTAssertEqual(fallback.start, UsageCalendar.startOfISOWeek(for: now))
    }

    private func localWindows(remaining: Double, reset: Date?, observed: Date, previous: LocalCycleWindows? = nil) -> LocalCycleWindows {
        let bucket = AppAccountQuotaBucket(
            bucketID: "3p-weekly", label: "Claude", window: "weekly", remainingFraction: remaining,
            resetTime: reset.map { RemoteSyncDateFormatting.iso8601Shanghai($0) }
        )
        let quota = AppAccountQuotaSnapshot(
            observedAt: RemoteSyncDateFormatting.iso8601Shanghai(observed), source: "test",
            buckets: [
                bucket,
                AppAccountQuotaBucket(bucketID: "gemini", label: "Gemini", window: "week", remainingFraction: 0.9475,
                                      resetTime: RemoteSyncDateFormatting.iso8601Shanghai(now.addingTimeInterval(7 * 86_400 - 70))),
                AppAccountQuotaBucket(bucketID: "3p", label: "Claude", window: "5h", remainingFraction: 0, resetTime: nil)
            ]
        )
        return LocalCycleWindows(accounts: [AppAccountIdentity(name: "A", email: "a@example.org", quota: quota)],
                                 now: now, previous: previous)
    }

    private func cycleResponse(_ model: String, _ seconds: TimeInterval) -> UsageResponse {
        UsageResponse(time: now.addingTimeInterval(seconds), model: model, source: .app,
                      tokens: TokenCounts(input: 10, output: 2, cache: 0), sessionID: model, toolCalls: ["test"])
    }

    func testShortActiveCyclesStayHourlyUntilCalendarUsageIsIncluded() {
        let monday = UsageCalendar.startOfISOWeek(for: now)
        XCTAssertGreaterThan(now.timeIntervalSince(monday), 48 * 3600)
        let windows = localWindows(remaining: 0.7, reset: now.addingTimeInterval(7 * 86_400 - 50), observed: now)
        let start = now.addingTimeInterval(-70)
        let responses = [cycleResponse("gemini", -70), cycleResponse("claude", -20)]
        let report = UsageReport(responses: responses, range: .cycle, now: now, cycleWindows: windows)
        XCTAssertEqual(windows.chartStart, start)
        XCTAssertEqual(report.cycleStart, start)
        XCTAssertEqual(report.chartInterval?.lowerBound, start)
        XCTAssertEqual(report.chart(range: .cycle, now: now).unit, .hour)

        let mixed = UsageReport(responses: responses + [cycleResponse("other", -3600)],
                                range: .cycle, now: now, cycleWindows: windows)
        XCTAssertEqual(mixed.chartInterval?.lowerBound, monday)
        let chart = mixed.chart(range: .cycle, now: now)
        XCTAssertEqual(chart.unit, .day)
        XCTAssertEqual(chart.buckets.reduce(0) { $0 + $1.subtotal.tokens.total }, 36)
    }

    func testLocalCycleFiltersEachFamilyAtExactBoundariesAndKeepsTotals() throws {
        let windows = localWindows(remaining: 0, reset: now.addingTimeInterval(7 * 86_400 - 50),
                                   observed: now.addingTimeInterval(-10))
        let responses = [
            cycleResponse("argon", -71), cycleResponse("argon", -70), cycleResponse("gemini", 0),
            cycleResponse("gemini", 0.1), cycleResponse("gpt", -51), cycleResponse("claude", -50),
            cycleResponse("codex", -10), cycleResponse("openai", -9), cycleResponse("o3", 0),
            cycleResponse("other", -100)
        ]
        let report = UsageReport(responses: responses, range: .cycle, now: now, cycleWindows: windows)
        XCTAssertEqual(report.overall.responses, 5)
        XCTAssertEqual(report.overall.tokens.total, 60)
        XCTAssertEqual(report.overall.toolCalls, 5)
        XCTAssertEqual(report.models.compactMap(\.id).sorted(), ["argon", "claude", "codex", "gemini", "other"])
        XCTAssertEqual(report.chart(range: .cycle, now: now).buckets.reduce(0) { $0 + $1.subtotal.tokens.total }, 60)
        XCTAssertEqual(UsageReport(responses: responses, range: .all, now: now, cycleWindows: windows).overall.responses, 10)
    }

    func testLocalResetIdleRejectsMondayHistoryAndSessionPrompts() {
        let windows = localWindows(remaining: 0.9999, reset: nil, observed: now)
        XCTAssertEqual(windows[.claudeGPT].state, .resetIdle)
        XCTAssertEqual(windows[.other].start, UsageCalendar.startOfISOWeek(for: now))
        let inputs = ["claude", "gemini"].map { UsageUserInput(time: now, source: .app, sessionID: $0) }
        let report = UsageReport(responses: [cycleResponse("claude", -20), cycleResponse("gemini", -20)],
                                 userInputs: inputs, range: .cycle, now: now, cycleWindows: windows)
        XCTAssertEqual(report.overall.tokens.total, 12)
        XCTAssertEqual(report.overall.userPrompts, 1)
        XCTAssertEqual(report.models.first?.id, "gemini")
    }

    func testFirstExhaustionSurvivesReloadAndNextCycleUnlocks() throws {
        let reset = now.addingTimeInterval(86_400)
        let first = localWindows(remaining: 0, reset: reset, observed: now.addingTimeInterval(-600))
        let saved = try JSONEncoder().encode(first)
        XCTAssertFalse(String(decoding: saved, as: UTF8.self).contains("a@example.org"))
        let previous = try JSONDecoder().decode(LocalCycleWindows.self, from: saved)
        let again = localWindows(remaining: 0, reset: reset.addingTimeInterval(30), observed: now, previous: previous)
        XCTAssertEqual(again[.claudeGPT].exhaustedAt, now.addingTimeInterval(-600))
        let missing = localWindows(remaining: 0, reset: nil, observed: now, previous: again)
        XCTAssertEqual(missing[.claudeGPT].exhaustedAt, now.addingTimeInterval(-600))
        let next = localWindows(remaining: 0.95, reset: reset.addingTimeInterval(86_400), observed: now, previous: again)
        XCTAssertEqual(next[.claudeGPT].state, .active)
        XCTAssertNil(next[.claudeGPT].exhaustedAt)
    }

    func testScannerRebuildsOnFamilyChangeAndFutureEventWithoutFileChanges() async throws {
        let root = try makeTemporaryRoot()
        defer { try? FileManager.default.removeItem(at: root) }
        let scanner = TranscriptScanner(geminiRoot: root)
        let stamp = RemoteSyncDateFormatting.iso8601Shanghai(now.addingTimeInterval(1))
        try write(response(stamp, fields: #","input_tokens":10"#) + "\n",
                  to: "antigravity-cli/logs/transcript_full.jsonl", under: root)
        let idle = localWindows(remaining: 1, reset: nil, observed: now)
        let active = localWindows(remaining: 0.5, reset: now.addingTimeInterval(86_400), observed: now)
        let initial = await scanner.refresh(now: now, cycleWindows: idle)
        XCTAssertEqual(initial?.reports[.cycle]?.overall.responses, 0)
        let changed = await scanner.refresh(now: now, cycleWindows: active)
        XCTAssertNotNil(changed)
        let stable = await scanner.refresh(now: now, cycleWindows: active)
        XCTAssertNil(stable)
        let tick = await scanner.refresh(now: now.addingTimeInterval(1), cycleWindows: active)
        XCTAssertEqual(tick?.reports[.cycle]?.overall.responses, 1)
    }

    private func response(_ timestamp: String, fields: String) -> String {
        #"{"type":"PLANNER_RESPONSE","created_at":"\#(timestamp)","model":"\#(model)"\#(fields)}"#
    }

    private func makeTemporaryRoot() throws -> URL {
        let root = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: false)
        return root
    }

    private func write(_ contents: String, to relativePath: String, under root: URL) throws {
        let url = root.appending(path: relativePath)
        try FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
        try Data(contents.utf8).write(to: url)
    }
}
