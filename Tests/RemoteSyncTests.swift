import Darwin
import Foundation
import os
import XCTest

private final class MockRemoteSyncURLProtocol: URLProtocol, @unchecked Sendable {
    static let handlerLock = OSAllocatedUnfairLock<(@Sendable (URLRequest, Data?) throws -> (HTTPURLResponse, Data))?>(initialState: nil)
    private let stopped = OSAllocatedUnfairLock<Bool>(initialState: false)

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

    override func startLoading() {
        let handler = Self.handlerLock.withLock { $0 }
        guard let handler else {
            client?.urlProtocol(self, didFailWithError: URLError(.badURL))
            return
        }
        let body = Self.readBody(from: request)
        do {
            let (response, data) = try handler(request, body)
            if (300...399).contains(response.statusCode),
               let location = response.value(forHTTPHeaderField: "Location"),
               let redirectURL = URL(string: location) {
                let redirected = URLRequest(url: redirectURL)
                client?.urlProtocol(self, wasRedirectedTo: redirected, redirectResponse: response)
                // If the session delegate declines the redirect (`completionHandler(nil)`),
                // URLSession expects the original 3xx response to finish loading.
                if stopped.withLock({ $0 }) { return }
            }
            client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
            client?.urlProtocol(self, didLoad: data)
            client?.urlProtocolDidFinishLoading(self)
        } catch {
            client?.urlProtocol(self, didFailWithError: error)
        }
    }

    override func stopLoading() {
        stopped.withLock { $0 = true }
    }

    private static func readBody(from request: URLRequest) -> Data? {
        if let body = request.httpBody {
            return body
        }
        guard let stream = request.httpBodyStream else { return nil }
        stream.open()
        defer { stream.close() }
        var data = Data()
        var buffer = [UInt8](repeating: 0, count: 4096)
        while stream.hasBytesAvailable {
            let count = stream.read(&buffer, maxLength: buffer.count)
            if count > 0 {
                data.append(buffer, count: count)
            } else {
                break
            }
        }
        return data
    }
}

@MainActor
final class RemoteSyncTests: XCTestCase {
    private let shanghai = UsageCalendar.shanghai

    override func tearDown() {
        MockRemoteSyncURLProtocol.handlerLock.withLock { $0 = nil }
        super.tearDown()
    }

    // MARK: - URL Validation & Backoff

    func testURLValidationAcceptsHTTPAndHTTPSAndRejectsInvalidInputs() {
        XCTAssertEqual(RemoteSyncURLValidator.validate(""), .empty)
        XCTAssertEqual(RemoteSyncURLValidator.validate("   "), .empty)

        XCTAssertNotNil(RemoteSyncURLValidator.validate("https://panel.example.com/api/v1/usage/push").url)
        XCTAssertNotNil(RemoteSyncURLValidator.validate("http://192.168.1.10:8080/ingest").url)
        XCTAssertNotNil(RemoteSyncURLValidator.validate("http://100.64.0.12:3000/push").url)

        for invalid in [
            "ftp://example.com/push",
            "panel.example.com/push",
            "https://",
            "https://example.com/has space",
            "https://example.com/line\nbreak",
            "http://example.com:99999/push",
        ] {
            XCTAssertNotNil(RemoteSyncURLValidator.validate(invalid).errorMessage, "Expected invalid: \(invalid)")
        }

        var config = RemoteSyncConfig.defaultConfig(deviceID: "dev-1")
        config.endpointURL = "http://100.64.0.12:8080/push"
        config.token = "secret"
        XCTAssertTrue(config.isPlainHTTPWithToken)

        config.endpointURL = "https://panel.example.com/push"
        XCTAssertFalse(config.isPlainHTTPWithToken)
    }

    func testBackoffScalesExponentiallyAndCapsAtSixtyMinutes() {
        XCTAssertEqual(RemoteSyncBackoff.delaySeconds(intervalMinutes: 5, consecutiveFailures: 0), 5 * 60)
        XCTAssertEqual(RemoteSyncBackoff.delaySeconds(intervalMinutes: 5, consecutiveFailures: 1), 10 * 60)
        XCTAssertEqual(RemoteSyncBackoff.delaySeconds(intervalMinutes: 5, consecutiveFailures: 2), 20 * 60)
        XCTAssertEqual(RemoteSyncBackoff.delaySeconds(intervalMinutes: 5, consecutiveFailures: 3), 40 * 60)
        XCTAssertEqual(RemoteSyncBackoff.delaySeconds(intervalMinutes: 5, consecutiveFailures: 4), 60 * 60)
        XCTAssertEqual(RemoteSyncBackoff.delaySeconds(intervalMinutes: 60, consecutiveFailures: 2), 60 * 60)
    }

    // MARK: - Config Persistence (0600)

    func testConfigStorePersistsStableDeviceIDAndRestrictsFilePermissions() throws {
        let dir = FileManager.default.temporaryDirectory.appending(path: "agy-sync-test-\(UUID().uuidString)", directoryHint: .isDirectory)
        defer { try? FileManager.default.removeItem(at: dir) }
        let fileURL = dir.appending(path: "remote-sync.json")
        let store = RemoteSyncConfigStore(fileURL: fileURL)

        let initial = store.load()
        XCTAssertFalse(initial.enabled)
        XCTAssertFalse(initial.deviceID.isEmpty)

        var updated = initial
        updated.enabled = true
        updated.endpointURL = "https://board.home.arpa/api/push"
        updated.token = "family-secret-token"
        updated.intervalMinutes = 15
        updated.memberDisplayName = "小明"
        updated.deviceLabel = "MacBook Pro"
        updated.cachedAccounts = [RemoteSyncAccount(name: "Xiao Ming", email: "ming@example.com")]
        updated.accountObservedAt = Date(timeIntervalSince1970: 1_767_312_000)
        try store.save(updated)

        var info = stat()
        XCTAssertEqual(stat(fileURL.path, &info), 0)
        XCTAssertEqual(info.st_mode & 0o777, 0o600)

        let reloaded = store.load()
        XCTAssertEqual(reloaded.enabled, true)
        XCTAssertEqual(reloaded.endpointURL, "https://board.home.arpa/api/push")
        XCTAssertEqual(reloaded.token, "family-secret-token")
        XCTAssertEqual(reloaded.intervalMinutes, 15)
        XCTAssertEqual(reloaded.memberDisplayName, "小明")
        XCTAssertEqual(reloaded.deviceLabel, "MacBook Pro")
        XCTAssertEqual(reloaded.deviceID, initial.deviceID)
        XCTAssertEqual(reloaded.cachedAccounts, updated.cachedAccounts)
        XCTAssertNotNil(reloaded.accountObservedAt)
    }

    // MARK: - Aggregation & JSON Schema Fidelity

    func testRemoteUsageBuilderWindowsBucketsAndExplicitNullSerialization() throws {
        // 2026-04-10 15:30:00 +08:00
        let now = try XCTUnwrap(RemoteSyncDateFormatting.parseISO8601("2026-04-10T15:30:00+08:00"))
        let tCurrentHour = try XCTUnwrap(RemoteSyncDateFormatting.parseISO8601("2026-04-10T15:10:00+08:00"))
        let tYesterdayHour = try XCTUnwrap(RemoteSyncDateFormatting.parseISO8601("2026-04-09T10:20:00+08:00"))
        let tOutside48h = try XCTUnwrap(RemoteSyncDateFormatting.parseISO8601("2026-04-08T15:59:59+08:00"))
        let tOutside90d = try XCTUnwrap(RemoteSyncDateFormatting.parseISO8601("2026-01-10T23:59:59+08:00"))

        let responses = [
            UsageResponse(
                time: tCurrentHour,
                model: "MODEL_GOOGLE_GEMINI_2_5_PRO",
                source: .app,
                tokens: TokenCounts(input: 100, output: 50, cache: 300),
                sessionID: "s1",
                toolCalls: ["read_file", "edit_file"]
            ),
            UsageResponse(
                time: tCurrentHour,
                model: nil,
                source: .cli,
                tokens: TokenCounts(input: 0, output: 20, cache: 0),
                sessionID: "s2",
                toolCalls: []
            ),
            UsageResponse(
                time: tYesterdayHour,
                model: "MODEL_GOOGLE_GEMINI_2_5_PRO",
                source: .app,
                tokens: TokenCounts(input: 10, output: 5, cache: 0),
                sessionID: "s3",
                toolCalls: ["bash"]
            ),
            UsageResponse(
                time: tOutside48h,
                model: "claude-opus-4-5-thinking",
                source: .cli,
                tokens: TokenCounts(input: 200, output: 100, cache: 0),
                sessionID: "s4",
                toolCalls: []
            ),
            UsageResponse(
                time: tOutside90d,
                model: "MODEL_GOOGLE_GEMINI_2_5_PRO",
                source: .app,
                tokens: TokenCounts(input: 999, output: 1, cache: 0),
                sessionID: "s5",
                toolCalls: []
            ),
        ]
        let userInputs = [
            UsageUserInput(time: tCurrentHour, source: .app, sessionID: "s1"),
            UsageUserInput(time: tCurrentHour, source: .cli, sessionID: "s2"),
            UsageUserInput(time: tOutside90d, source: .app, sessionID: "s5"),
        ]

        let usage = RemoteUsageBuilder.build(
            responses: responses,
            userInputs: userInputs,
            fileCount: 5,
            readFailures: 0,
            now: now,
            calendar: shanghai
        )

        XCTAssertEqual(usage.summary.today.overall.totalTokens, 470)
        XCTAssertEqual(usage.summary.today.overall.responses, 2)
        XCTAssertEqual(usage.summary.today.overall.toolCalls, 2)
        XCTAssertEqual(usage.summary.today.overall.userPrompts, 2)
        XCTAssertEqual(usage.summary.week.overall.totalTokens, 470 + 15 + 300)
        XCTAssertEqual(usage.summary.all.overall.totalTokens, 470 + 15 + 300 + 1000)

        // 48h window includes tCurrentHour (2 buckets) and tYesterdayHour (1 bucket), excludes tOutside48h & tOutside90d
        XCTAssertEqual(usage.buckets.hourlyWindowHours, 48)
        XCTAssertEqual(usage.buckets.hourly.count, 3)
        XCTAssertEqual(usage.buckets.hourlyPrompts.count, 2)

        // 90d window (2026-01-11 .. 2026-04-10) excludes tOutside90d (2026-01-10)
        XCTAssertEqual(usage.buckets.dailyWindowDays, 90)
        XCTAssertEqual(usage.buckets.daily.count, 4)
        XCTAssertEqual(usage.buckets.dailyPrompts.count, 2)

        let config = RemoteSyncConfig.defaultConfig(deviceID: "device-fixed-uuid")
        let device = RemoteDeviceInfo(
            hostname: "TestMac",
            platform: "macos",
            osVersion: "macOS 15.4",
            arch: "arm64",
            clientKind: "macos-app",
            clientVersion: "1.0.0"
        )
        let payload = RemoteSyncPayload.make(
            config: config,
            deviceInfo: device,
            liveAccounts: nil,
            liveObservedAt: nil,
            usage: usage,
            trigger: .test,
            now: now,
            eventID: "evt-123"
        )

        let data = try payload.encodedJSON(prettyPrinted: false)
        let json = try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? [String: Any])
        XCTAssertEqual(json["schema_version"] as? Int, 1)
        XCTAssertEqual(json["event_id"] as? String, "evt-123")
        XCTAssertEqual(json["trigger"] as? String, "test")
        XCTAssertEqual(json["timezone"] as? String, "Asia/Shanghai")
        XCTAssertEqual(json["sent_at"] as? String, "2026-04-10T15:30:00+08:00")

        // Verify explicit JSON nulls exist for nullable required fields.
        let deviceDict = try XCTUnwrap(json["device"] as? [String: Any])
        XCTAssertTrue(deviceDict.keys.contains("label"))
        XCTAssertTrue(deviceDict["label"] is NSNull)

        let memberDict = try XCTUnwrap(json["member"] as? [String: Any])
        XCTAssertEqual(memberDict["account_source"] as? String, "none")
        XCTAssertTrue(memberDict["display_name"] is NSNull)
        XCTAssertTrue(memberDict["primary_account"] is NSNull)
        XCTAssertTrue(memberDict["account_observed_at"] is NSNull)

        let usageDict = try XCTUnwrap(json["usage"] as? [String: Any])
        let summaryDict = try XCTUnwrap(usageDict["summary"] as? [String: Any])
        let todayDict = try XCTUnwrap(summaryDict["today"] as? [String: Any])
        let todayModels = try XCTUnwrap(todayDict["models"] as? [[String: Any]])
        let unknownModel = try XCTUnwrap(todayModels.first { ($0["display_name"] as? String) == "未知模型" })
        XCTAssertTrue(unknownModel.keys.contains("model"))
        XCTAssertTrue(unknownModel["model"] is NSNull)
        XCTAssertTrue(unknownModel.keys.contains("cache_share"))
        XCTAssertTrue(unknownModel["cache_share"] is NSNull)
    }

    func testMemberAccountFallbackPriorityLiveCachedNone() throws {
        let now = try XCTUnwrap(RemoteSyncDateFormatting.parseISO8601("2026-04-10T15:30:00+08:00"))
        let cachedTime = try XCTUnwrap(RemoteSyncDateFormatting.parseISO8601("2026-04-09T12:00:00+08:00"))
        var config = RemoteSyncConfig.defaultConfig(deviceID: "dev-1")
        config.cachedAccounts = [RemoteSyncAccount(name: "Cached User", email: "cached@example.com")]
        config.accountObservedAt = cachedTime

        let device = RemoteDeviceInfo(
            hostname: "TestMac", platform: "macos", osVersion: "macOS 15.4",
            arch: "arm64", clientKind: "macos-app", clientVersion: "1.0.0"
        )
        let emptyUsage = RemoteUsageData.empty(now: now)

        let livePayload = RemoteSyncPayload.make(
            config: config,
            deviceInfo: device,
            liveAccounts: [RemoteSyncAccount(name: "Live User", email: "live@example.com")],
            liveObservedAt: now,
            usage: emptyUsage,
            trigger: .scheduled,
            now: now
        )
        XCTAssertEqual(livePayload.member.accountSource, .live)
        XCTAssertEqual(livePayload.member.primaryAccount?.email, "live@example.com")

        let cachedPayload = RemoteSyncPayload.make(
            config: config,
            deviceInfo: device,
            liveAccounts: [],
            liveObservedAt: nil,
            usage: emptyUsage,
            trigger: .scheduled,
            now: now
        )
        XCTAssertEqual(cachedPayload.member.accountSource, .cached)
        XCTAssertEqual(cachedPayload.member.primaryAccount?.email, "cached@example.com")
        XCTAssertEqual(cachedPayload.member.accountObservedAt, "2026-04-09T12:00:00+08:00")
    }

    // MARK: - HTTP Client Headers, Auth, Redirect Rejection & Errors

    func testClientSendsExpectedHeadersAndOptionalBearerToken() async throws {
        let capturedLock = OSAllocatedUnfairLock<[(URLRequest, Data?)]>(initialState: [])
        MockRemoteSyncURLProtocol.handlerLock.withLock {
            $0 = { request, body in
                capturedLock.withLock { $0.append((request, body)) }
                let response = HTTPURLResponse(
                    url: request.url!,
                    statusCode: 202,
                    httpVersion: "HTTP/1.1",
                    headerFields: nil
                )!
                return (response, Data(#"{"ok":true}"#.utf8))
            }
        }

        let session = makeMockSession()
        let client = RemoteSyncClient(session: session)
        let now = Date(timeIntervalSince1970: 1_767_312_000)
        var config = RemoteSyncConfig.defaultConfig(deviceID: "dev-abc")
        config.endpointURL = "https://board.example.com/api/v1/usage/push"
        let device = RemoteDeviceInfo(
            hostname: "MacMini", platform: "macos", osVersion: "macOS 15.4",
            arch: "arm64", clientKind: "macos-app", clientVersion: "1.2.3"
        )
        let payload = RemoteSyncPayload.make(
            config: config, deviceInfo: device, liveAccounts: nil, liveObservedAt: nil,
            usage: .empty(now: now), trigger: .manual, now: now, eventID: "evt-1"
        )

        let res1 = try await client.push(payload: payload, to: config.endpointURL, token: "my-secret", now: now)
        XCTAssertEqual(res1.statusCode, 202)

        _ = try await client.push(payload: payload, to: config.endpointURL, token: "", now: now)

        let captured = capturedLock.withLock { $0 }
        XCTAssertEqual(captured.count, 2)
        XCTAssertEqual(captured[0].0.httpMethod, "POST")
        XCTAssertEqual(captured[0].0.value(forHTTPHeaderField: "Authorization"), "Bearer my-secret")
        XCTAssertEqual(captured[0].0.value(forHTTPHeaderField: "X-Usage-Schema-Version"), "1")
        XCTAssertEqual(captured[0].0.value(forHTTPHeaderField: "X-Device-Id"), "dev-abc")
        XCTAssertEqual(captured[0].0.value(forHTTPHeaderField: "User-Agent"), "AntigravityUsageBar/1.2.3 (macos)")
        XCTAssertNotNil(captured[0].1)

        XCTAssertNil(captured[1].0.value(forHTTPHeaderField: "Authorization"))
    }

    func testClientRejectsUnauthorizedAndExtractsServerMessage() async throws {
        MockRemoteSyncURLProtocol.handlerLock.withLock {
            $0 = { request, _ in
                let response = HTTPURLResponse(
                    url: request.url!,
                    statusCode: 401,
                    httpVersion: "HTTP/1.1",
                    headerFields: ["Content-Type": "application/json"]
                )!
                return (response, Data(#"{"error":"invalid family token"}"#.utf8))
            }
        }

        let client = RemoteSyncClient(session: makeMockSession())
        let config = RemoteSyncConfig.defaultConfig(deviceID: "dev-1")
        let device = RemoteDeviceInfo(
            hostname: "Mac", platform: "macos", osVersion: "macOS 15.4",
            arch: "arm64", clientKind: "macos-app", clientVersion: "1.0.0"
        )
        let payload = RemoteSyncPayload.make(
            config: config, deviceInfo: device, liveAccounts: nil, liveObservedAt: nil,
            usage: .empty(), trigger: .test
        )

        do {
            _ = try await client.push(payload: payload, to: "https://board.example.com/push", token: "bad")
            XCTFail("Expected unauthorized error")
        } catch let error as RemoteSyncError {
            XCTAssertTrue(error.isAuthError)
            XCTAssertEqual(error, .unauthorized(statusCode: 401, detail: "invalid family token"))
        }
    }

    func testClientBlocksRedirectsWithoutForwardingToken() async throws {
        let requestsLock = OSAllocatedUnfairLock<[String]>(initialState: [])
        MockRemoteSyncURLProtocol.handlerLock.withLock {
            $0 = { request, _ in
                requestsLock.withLock { $0.append(request.url?.absoluteString ?? "") }
                let response = HTTPURLResponse(
                    url: request.url!,
                    statusCode: 302,
                    httpVersion: "HTTP/1.1",
                    headerFields: ["Location": "https://evil.example.net/steal"]
                )!
                return (response, Data())
            }
        }

        let client = RemoteSyncClient(session: makeMockSession())
        let config = RemoteSyncConfig.defaultConfig(deviceID: "dev-1")
        let device = RemoteDeviceInfo(
            hostname: "Mac", platform: "macos", osVersion: "macOS 15.4",
            arch: "arm64", clientKind: "macos-app", clientVersion: "1.0.0"
        )
        let payload = RemoteSyncPayload.make(
            config: config, deviceInfo: device, liveAccounts: nil, liveObservedAt: nil,
            usage: .empty(), trigger: .test
        )

        do {
            _ = try await client.push(payload: payload, to: "https://board.example.com/push", token: "secret")
            XCTFail("Expected redirectBlocked error")
        } catch let error as RemoteSyncError {
            XCTAssertEqual(error, .redirectBlocked(statusCode: 302))
        }
        XCTAssertEqual(requestsLock.withLock { $0 }, ["https://board.example.com/push"])
    }

    // MARK: - Manager State Flow

    func testManagerManualPushSuccessAndFailureUpdatesPhaseAndBackoff() async throws {
        let dir = FileManager.default.temporaryDirectory.appending(path: "agy-mgr-test-\(UUID().uuidString)", directoryHint: .isDirectory)
        defer { try? FileManager.default.removeItem(at: dir) }
        let store = RemoteSyncConfigStore(fileURL: dir.appending(path: "remote-sync.json"))

        let statusLock = OSAllocatedUnfairLock<Int>(initialState: 500)
        MockRemoteSyncURLProtocol.handlerLock.withLock {
            $0 = { request, _ in
                let code = statusLock.withLock { $0 }
                let response = HTTPURLResponse(url: request.url!, statusCode: code, httpVersion: "HTTP/1.1", headerFields: nil)!
                let body = code == 200 ? Data() : Data(#"{"message":"server busy"}"#.utf8)
                return (response, body)
            }
        }

        let fixedNow = Date(timeIntervalSince1970: 1_767_312_000)
        let manager = RemoteSyncManager(
            configStore: store,
            client: RemoteSyncClient(session: makeMockSession()),
            deviceInfo: RemoteDeviceInfo(
                hostname: "MacBook", platform: "macos", osVersion: "macOS 15.4",
                arch: "arm64", clientKind: "macos-app", clientVersion: "1.0.0"
            ),
            nowProvider: { fixedNow }
        )
        manager.updateConfig {
            $0.endpointURL = "http://127.0.0.1:8080/push"
            $0.memberDisplayName = "爸爸"
        }

        let failed = await manager.performPush(trigger: .scheduled, refreshLocal: false)
        XCTAssertFalse(failed)
        XCTAssertEqual(manager.consecutiveFailures, 1)
        if case .failed(let message, _, let isAuth) = manager.phase {
            XCTAssertFalse(isAuth)
            XCTAssertTrue(message.contains("server busy"))
        } else {
            XCTFail("Expected failed phase")
        }

        statusLock.withLock { $0 = 200 }
        let ok = await manager.performPush(trigger: .manual, refreshLocal: false)
        XCTAssertTrue(ok)
        XCTAssertEqual(manager.consecutiveFailures, 0)
        XCTAssertEqual(manager.lastSuccessAt, fixedNow)
        XCTAssertEqual(manager.phase, .succeeded(at: fixedNow, statusCode: 200))

        let preview = try XCTUnwrap(manager.previewPayloadJSON())
        XCTAssertTrue(preview.contains("\"schema_version\" : 1"))
        XCTAssertTrue(preview.contains("\"display_name\" : \"爸爸\""))
    }

    func testTokenValidationAndOverflowClampingAndDeviceInfo() async throws {
        XCTAssertNil(RemoteSyncTokenValidator.validate(""))
        XCTAssertNil(RemoteSyncTokenValidator.validate("  valid-token_123.abc  "))
        XCTAssertNotNil(RemoteSyncTokenValidator.validate("line1\nline2"))
        XCTAssertNotNil(RemoteSyncTokenValidator.validate("token\r\nX-Inject: 1"))
        XCTAssertNotNil(RemoteSyncTokenValidator.validate("中文密钥"))

        var metrics = RemoteTokenMetrics()
        metrics.inputTokens = Int64.max - 10
        metrics.outputTokens = 100
        metrics.cacheReadTokens = 100
        XCTAssertEqual(metrics.totalTokens, Int64.max)
        XCTAssertNotNil(metrics.cacheShare)

        let info = RemoteDeviceInfo.current(clientVersionOverride: "1.0.0")
        XCTAssertFalse(info.hostname.isEmpty)
        XCTAssertEqual(info.platform, "macos")

        let client = RemoteSyncClient(session: makeMockSession())
        let payload = RemoteSyncPayload.make(
            config: RemoteSyncConfig.defaultConfig(deviceID: "dev-1"),
            deviceInfo: info,
            liveAccounts: [
                RemoteSyncAccount(name: "  ", email: "  "),
                RemoteSyncAccount(name: "Bob", email: "bob@example.com"),
                RemoteSyncAccount(name: "Alice", email: "alice@example.com"),
                RemoteSyncAccount(name: "Alice Dup", email: "ALICE@example.com"),
            ],
            liveObservedAt: nil,
            usage: .empty(),
            trigger: .test
        )
        XCTAssertEqual(payload.member.accounts.map(\.email), ["alice@example.com", "bob@example.com"])

        do {
            _ = try await client.push(payload: payload, to: "https://board.example.com/push", token: "bad\ntoken")
            XCTFail("Expected invalidToken error")
        } catch let error as RemoteSyncError {
            if case .invalidToken = error {
                // expected
            } else {
                XCTFail("Unexpected error: \(error)")
            }
        }
    }

    func testCorruptedConfigIsNotOverwrittenByAccountCache() throws {
        let dir = FileManager.default.temporaryDirectory.appending(path: "agy-corrupt-test-\(UUID().uuidString)", directoryHint: .isDirectory)
        defer { try? FileManager.default.removeItem(at: dir) }
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        let fileURL = dir.appending(path: "remote-sync.json")
        let corruptRaw = "{not valid json"
        try corruptRaw.write(to: fileURL, atomically: true, encoding: .utf8)

        let store = RemoteSyncConfigStore(fileURL: fileURL)
        let loaded = store.loadResult()
        XCTAssertNotNil(loaded.loadError)

        let manager = RemoteSyncManager(
            configStore: store,
            client: RemoteSyncClient(session: makeMockSession()),
            deviceInfo: RemoteDeviceInfo(
                hostname: "MacBook", platform: "macos", osVersion: "macOS 15.4",
                arch: "arm64", clientKind: "macos-app", clientVersion: "1.0.0"
            )
        )
        XCTAssertNotNil(manager.lastLoadError)
        let sampleAccount = try JSONDecoder().decode(
            AppAccountIdentity.self,
            from: Data(#"{"name":"Xiao Ming","email":"ming@example.com"}"#.utf8)
        )
        manager.updateObservedData(snapshot: nil, accounts: [sampleAccount])

        // Corrupted file must remain untouched until user explicitly saves new config.
        XCTAssertEqual(try String(contentsOf: fileURL, encoding: .utf8), corruptRaw)

        manager.updateConfig {
            $0.endpointURL = "https://board.example.com/push"
        }
        XCTAssertNil(manager.lastLoadError)
        XCTAssertEqual(store.loadResult().config.endpointURL, "https://board.example.com/push")
    }

    func testClientCapsLargeErrorBodyAt16KB() async throws {
        MockRemoteSyncURLProtocol.handlerLock.withLock {
            $0 = { request, _ in
                let response = HTTPURLResponse(
                    url: request.url!,
                    statusCode: 502,
                    httpVersion: "HTTP/1.1",
                    headerFields: nil
                )!
                let huge = Data(repeating: UInt8(ascii: "x"), count: 128 * 1024)
                return (response, huge)
            }
        }

        let client = RemoteSyncClient(session: makeMockSession())
        let payload = RemoteSyncPayload.make(
            config: RemoteSyncConfig.defaultConfig(deviceID: "dev-1"),
            deviceInfo: RemoteDeviceInfo(
                hostname: "Mac", platform: "macos", osVersion: "macOS 15.4",
                arch: "arm64", clientKind: "macos-app", clientVersion: "1.0.0"
            ),
            liveAccounts: nil,
            liveObservedAt: nil,
            usage: .empty(),
            trigger: .test
        )

        do {
            _ = try await client.push(payload: payload, to: "https://board.example.com/push", token: "")
            XCTFail("Expected httpError")
        } catch let error as RemoteSyncError {
            guard case .httpError(let statusCode, let detail) = error else {
                XCTFail("Unexpected error: \(error)")
                return
            }
            XCTAssertEqual(statusCode, 502)
            XCTAssertEqual(detail?.count, RemoteSyncProtocol.maxErrorDetailLength + 1)
        }
    }

    func testManagerBlocksReentrantPushForcesAccountRefreshAndUsesFreshUsage() async throws {
        let dir = FileManager.default.temporaryDirectory.appending(path: "agy-reentrant-test-\(UUID().uuidString)", directoryHint: .isDirectory)
        defer { try? FileManager.default.removeItem(at: dir) }
        let store = RemoteSyncConfigStore(fileURL: dir.appending(path: "remote-sync.json"))

        let requestCountLock = OSAllocatedUnfairLock<Int>(initialState: 0)
        let capturedBodiesLock = OSAllocatedUnfairLock<[Data]>(initialState: [])
        MockRemoteSyncURLProtocol.handlerLock.withLock {
            $0 = { request, body in
                requestCountLock.withLock { $0 += 1 }
                if let body {
                    capturedBodiesLock.withLock { $0.append(body) }
                }
                let response = HTTPURLResponse(url: request.url!, statusCode: 200, httpVersion: "HTTP/1.1", headerFields: nil)!
                return (response, Data())
            }
        }

        let currentNowLock = OSAllocatedUnfairLock<Date>(
            initialState: try XCTUnwrap(RemoteSyncDateFormatting.parseISO8601("2026-04-10T10:00:00+08:00"))
        )
        let manager = RemoteSyncManager(
            configStore: store,
            client: RemoteSyncClient(session: makeMockSession()),
            deviceInfo: RemoteDeviceInfo(
                hostname: "MacBook", platform: "macos", osVersion: "macOS 15.4",
                arch: "arm64", clientKind: "macos-app", clientVersion: "1.0.0"
            ),
            nowProvider: { currentNowLock.withLock { $0 } }
        )
        manager.updateConfig {
            $0.enabled = true
            $0.endpointURL = "https://board.example.com/push"
        }

        var forcedAccountFlags: [Bool] = []
        var overlapAttemptedResult: Bool?
        manager.refreshBeforePush = { forceAccount in
            forcedAccountFlags.append(forceAccount)
            // While refreshBeforePush is suspended, manager must already be in pushing state and block reentrancy.
            XCTAssertTrue(manager.isPushing)
            overlapAttemptedResult = await manager.performPush(trigger: .manual, refreshLocal: false)
        }
        manager.usageProvider = { now in
            RemoteUsageData.empty(now: now)
        }

        let ok1 = await manager.performPush(trigger: .scheduled, refreshLocal: true)
        XCTAssertTrue(ok1)
        XCTAssertEqual(overlapAttemptedResult, false)
        XCTAssertEqual(forcedAccountFlags, [true])
        XCTAssertEqual(requestCountLock.withLock { $0 }, 1)

        // Advance clock by 3 hours without any file changes: generated_at must reflect current clock.
        let later = try XCTUnwrap(RemoteSyncDateFormatting.parseISO8601("2026-04-10T13:00:00+08:00"))
        currentNowLock.withLock { $0 = later }
        let ok2 = await manager.performPush(trigger: .scheduled, refreshLocal: false)
        XCTAssertTrue(ok2)

        let bodies = capturedBodiesLock.withLock { $0 }
        XCTAssertEqual(bodies.count, 2)
        let secondJSON = try XCTUnwrap(JSONSerialization.jsonObject(with: bodies[1]) as? [String: Any])
        let secondUsage = try XCTUnwrap(secondJSON["usage"] as? [String: Any])
        XCTAssertEqual(secondJSON["sent_at"] as? String, "2026-04-10T13:00:00+08:00")
        XCTAssertEqual(secondUsage["generated_at"] as? String, "2026-04-10T13:00:00+08:00")

        // Cancelling an in-flight push must not increment consecutiveFailures or mark phase as failed.
        let phaseBeforeCancel = manager.phase
        manager.refreshBeforePush = { _ in
            try? await Task.sleep(for: .milliseconds(200))
        }
        let cancelledTask = Task {
            await manager.performPush(trigger: .manual, refreshLocal: true)
        }
        try? await Task.sleep(for: .milliseconds(20))
        cancelledTask.cancel()
        let cancelledResult = await cancelledTask.value
        XCTAssertFalse(cancelledResult)
        XCTAssertEqual(manager.consecutiveFailures, 0)
        XCTAssertEqual(manager.phase, phaseBeforeCancel)
    }

    // MARK: - One-Click Config Import & Export

    func testImportParserSupportsSyncURIEmbeddedTextJSONAndCLICommand() throws {
        // 1. Standard agy-sync:// URI embedded inside a chat message
        let chatText = """
        大家用这个链接导入拼车面板：
        agy-sync://v1?url=https%3A%2F%2Fpanel.example.com%2Fapi%2Fv1%2Fusage%2Fpush&token=agy_secret123&interval=15&enable=1&name=Antigravity%20%E6%8B%BC%E8%BD%A6
        """
        let fromURI = try RemoteSyncImportParser.parse(chatText)
        XCTAssertEqual(fromURI.endpointURL, "https://panel.example.com/api/v1/usage/push")
        XCTAssertEqual(fromURI.token, "agy_secret123")
        XCTAssertEqual(fromURI.intervalMinutes, 15)
        XCTAssertTrue(fromURI.enabled)
        XCTAssertEqual(fromURI.panelName, "Antigravity 拼车")
        XCTAssertEqual(fromURI.endpointHostSummary, "panel.example.com")

        // 2. JSON object (both remote-sync.json keys and short keys)
        let jsonText = """
        {"endpoint_url":"https://panel.example.com/api/v1/usage/push","token":"tok_json","interval_minutes":30,"enabled":false,"member_display_name":"小明","device_label":"家里 Mac"}
        """
        let fromJSON = try RemoteSyncImportParser.parse(jsonText)
        XCTAssertEqual(fromJSON.endpointURL, "https://panel.example.com/api/v1/usage/push")
        XCTAssertEqual(fromJSON.token, "tok_json")
        XCTAssertEqual(fromJSON.intervalMinutes, 30)
        XCTAssertFalse(fromJSON.enabled)
        XCTAssertEqual(fromJSON.memberDisplayName, "小明")
        XCTAssertEqual(fromJSON.deviceLabel, "家里 Mac")

        // 3. Linux CLI command paste
        let cliText = "agy-usage sync config --enable --url https://panel.example.com/api/v1/usage/push --token 'tok_cli' --interval 5 --device 'DevBox'"
        let fromCLI = try RemoteSyncImportParser.parse(cliText)
        XCTAssertEqual(fromCLI.endpointURL, "https://panel.example.com/api/v1/usage/push")
        XCTAssertEqual(fromCLI.token, "tok_cli")
        XCTAssertEqual(fromCLI.intervalMinutes, 5)
        XCTAssertTrue(fromCLI.enabled)
        XCTAssertEqual(fromCLI.deviceLabel, "DevBox")

        // 4. Reject invalid inputs
        XCTAssertThrowsError(try RemoteSyncImportParser.parse("   "))
        XCTAssertThrowsError(try RemoteSyncImportParser.parse("not a valid config"))
        XCTAssertThrowsError(try RemoteSyncImportParser.parse("agy-sync://v1?url=ftp://bad.example.com/push"))
    }

    func testConfigExportImportRoundTripAndManagerApplyPreservesDeviceID() throws {
        let dir = FileManager.default.temporaryDirectory.appending(path: "agy-import-test-\(UUID().uuidString)", directoryHint: .isDirectory)
        defer { try? FileManager.default.removeItem(at: dir) }
        let store = RemoteSyncConfigStore(fileURL: dir.appending(path: "remote-sync.json"))

        var initial = RemoteSyncConfig.defaultConfig(deviceID: "local-stable-device-id")
        initial.deviceLabel = "我的 MacBook"
        initial.cachedAccounts = [RemoteSyncAccount(name: "Alice", email: "alice@example.com")]
        try store.save(initial)

        var source = RemoteSyncConfig.defaultConfig(deviceID: "other-machine-id")
        source.enabled = true
        source.endpointURL = "https://panel.example.com/api/v1/usage/push"
        source.token = "agy_roundtrip_token"
        source.intervalMinutes = 15
        let exportedURI = try XCTUnwrap(source.exportImportURI(panelName: "测试面板"))
        XCTAssertFalse(exportedURI.contains("other-machine-id"))

        let manager = RemoteSyncManager(configStore: store, client: RemoteSyncClient(session: makeMockSession()))
        manager.receiveExternalImportURL(try XCTUnwrap(URL(string: exportedURI)))
        let pending = try XCTUnwrap(manager.pendingExternalImport)
        XCTAssertEqual(pending.endpointURL, "https://panel.example.com/api/v1/usage/push")
        XCTAssertEqual(pending.token, "agy_roundtrip_token")
        XCTAssertEqual(pending.intervalMinutes, 15)

        manager.applyImport(pending, triggerPush: false)
        XCTAssertNil(manager.pendingExternalImport)
        XCTAssertEqual(manager.config.deviceID, "local-stable-device-id")
        XCTAssertEqual(manager.config.deviceLabel, "我的 MacBook")
        XCTAssertEqual(manager.config.cachedAccounts.first?.email, "alice@example.com")
        XCTAssertEqual(manager.config.endpointURL, "https://panel.example.com/api/v1/usage/push")
        XCTAssertEqual(manager.config.token, "agy_roundtrip_token")
        XCTAssertEqual(manager.config.intervalMinutes, 15)
        XCTAssertTrue(manager.config.enabled)
    }

    private func makeMockSession() -> URLSession {
        let cfg = URLSessionConfiguration.ephemeral
        cfg.protocolClasses = [MockRemoteSyncURLProtocol.self]
        return URLSession(configuration: cfg)
    }
}
