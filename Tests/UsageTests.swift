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
        XCTAssertEqual(parsedB.quota?.buckets.count, 2)
        let claudeBucket = parsedB.quota?.buckets.first(where: { $0.label == "Claude" })
        XCTAssertEqual(claudeBucket?.remainingFraction, 0.0)

        let malformed = #"{"name":"Safe","email":"safe@example.com","quotaInfo":"invalid","cascadeModelConfigData":123}"#
        let parsedMalformed = try decoder.decode(AppAccountIdentity.self, from: Data(malformed.utf8))
        XCTAssertEqual(parsedMalformed.email, "safe@example.com")
        XCTAssertNil(parsedMalformed.quota)

        // Cached remote sync accounts strip time-sensitive quota while preserving tier metadata.
        let cached = RemoteSyncAccount.normalized([RemoteSyncAccount(parsedA)], keepQuota: false)
        XCTAssertEqual(cached.first?.tierName, "Google AI Ultra")
        XCTAssertNil(cached.first?.quota)

        // Regression: Shape B models in the same family with different fractions merge into one unique bucket
        // (keeping the lower remainingFraction & earlier resetTime); invalid resetTime is stripped; "24_hour" -> "daily".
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
                "label": "Gemini 2.5 Pro",
                "modelOrAlias": { "model": "MODEL_GOOGLE_GEMINI_2_5_PRO" },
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
        let geminiEdge = parsedEdge.quota?.buckets.first(where: { $0.label == "Gemini Pro" })
        XCTAssertEqual(geminiEdge?.remainingFraction, 0.25)
        XCTAssertEqual(geminiEdge?.resetTime, "2099-01-03T00:00:00Z")
        let gptEdge = parsedEdge.quota?.buckets.first(where: { $0.label == "GPT" })
        XCTAssertEqual(gptEdge?.remainingFraction, 0.5)
        XCTAssertNil(gptEdge?.resetTime)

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
