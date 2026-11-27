import Foundation
import XCTest

@MainActor
final class UsageTests: XCTestCase {
    private let now = Date(timeIntervalSince1970: 1_767_312_000) // 2026-01-02 00:00 UTC
    private let model = "MODEL_GOOGLE_GEMINI_INTERNAL_BYOM"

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
