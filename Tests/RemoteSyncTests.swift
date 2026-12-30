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

        // The 192h window now includes the older Claude response.
        XCTAssertEqual(usage.buckets.hourlyWindowHours, 192)
        XCTAssertEqual(usage.buckets.hourly.count, 4)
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

    // MARK: - Quota Guard Policy, Persistence & Hook Installer

    func testQuotaCheckURLDerivationAndPushPolicyParsing() async throws {
        let pushURL = try XCTUnwrap(URL(string: "https://panel.example.com/api/v1/usage/push"))
        let checkURL = try XCTUnwrap(RemoteSyncProtocol.quotaCheckURL(from: pushURL, deviceID: "dev-swift-1"))
        XCTAssertEqual(checkURL.absoluteString, "https://panel.example.com/api/v1/quota/check?device_id=dev-swift-1")

        let client = RemoteSyncClient(session: makeMockSession())
        let config = RemoteSyncConfig.defaultConfig(deviceID: "dev-swift-1")
        let device = RemoteDeviceInfo(
            hostname: "TestMac",
            platform: "macos",
            osVersion: "macOS 15.4",
            arch: "arm64",
            clientKind: "macos-app",
            clientVersion: "1.4.0"
        )
        let payload = RemoteSyncPayload.make(
            config: config,
            deviceInfo: device,
            liveAccounts: nil,
            liveObservedAt: nil,
            usage: RemoteUsageData.empty(),
            trigger: .manual
        )

        // 1. 200 OK with policy payload
        MockRemoteSyncURLProtocol.handlerLock.withLock { handler in
            handler = { request, _ in
                if request.httpMethod == "GET" {
                    XCTAssertEqual(request.url?.path, "/api/v1/quota/check")
                    let json = """
                    {"ok":true,"policy":{"policy_schema_version":1,"policy_id":"pol-get","device_id":"dev-swift-1","guard_enabled":true,"allowed":false,"decision":"block","fail_mode":"closed","highest_ratio":1.05,"suggested_sync_interval_seconds":60,"issued_at":"2026-12-06T10:00:00+08:00","expires_at":"2026-12-06T10:10:00+08:00","ttl_seconds":600,"user_message":"已达上限"}}
                    """.data(using: .utf8)!
                    let resp = HTTPURLResponse(url: request.url!, statusCode: 200, httpVersion: nil, headerFields: nil)!
                    return (resp, json)
                }
                let json = """
                {"ok":true,"stale":true,"policy":{"policy_schema_version":1,"policy_id":"pol-push","device_id":"dev-swift-1","guard_enabled":true,"allowed":true,"decision":"warn","fail_mode":"open","highest_ratio":0.88,"suggested_sync_interval_seconds":60,"issued_at":"2026-12-06T10:00:00+08:00","expires_at":"2026-12-06T10:10:00+08:00","ttl_seconds":600}}
                """.data(using: .utf8)!
                let resp = HTTPURLResponse(url: request.url!, statusCode: 200, httpVersion: nil, headerFields: nil)!
                return (resp, json)
            }
        }

        let pushRes = try await client.push(payload: payload, to: pushURL.absoluteString, token: "tok-1")
        XCTAssertTrue(pushRes.stale)
        XCTAssertEqual(pushRes.policy?.policyID, "pol-push")
        XCTAssertEqual(pushRes.policy?.decision, "warn")
        XCTAssertEqual(pushRes.policy?.suggestedSyncIntervalSeconds, 60)

        let checkedPolicy = try await client.fetchQuotaPolicy(from: pushURL.absoluteString, deviceID: "dev-swift-1", token: "tok-1")
        XCTAssertEqual(checkedPolicy.policyID, "pol-get")
        XCTAssertFalse(checkedPolicy.allowed)
        XCTAssertEqual(checkedPolicy.failMode, "closed")

        // 2. Legacy 200 OK with empty body still succeeds gracefully
        MockRemoteSyncURLProtocol.handlerLock.withLock { handler in
            handler = { request, _ in
                let resp = HTTPURLResponse(url: request.url!, statusCode: 204, httpVersion: nil, headerFields: nil)!
                return (resp, Data())
            }
        }
        let legacyRes = try await client.push(payload: payload, to: pushURL.absoluteString, token: "tok-1")
        XCTAssertFalse(legacyRes.stale)
        XCTAssertNil(legacyRes.policy)
    }

    func testQuotaPolicyStoreAndGuardInstallerPreserveThirdPartyHooks() throws {
        let dir = FileManager.default.temporaryDirectory.appending(path: "agy-guard-swift-\(UUID().uuidString)", directoryHint: .isDirectory)
        defer { try? FileManager.default.removeItem(at: dir) }

        let guardDir = dir.appending(path: "antigravity-usage", directoryHint: .isDirectory)
        let hooksURL = dir.appending(path: "config/hooks.json")
        let paths = QuotaGuardPaths(guardDir: guardDir, hooksFileURL: hooksURL)

        // Policy store atomic write & 0600 permissions
        let store = QuotaPolicyStore(paths: paths)
        let sample = RemoteQuotaPolicy(
            policySchemaVersion: 1,
            policyID: "p123",
            deviceID: "dev-1",
            guardEnabled: true,
            allowed: false,
            decision: "block",
            failMode: "open",
            scopeNote: nil,
            highestRatio: 1.0,
            suggestedSyncIntervalSeconds: 60,
            issuedAt: "2026-12-06T10:00:00+08:00",
            expiresAt: "2099-12-06T10:10:00+08:00",
            ttlSeconds: 600,
            userMessage: "Blocked",
            matchedRule: nil,
            evaluations: nil
        )
        try store.save(sample)
        var policyStat = stat()
        XCTAssertEqual(stat(paths.policyFileURL.path, &policyStat), 0)
        XCTAssertEqual(policyStat.st_mode & 0o777, 0o600)
        XCTAssertEqual(store.load()?.policyID, "p123")

        // Seed existing third-party hook
        try FileManager.default.createDirectory(at: hooksURL.deletingLastPathComponent(), withIntermediateDirectories: true)
        try Data(#"{"other-hook":{"PreInvocation":[{"type":"command","command":"echo hi"}]}}"#.utf8).write(to: hooksURL)

        let installer = QuotaGuardInstaller(paths: paths)
        let installed = try installer.install(failMode: .closed, pythonPath: "/usr/bin/python3")
        XCTAssertTrue(installed.isActive)
        XCTAssertEqual(installed.failMode, .closed)
        XCTAssertTrue(FileManager.default.isExecutableFile(atPath: paths.scriptFileURL.path))

        let hooksAfterInstall = try JSONSerialization.jsonObject(with: Data(contentsOf: hooksURL)) as? [String: Any]
        XCTAssertNotNil(hooksAfterInstall?["other-hook"])
        XCTAssertNotNil(hooksAfterInstall?[QuotaGuardInstaller.hookNamespace])

        let uninstalled = try installer.uninstall()
        XCTAssertFalse(uninstalled.hookInstalled)
        XCTAssertFalse(uninstalled.isActive)
        let hooksAfterUninstall = try JSONSerialization.jsonObject(with: Data(contentsOf: hooksURL)) as? [String: Any]
        XCTAssertNotNil(hooksAfterUninstall?["other-hook"])
        XCTAssertNil(hooksAfterUninstall?[QuotaGuardInstaller.hookNamespace])
    }

    func testQuotaCheckURLPrefixAndValidationAndInstallerSafety() async throws {
        // 1. quotaCheckURL handles trailing slash, /proxy/api/v1 prefix, and empty deviceID
        let slashURL = try XCTUnwrap(URL(string: "https://panel.example.com/api/v1/usage/push/"))
        XCTAssertEqual(
            RemoteSyncProtocol.quotaCheckURL(from: slashURL, deviceID: "dev 1")?.absoluteString,
            "https://panel.example.com/api/v1/quota/check?device_id=dev%201"
        )
        let proxyURL = try XCTUnwrap(URL(string: "https://panel.example.com/proxy/api/v1/usage/push/"))
        XCTAssertEqual(
            RemoteSyncProtocol.quotaCheckURL(from: proxyURL, deviceID: "dev-2")?.absoluteString,
            "https://panel.example.com/proxy/api/v1/quota/check?device_id=dev-2"
        )
        XCTAssertNil(RemoteSyncProtocol.quotaCheckURL(from: proxyURL, deviceID: "   "))

        // 2. resolvePython3Path prioritizes Homebrew when present
        XCTAssertEqual(
            QuotaGuardInstaller.resolvePython3Path(
                candidates: ["/opt/homebrew/bin/python3", "/usr/local/bin/python3", "/usr/bin/python3"],
                isExecutable: { $0 == "/opt/homebrew/bin/python3" || $0 == "/usr/bin/python3" }
            ),
            "/opt/homebrew/bin/python3"
        )

        // 3. Installer escapes paths containing spaces and single quotes, sets directory perms properly, caps backups at 5, refuses symlinks, and cleans state on uninstall
        let root = FileManager.default.temporaryDirectory.appending(path: "agy guard 'swift'-\(UUID().uuidString)", directoryHint: .isDirectory)
        defer { try? FileManager.default.removeItem(at: root) }
        let guardDir = root.appending(path: "guard dir", directoryHint: .isDirectory)
        let configDir = root.appending(path: "config dir", directoryHint: .isDirectory)
        try FileManager.default.createDirectory(at: configDir, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o755])
        let hooksURL = configDir.appending(path: "hooks.json")
        try Data("{}".utf8).write(to: hooksURL)
        let paths = QuotaGuardPaths(guardDir: guardDir, hooksFileURL: hooksURL)
        let installer = QuotaGuardInstaller(paths: paths)

        // Corrupt hooks.json must fail BEFORE writing script or config
        try Data("{not-json".utf8).write(to: hooksURL)
        XCTAssertThrowsError(try installer.install(failMode: .open, pythonPath: "/usr/bin/python3"))
        XCTAssertFalse(FileManager.default.fileExists(atPath: paths.scriptFileURL.path))
        XCTAssertFalse(FileManager.default.fileExists(atPath: paths.configFileURL.path))

        // Valid install with spaces + single quote in guardDir
        try Data("{}".utf8).write(to: hooksURL)
        for _ in 0..<7 {
            _ = try installer.install(failMode: .closed, pythonPath: "/usr/bin/python3")
        }
        var cfgDirStat = stat()
        XCTAssertEqual(stat(configDir.path, &cfgDirStat), 0)
        XCTAssertNotEqual(cfgDirStat.st_mode & 0o777, 0o700)
        var gDirStat = stat()
        XCTAssertEqual(stat(guardDir.path, &gDirStat), 0)
        XCTAssertEqual(gDirStat.st_mode & 0o777, 0o700)

        let backupFiles = try FileManager.default.contentsOfDirectory(at: configDir, includingPropertiesForKeys: nil)
            .filter { $0.lastPathComponent.hasPrefix("hooks.json.bak.") }
        XCTAssertLessThanOrEqual(backupFiles.count, 5)

        // Execute the exact PreInvocation hook command via /bin/sh -c without AGY_USAGE_GUARD_DIR
        let hooksObj = try XCTUnwrap(try JSONSerialization.jsonObject(with: Data(contentsOf: hooksURL)) as? [String: Any])
        let nsObj = try XCTUnwrap(hooksObj[QuotaGuardInstaller.hookNamespace] as? [String: Any])
        let preList = try XCTUnwrap(nsObj["PreInvocation"] as? [[String: Any]])
        let command = try XCTUnwrap(preList.first?["command"] as? String)
        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: "/bin/sh")
        proc.arguments = ["-c", command]
        let outPipe = Pipe()
        let inPipe = Pipe()
        proc.standardOutput = outPipe
        proc.standardInput = inPipe
        try proc.run()
        inPipe.fileHandleForWriting.write(Data("{}".utf8))
        try inPipe.fileHandleForWriting.close()
        proc.waitUntilExit()
        XCTAssertEqual(proc.terminationStatus, 0)
        let hookOut = try XCTUnwrap(try JSONSerialization.jsonObject(with: outPipe.fileHandleForReading.readDataToEndOfFile()) as? [String: Any])
        XCTAssertEqual(hookOut["terminationBehavior"] as? String, "terminate")

        // Seed state + trigger, then uninstall and verify cleanup
        try Data(#"{"last_decision":"block","loop_warning":{"count_10s":8},"stale_warning":{"reason":"stale"}}"#.utf8).write(to: paths.stateFileURL)
        try Data("trigger".utf8).write(to: paths.triggerFileURL)
        _ = try installer.uninstall()
        let stateAfter = try XCTUnwrap(try JSONSerialization.jsonObject(with: Data(contentsOf: paths.stateFileURL)) as? [String: Any])
        XCTAssertTrue(stateAfter["loop_warning"] is NSNull)
        XCTAssertTrue(stateAfter["stale_warning"] is NSNull)
        XCTAssertFalse(FileManager.default.fileExists(atPath: paths.triggerFileURL.path))

        // Symlink hooks.json must be refused
        try FileManager.default.removeItem(at: hooksURL)
        try FileManager.default.createSymbolicLink(atPath: hooksURL.path, withDestinationPath: paths.configFileURL.path)
        XCTAssertThrowsError(try installer.install(failMode: .open, pythonPath: "/usr/bin/python3"))

        // 4. Policy raw JSON extra fields preservation + malformed policy warning + reloadGuardStatus clearing
        let pushURL = try XCTUnwrap(URL(string: "https://panel.example.com/api/v1/usage/push"))
        let client = RemoteSyncClient(session: makeMockSession())
        let payload = RemoteSyncPayload.make(
            config: RemoteSyncConfig.defaultConfig(deviceID: "dev-swift-2"),
            deviceInfo: RemoteDeviceInfo(hostname: "Mac", platform: "macos", osVersion: "15", arch: "arm64", clientKind: "macos-app", clientVersion: "1.4.0"),
            liveAccounts: nil,
            liveObservedAt: nil,
            usage: RemoteUsageData.empty(),
            trigger: .manual
        )
        MockRemoteSyncURLProtocol.handlerLock.withLock { handler in
            handler = { request, _ in
                let json = #"{"ok":true,"stale":true,"policy":{"policy_schema_version":1,"policy_id":"pol-raw","device_id":"dev-swift-2","guard_enabled":true,"allowed":true,"decision":"allow","fail_mode":"open","highest_ratio":0.1,"issued_at":"2026-12-06T10:00:00+08:00","expires_at":"2099-12-06T10:10:00+08:00","ttl_seconds":600,"future_extra_flag":"keep-me"}}"#.data(using: .utf8)!
                return (HTTPURLResponse(url: request.url!, statusCode: 200, httpVersion: nil, headerFields: nil)!, json)
            }
        }
        let extraRes = try await client.push(payload: payload, to: pushURL.absoluteString, token: "tok-1")
        let savedPolicy = try XCTUnwrap(extraRes.policy)
        let store = QuotaPolicyStore(paths: paths)
        try store.save(savedPolicy)
        let rawObj = try XCTUnwrap(try JSONSerialization.jsonObject(with: Data(contentsOf: paths.policyFileURL)) as? [String: Any])
        XCTAssertEqual(rawObj["future_extra_flag"] as? String, "keep-me")

        // Verify RemoteSyncManager.reloadGuardStatus clears latestPolicy if quota-policy.json is deleted
        let cfgURL = root.appending(path: "remote-sync.json")
        let manager = await MainActor.run {
            RemoteSyncManager(
                configStore: RemoteSyncConfigStore(fileURL: cfgURL),
                client: client,
                policyStore: store,
                guardInstaller: installer
            )
        }
        await MainActor.run {
            XCTAssertEqual(manager.latestPolicy?.policyID, "pol-raw")
        }
        try FileManager.default.removeItem(at: paths.policyFileURL)
        await MainActor.run {
            manager.reloadGuardStatus()
            XCTAssertNil(manager.latestPolicy)
        }

        // Malformed policy inside 200 OK sets policyDecodeWarning while keeping stale flag
        MockRemoteSyncURLProtocol.handlerLock.withLock { handler in
            handler = { request, _ in
                let json = #"{"ok":true,"stale":true,"policy":{"broken":true}}"#.data(using: .utf8)!
                return (HTTPURLResponse(url: request.url!, statusCode: 200, httpVersion: nil, headerFields: nil)!, json)
            }
        }
        let warnRes = try await client.push(payload: payload, to: pushURL.absoluteString, token: "tok-1")
        XCTAssertTrue(warnRes.stale)
        XCTAssertNil(warnRes.policy)
        XCTAssertNotNil(warnRes.policyDecodeWarning)
    }

    // MARK: - Network Awareness, Sleep/Wake & Transient Backoff

    func testBackoffTransientVsPermanentAndFailureKindAndLoopback() {
        XCTAssertEqual(RemoteSyncBackoff.delaySeconds(intervalMinutes: 5, consecutiveFailures: 1, failureKind: .transient), 15)
        XCTAssertEqual(RemoteSyncBackoff.delaySeconds(intervalMinutes: 5, consecutiveFailures: 2, failureKind: .transient), 30)
        XCTAssertEqual(RemoteSyncBackoff.delaySeconds(intervalMinutes: 5, consecutiveFailures: 3, failureKind: .transient), 60)
        XCTAssertEqual(RemoteSyncBackoff.delaySeconds(intervalMinutes: 5, consecutiveFailures: 4, failureKind: .transient), 120)
        XCTAssertEqual(RemoteSyncBackoff.delaySeconds(intervalMinutes: 5, consecutiveFailures: 5, failureKind: .transient), 300)
        XCTAssertEqual(RemoteSyncBackoff.delaySeconds(intervalMinutes: 5, consecutiveFailures: 6, failureKind: .transient), 600)
        XCTAssertEqual(RemoteSyncBackoff.delaySeconds(intervalMinutes: 5, consecutiveFailures: 7, failureKind: .transient), 900)
        XCTAssertEqual(RemoteSyncBackoff.delaySeconds(intervalMinutes: 5, consecutiveFailures: 20, failureKind: .transient), 900)

        XCTAssertEqual(RemoteSyncBackoff.delaySeconds(intervalMinutes: 5, consecutiveFailures: 1, failureKind: .permanent), 10 * 60)
        XCTAssertEqual(RemoteSyncBackoff.delaySeconds(intervalMinutes: 5, consecutiveFailures: 4, failureKind: .permanent), 60 * 60)

        XCTAssertEqual(RemoteSyncError.network("timeout").failureKind, .transient)
        XCTAssertEqual(RemoteSyncError.httpError(statusCode: 502, detail: nil).failureKind, .transient)
        XCTAssertEqual(RemoteSyncError.httpError(statusCode: 408, detail: nil).failureKind, .transient)
        XCTAssertEqual(RemoteSyncError.httpError(statusCode: 429, detail: nil).failureKind, .transient)
        XCTAssertEqual(RemoteSyncError.httpError(statusCode: 400, detail: nil).failureKind, .permanent)
        XCTAssertEqual(RemoteSyncError.unauthorized(statusCode: 401, detail: nil).failureKind, .permanent)
        XCTAssertEqual(RemoteSyncError.redirectBlocked(statusCode: 302).failureKind, .permanent)
        XCTAssertEqual(RemoteSyncError.invalidEndpoint("bad").failureKind, .permanent)
        XCTAssertEqual(RemoteSyncError.invalidToken("bad").failureKind, .permanent)
        XCTAssertEqual(RemoteSyncError.encoding("bad").failureKind, .permanent)

        XCTAssertTrue(RemoteSyncURLValidator.isLoopbackEndpoint("http://localhost:8080/push"))
        XCTAssertTrue(RemoteSyncURLValidator.isLoopbackEndpoint("http://127.0.0.1:8080/push"))
        XCTAssertTrue(RemoteSyncURLValidator.isLoopbackEndpoint("http://127.1.2.3/push"))
        XCTAssertTrue(RemoteSyncURLValidator.isLoopbackEndpoint("http://[::1]:8080/push"))
        XCTAssertTrue(RemoteSyncURLValidator.isLoopbackEndpoint("http://panel.localhost/push"))
        XCTAssertFalse(RemoteSyncURLValidator.isLoopbackEndpoint("https://panel.example.com/push"))
        XCTAssertFalse(RemoteSyncURLValidator.isLoopbackEndpoint("not a url"))
    }

    func testManagerNetworkOfflineRecoverySwitchAndWake() async throws {
        let dir = FileManager.default.temporaryDirectory.appending(path: "agy-net-test-\(UUID().uuidString)", directoryHint: .isDirectory)
        defer { try? FileManager.default.removeItem(at: dir) }
        let store = RemoteSyncConfigStore(fileURL: dir.appending(path: "remote-sync.json"))

        let statusLock = OSAllocatedUnfairLock<Int>(initialState: 200)
        let requestCountLock = OSAllocatedUnfairLock<Int>(initialState: 0)
        MockRemoteSyncURLProtocol.handlerLock.withLock {
            $0 = { request, _ in
                requestCountLock.withLock { $0 += 1 }
                let code = statusLock.withLock { $0 }
                let body = code == 200 ? Data(#"{"ok":true}"#.utf8) : Data(#"{"message":"upstream down"}"#.utf8)
                return (HTTPURLResponse(url: request.url!, statusCode: code, httpVersion: "HTTP/1.1", headerFields: nil)!, body)
            }
        }

        let monitor = await MainActor.run { MockConnectivityMonitor() }
        let clockLock = OSAllocatedUnfairLock<Date>(initialState: Date(timeIntervalSince1970: 1_767_312_000))
        let manager = await MainActor.run {
            RemoteSyncManager(
                configStore: store,
                client: RemoteSyncClient(session: makeMockSession()),
                deviceInfo: RemoteDeviceInfo(
                    hostname: "MacBook", platform: "macos", osVersion: "15.4",
                    arch: "arm64", clientKind: "macos-app", clientVersion: "1.4.1"
                ),
                connectivityMonitor: monitor,
                networkRecoveryDebounce: .milliseconds(20),
                wakeRecoveryDelay: .milliseconds(20),
                nowProvider: { clockLock.withLock { $0 } }
            )
        }

        await MainActor.run {
            manager.updateConfig {
                $0.enabled = true
                $0.endpointURL = "https://panel.example.com/api/v1/usage/push"
                $0.intervalMinutes = 5
            }
            manager.start()
        }

        // 1. Offline: pauses scheduling, enters .waitingForNetwork, clears nextRetryAt, keeps consecutiveFailures == 0
        await MainActor.run {
            monitor.emitNetwork(RemoteSyncNetworkSnapshot(isReachable: false, isConstrained: false, isExpensive: false, fingerprint: "offline"))
        }
        try await Task.sleep(for: .milliseconds(40))
        await MainActor.run {
            if case .waitingForNetwork = manager.phase {
                // expected
            } else {
                XCTFail("Expected .waitingForNetwork, got \(manager.phase)")
            }
            XCTAssertNil(manager.nextRetryAt)
            XCTAssertEqual(manager.consecutiveFailures, 0)
            XCTAssertEqual(requestCountLock.withLock { $0 }, 0)
        }

        // 2. Come online: triggers debounced recovery push -> .succeeded
        await MainActor.run {
            monitor.emitNetwork(RemoteSyncNetworkSnapshot(isReachable: true, isConstrained: false, isExpensive: false, fingerprint: "wifi-home"))
        }
        try await waitUntil(timeout: .seconds(2)) {
            await MainActor.run {
                if case .succeeded = manager.phase { return true }
                return false
            }
        }
        XCTAssertEqual(requestCountLock.withLock { $0 }, 1)

        // 3. Startup/manual failure schedules short transient retry (15s) and populates nextRetryAt
        statusLock.withLock { $0 = 502 }
        let failedManual = await manager.performPush(trigger: .manual, refreshLocal: false)
        XCTAssertFalse(failedManual)
        await MainActor.run {
            XCTAssertEqual(manager.consecutiveFailures, 1)
            XCTAssertEqual(manager.lastFailureKind, .transient)
            let retryAt = try? XCTUnwrap(manager.nextRetryAt)
            let now = clockLock.withLock { $0 }
            XCTAssertEqual(retryAt?.timeIntervalSince(now) ?? -1, 15, accuracy: 0.5)
        }

        // 4. Switch network (Wi-Fi -> Hotspot/VPN) while failed cancels backoff and immediately recovers
        statusLock.withLock { $0 = 200 }
        await MainActor.run {
            monitor.emitNetwork(RemoteSyncNetworkSnapshot(isReachable: true, isConstrained: false, isExpensive: true, fingerprint: "hotspot-vpn"))
        }
        try await waitUntil(timeout: .seconds(2)) {
            await MainActor.run {
                if case .succeeded = manager.phase, manager.consecutiveFailures == 0 { return true }
                return false
            }
        }
        XCTAssertEqual(requestCountLock.withLock { $0 }, 3)

        // 5. System wake while overdue triggers automatic recovery push
        clockLock.withLock { $0 = $0.addingTimeInterval(600) }
        await MainActor.run {
            monitor.emitWake()
        }
        try await waitUntil(timeout: .seconds(2)) {
            requestCountLock.withLock { $0 } >= 4
        }

        // 6. Loopback endpoint stays reachable even when monitor reports offline
        await MainActor.run {
            manager.updateConfig {
                $0.endpointURL = "http://127.0.0.1:8080/api/v1/usage/push"
            }
            monitor.emitNetwork(RemoteSyncNetworkSnapshot(isReachable: false, isConstrained: false, isExpensive: false, fingerprint: "offline-again"))
            XCTAssertTrue(manager.isEffectiveNetworkReachable)
            manager.stop()
        }
    }

    func testManagerCancelsHungInFlightPushOnNetworkSwitch() async throws {
        let dir = FileManager.default.temporaryDirectory.appending(path: "agy-hung-push-\(UUID().uuidString)", directoryHint: .isDirectory)
        defer { try? FileManager.default.removeItem(at: dir) }
        let store = RemoteSyncConfigStore(fileURL: dir.appending(path: "remote-sync.json"))

        let attemptLock = OSAllocatedUnfairLock<Int>(initialState: 0)
        MockRemoteSyncURLProtocol.handlerLock.withLock {
            $0 = { request, _ in
                let count = attemptLock.withLock { n -> Int in
                    n += 1
                    return n
                }
                if count == 1 {
                    // Simulate a slow/hung first push via refreshBeforePush cancellation or slow response.
                    let resp = HTTPURLResponse(url: request.url!, statusCode: 200, httpVersion: "HTTP/1.1", headerFields: nil)!
                    return (resp, Data(#"{"ok":true}"#.utf8))
                }
                let resp = HTTPURLResponse(url: request.url!, statusCode: 200, httpVersion: "HTTP/1.1", headerFields: nil)!
                return (resp, Data(#"{"ok":true}"#.utf8))
            }
        }

        let monitor = await MainActor.run { MockConnectivityMonitor() }
        let manager = await MainActor.run {
            RemoteSyncManager(
                configStore: store,
                client: RemoteSyncClient(session: makeMockSession()),
                connectivityMonitor: monitor,
                networkRecoveryDebounce: .milliseconds(20),
                wakeRecoveryDelay: .milliseconds(20)
            )
        }

        let firstStarted = OSAllocatedUnfairLock<Bool>(initialState: false)
        let firstCancelled = OSAllocatedUnfairLock<Bool>(initialState: false)
        let refreshCallCount = OSAllocatedUnfairLock<Int>(initialState: 0)

        await MainActor.run {
            manager.refreshBeforePush = { _ in
                let call = refreshCallCount.withLock { n -> Int in
                    n += 1
                    return n
                }
                if call == 1 {
                    firstStarted.withLock { $0 = true }
                    do {
                        try await Task.sleep(for: .seconds(10))
                    } catch {
                        firstCancelled.withLock { $0 = true }
                    }
                }
            }
            manager.updateConfig {
                $0.enabled = true
                $0.endpointURL = "https://panel.example.com/api/v1/usage/push"
                $0.intervalMinutes = 5
            }
            manager.start()
            monitor.emitNetwork(RemoteSyncNetworkSnapshot(isReachable: true, isConstrained: false, isExpensive: false, fingerprint: "wifi-1"))
        }

        let hungTask = Task { @MainActor in
            await manager.performPush(trigger: .manual, refreshLocal: true)
        }
        try await waitUntil(timeout: .seconds(1)) {
            firstStarted.withLock { $0 }
        }

        // Switching networks while the push is hung must cancel the hung push and recover on the new network.
        await MainActor.run {
            monitor.emitNetwork(RemoteSyncNetworkSnapshot(isReachable: true, isConstrained: false, isExpensive: true, fingerprint: "hotspot-2"))
        }

        let firstResult = await hungTask.value
        XCTAssertFalse(firstResult)
        XCTAssertTrue(firstCancelled.withLock { $0 })

        try await waitUntil(timeout: .seconds(2)) {
            await MainActor.run {
                if case .succeeded = manager.phase { return true }
                return false
            }
        }
        XCTAssertEqual(attemptLock.withLock { $0 }, 1)
        await MainActor.run { manager.stop() }
    }

    func testPermanentAuthFailureDoesNotBypassBackoffOnNetworkSwitch() async throws {
        let dir = FileManager.default.temporaryDirectory.appending(path: "agy-401-backoff-\(UUID().uuidString)", directoryHint: .isDirectory)
        defer { try? FileManager.default.removeItem(at: dir) }
        let store = RemoteSyncConfigStore(fileURL: dir.appending(path: "remote-sync.json"))

        let requestCountLock = OSAllocatedUnfairLock<Int>(initialState: 0)
        MockRemoteSyncURLProtocol.handlerLock.withLock {
            $0 = { request, _ in
                requestCountLock.withLock { $0 += 1 }
                let resp = HTTPURLResponse(url: request.url!, statusCode: 401, httpVersion: "HTTP/1.1", headerFields: nil)!
                return (resp, Data(#"{"error":"invalid token"}"#.utf8))
            }
        }

        let monitor = await MainActor.run { MockConnectivityMonitor() }
        let manager = await MainActor.run {
            RemoteSyncManager(
                configStore: store,
                client: RemoteSyncClient(session: makeMockSession()),
                connectivityMonitor: monitor,
                networkRecoveryDebounce: .milliseconds(20),
                wakeRecoveryDelay: .milliseconds(20)
            )
        }

        await MainActor.run {
            manager.updateConfig {
                $0.enabled = true
                $0.endpointURL = "https://panel.example.com/api/v1/usage/push"
                $0.token = "bad-token"
                $0.intervalMinutes = 5
            }
            manager.start()
            monitor.emitNetwork(RemoteSyncNetworkSnapshot(isReachable: true, isConstrained: false, isExpensive: false, fingerprint: "wifi-1"))
        }

        let ok = await manager.performPush(trigger: .manual, refreshLocal: false)
        XCTAssertFalse(ok)
        await MainActor.run {
            XCTAssertEqual(manager.lastFailureKind, .permanent)
            XCTAssertEqual(manager.consecutiveFailures, 1)
        }
        XCTAssertEqual(requestCountLock.withLock { $0 }, 1)

        // Wi-Fi flap / wake while online must NOT trigger an immediate retry for 401 permanent failure.
        await MainActor.run {
            monitor.emitNetwork(RemoteSyncNetworkSnapshot(isReachable: true, isConstrained: false, isExpensive: true, fingerprint: "hotspot-2"))
            monitor.emitWake()
        }
        try await Task.sleep(for: .milliseconds(100))
        XCTAssertEqual(requestCountLock.withLock { $0 }, 1)
        await MainActor.run {
            XCTAssertEqual(manager.consecutiveFailures, 1)
            manager.stop()
        }
    }

    func testColdStartDefersStartupPushUntilInitialNetworkSnapshot() async throws {
        let dir = FileManager.default.temporaryDirectory.appending(path: "agy-cold-start-\(UUID().uuidString)", directoryHint: .isDirectory)
        defer { try? FileManager.default.removeItem(at: dir) }
        let store = RemoteSyncConfigStore(fileURL: dir.appending(path: "remote-sync.json"))

        let requestCountLock = OSAllocatedUnfairLock<Int>(initialState: 0)
        MockRemoteSyncURLProtocol.handlerLock.withLock {
            $0 = { request, _ in
                requestCountLock.withLock { $0 += 1 }
                let resp = HTTPURLResponse(url: request.url!, statusCode: 200, httpVersion: "HTTP/1.1", headerFields: nil)!
                return (resp, Data(#"{"ok":true}"#.utf8))
            }
        }

        let monitor = await MainActor.run { MockConnectivityMonitor() }
        let manager = await MainActor.run {
            RemoteSyncManager(
                configStore: store,
                client: RemoteSyncClient(session: makeMockSession()),
                connectivityMonitor: monitor,
                networkRecoveryDebounce: .milliseconds(20),
                wakeRecoveryDelay: .milliseconds(20)
            )
        }

        let dummySnapshot = UsageSnapshot(reports: [:], fileCount: 0, readFailures: 0)
        await MainActor.run {
            manager.updateConfig {
                $0.enabled = true
                $0.endpointURL = "https://panel.example.com/api/v1/usage/push"
            }
            manager.start()
            manager.updateObservedData(snapshot: dummySnapshot, accounts: nil)
            // Must defer startup push until initial network snapshot arrives.
            XCTAssertFalse(manager.isPushing)
        }
        XCTAssertEqual(requestCountLock.withLock { $0 }, 0)

        // First network snapshot arrives reachable -> triggers deferred startup push.
        await MainActor.run {
            monitor.emitNetwork(RemoteSyncNetworkSnapshot(isReachable: true, isConstrained: false, isExpensive: false, fingerprint: "wifi-1"))
        }
        try await waitUntil(timeout: .seconds(2)) {
            await MainActor.run {
                if case .succeeded = manager.phase { return true }
                return false
            }
        }
        XCTAssertEqual(requestCountLock.withLock { $0 }, 1)
        await MainActor.run { manager.stop() }
    }

    func testStageExternalImportStagesConfigWithoutImmediateApply() throws {
        let dir = FileManager.default.temporaryDirectory.appending(path: "agy-stage-import-\(UUID().uuidString)", directoryHint: .isDirectory)
        defer { try? FileManager.default.removeItem(at: dir) }
        let store = RemoteSyncConfigStore(fileURL: dir.appending(path: "remote-sync.json"))
        let manager = RemoteSyncManager(configStore: store, client: RemoteSyncClient(session: makeMockSession()))

        let parsed = try RemoteSyncImportParser.parse(
            "agy-sync://v1?url=https%3A%2F%2Fpanel.example.com%2Fapi%2Fv1%2Fusage%2Fpush&token=tok_clipboard&interval=10&enable=1"
        )
        manager.stageExternalImport(parsed)

        XCTAssertEqual(manager.pendingExternalImport, parsed)
        XCTAssertNil(manager.pendingExternalImportError)
        XCTAssertEqual(manager.config.endpointURL, "")
        XCTAssertFalse(manager.config.enabled)

        manager.applyImport(parsed, triggerPush: false)
        XCTAssertNil(manager.pendingExternalImport)
        XCTAssertEqual(manager.config.endpointURL, "https://panel.example.com/api/v1/usage/push")
        XCTAssertTrue(manager.config.enabled)
    }

    func testQuotaGuardInstallerRejectsDirectoryAsScript() throws {
        let dir = FileManager.default.temporaryDirectory.appending(path: "agy-guard-dirscript-\(UUID().uuidString)", directoryHint: .isDirectory)
        defer { try? FileManager.default.removeItem(at: dir) }

        let guardDir = dir.appending(path: "antigravity-usage", directoryHint: .isDirectory)
        let hooksURL = dir.appending(path: "config/hooks.json")
        let paths = QuotaGuardPaths(guardDir: guardDir, hooksFileURL: hooksURL)
        try FileManager.default.createDirectory(at: paths.scriptFileURL, withIntermediateDirectories: true)

        let installer = QuotaGuardInstaller(paths: paths)
        let status = installer.loadStatus()
        XCTAssertFalse(status.scriptInstalled)
    }

    func testHourlyWindowIncludesExactly192HoursForResponsesAndPrompts() throws {
        XCTAssertEqual(RemoteSyncProtocol.hourlyWindowHours, 192)
        let now = try XCTUnwrap(RemoteSyncDateFormatting.parseISO8601("2026-04-10T15:30:00+08:00"))
        let start = try XCTUnwrap(RemoteSyncDateFormatting.parseISO8601("2026-04-02T16:00:00+08:00"))
        let times = [start.addingTimeInterval(-1), start, now]
        let responses = times.map { UsageResponse(time: $0, model: "gemini", source: .app, tokens: TokenCounts()) }
        let prompts = times.map { UsageUserInput(time: $0, source: .app, sessionID: "s") }
        let usage = RemoteUsageBuilder.build(responses: responses, userInputs: prompts, fileCount: 1, readFailures: 0, now: now)
        XCTAssertEqual(usage.buckets.hourly.count, 2)
        XCTAssertEqual(usage.buckets.hourlyPrompts.count, 2)
        XCTAssertEqual(usage.buckets.hourly.first?.bucketStart, RemoteSyncDateFormatting.iso8601Shanghai(start))
        XCTAssertEqual(usage.buckets.hourlyPrompts.first?.bucketStart, usage.buckets.hourly.first?.bucketStart)
    }

    private func multiFamilySummary() throws -> RemoteCycleSummary {
        let json = #"""
        {
          "ok":true, "schema_version":1, "generated_at":"2026-01-02T00:00:00Z", "timezone":"Asia/Shanghai",
          "group_name":"Test", "device_id":"dev-1", "default_pool_id":1, "can_switch_pools":true,
          "pools":[{
            "pool_id":1, "pool_name":"Ultra", "is_current_device_pool":true, "has_weekly_quota":true,
            "cycle_total_tokens":105000, "cycle_api_cost_usd":5.25, "participant_count":1,
            "overall_used_fraction":null, "overall_remaining_fraction":null,
            "estimated_full_week_tokens":2000000,"estimated_full_week_api_cost_usd":100,
            "is_partial_estimate":true,"low_confidence":false,
            "buckets":[{
              "bucket_id":"g","family":"gemini","label":"Gemini","cycle_state":"active",
              "cycle_start":"2025-12-26T00:00:01Z","reset_time":"2026-01-02T00:00:01Z",
              "remaining_fraction":0.9475,"used_fraction":0.0525,"cycle_tokens":105000,
              "cycle_api_cost_usd":5.25,"estimated_full_week_tokens":2000000,
              "estimated_full_week_api_cost_usd":100,"low_confidence":false
            },{
              "bucket_id":"c","family":"claude_gpt","label":"Claude","cycle_state":"reset_idle",
              "cycle_start":"2026-01-01T11:00:00Z","cycle_tokens":0,"remaining_fraction":1,
              "previous_cycle":{"cycle_start":"2025-12-25T11:00:00Z","cycle_end":"2026-01-01T11:00:00Z",
                "cycle_tokens":200,"cycle_api_cost_usd":1.11,"used_fraction":1,"exhausted_at":"2026-01-01T10:00:00Z"}
            }],
            "participants":[{"user_id":1,"user_name":"A","is_self":true,"cycle_tokens":105000,
              "cycle_api_cost_usd":5.25,"share_of_used":1,"share_of_weekly_quota":null,
              "by_family":{"gemini":{"tokens":105000,"api_cost_usd":5.25,"share_of_used":1,"share_of_quota":0.0525},
                "claude_gpt":{"tokens":0,"api_cost_usd":0,"share_of_used":0,"share_of_quota":null}}}]
          },{
            "pool_id":2,"pool_name":"Pro","cycle_total_tokens":12,"participant_count":0,
            "buckets":[{"bucket_id":"all","family":"other","label":"All Models","cycle_state":"exhausted",
              "cycle_start":"2025-12-31T23:59:59Z","is_exhausted":true,"exhausted_at":"2026-01-01T22:00:00Z",
              "cycle_tokens":12,"cycle_api_cost_usd":0.21}]
          }]
        }
        """#
        return try JSONDecoder().decode(RemoteCycleSummary.self, from: Data(json.utf8))
    }

    func testMultiFamilySummaryKeepsTrueSharesAndProjectsAtReset() throws {
        let summary = try multiFamilySummary()
        let now = try XCTUnwrap(RemoteSyncDateFormatting.parseISO8601(summary.generatedAt))
        let pool = try XCTUnwrap(summary.selectedPool)
        XCTAssertNil(pool.overallUsedFraction)
        XCTAssertNil(pool.overallRemainingFraction)
        XCTAssertEqual(pool.cycleAPICostUSD, 5.25)
        XCTAssertEqual(pool.estimatedFullWeekTokens, 2_000_000)
        XCTAssertEqual(pool.estimatedFullWeekAPICostUSD, 100)
        XCTAssertTrue(pool.isPartialEstimate)
        let member = try XCTUnwrap(pool.participants.first)
        XCTAssertNil(member.shareOfWeeklyQuota)
        XCTAssertEqual(member.cycleAPICostUSD, 5.25)
        XCTAssertEqual(member.byFamily["gemini"]?.shareOfQuota, 0.0525)
        XCTAssertNil(member.byFamily["claude_gpt"]?.shareOfQuota)
        let bucket = pool.buckets[0]
        XCTAssertEqual(bucket.estimatedFullWeekAPICostUSD, 100)
        XCTAssertEqual(bucket.state(at: now), .active)
        XCTAssertEqual(pool.buckets[1].previousCycle?.cycleAPICostUSD, 1.11)
        let windows = LocalCycleWindows(pool: pool, now: now)
        XCTAssertEqual(windows[.claudeGPT].state, .resetIdle)
        XCTAssertEqual(windows[.gemini].start, now.addingTimeInterval(-604799))
        XCTAssertFalse(windows[.claudeGPT].contains(now.addingTimeInterval(-60), now: now))
        XCTAssertEqual(pool.currentUsage(at: now).total, 105000)
        let reset = now.addingTimeInterval(1)
        XCTAssertEqual(bucket.state(at: reset), .resetIdle)
        XCTAssertEqual(bucket.previous(at: reset)?.cycleTokens, 105000)
        XCTAssertEqual(LocalCycleWindows(pool: pool, now: reset)[.gemini].state, .resetIdle)
        let projected = pool.currentUsage(at: reset)
        XCTAssertEqual(projected.total, 0)
        XCTAssertEqual(projected.members.first?.cycleTokens, 0)
        XCTAssertNil(projected.members.first?.byFamily["gemini"])
    }

    func testPartialExpiryPreservesOtherFamilyAndRecomputesParticipantShares() throws {
        let json = #"""
        {
          "pool_id":3, "pool_name":"Multi", "cycle_total_tokens":100, "participant_count":2,
          "buckets":[
            {"bucket_id":"g","family":"gemini","label":"Gemini","cycle_state":"active",
             "cycle_tokens":75,"reset_time":"2026-01-02T00:00:01Z"},
            {"bucket_id":"c","family":"claude_gpt","label":"Claude","cycle_state":"active",
             "cycle_tokens":25,"reset_time":"2026-01-02T00:00:00Z"}
          ],
          "participants":[
            {"user_id":1,"user_name":"A","cycle_tokens":75,"share_of_used":0.75,
             "by_family":{"gemini":{"tokens":75,"api_cost_usd":1.22,"share_of_used":1,"share_of_quota":0.0525}}},
            {"user_id":2,"user_name":"B","cycle_tokens":25,"share_of_used":0.25,
             "by_family":{"claude_gpt":{"tokens":25,"api_cost_usd":2.31,"share_of_used":1,"share_of_quota":0.11}}}
          ]
        }
        """#
        let pool = try JSONDecoder().decode(RemoteCyclePool.self, from: Data(json.utf8))
        let now = try XCTUnwrap(RemoteSyncDateFormatting.parseISO8601("2026-01-02T00:00:00Z"))
        let usage = pool.currentUsage(at: now)
        XCTAssertEqual(usage.total, 75)
        XCTAssertEqual(usage.members.map(\.cycleTokens), [75, 0])
        XCTAssertEqual(usage.members.map(\.shareOfUsed), [1, 0])
        XCTAssertEqual(usage.members[0].byFamily["gemini"]?.shareOfQuota, 0.0525)
        XCTAssertTrue(usage.members[1].byFamily.isEmpty)
        XCTAssertEqual(pool.currentUsage(at: now.addingTimeInterval(-1)).total, 100)
    }

    func testManagerSwitchesPoolAndFreezesAllModelsUntilDisabled() throws {
        let dir = FileManager.default.temporaryDirectory.appending(path: "cycle-\(UUID().uuidString)", directoryHint: .isDirectory)
        defer { try? FileManager.default.removeItem(at: dir) }
        let store = RemoteSyncConfigStore(fileURL: dir.appending(path: "config.json"))
        var config = RemoteSyncConfig.defaultConfig(deviceID: "dev-1")
        config.enabled = true
        config.token = "test-only"
        config.endpointURL = "https://panel.example.org/push"
        try store.save(config)
        let cache = CycleSummaryStore(fileURL: dir.appending(path: "summary.json"))
        let summary = try multiFamilySummary()
        try cache.save(summary)
        XCTAssertEqual(cache.load(), summary)
        let paths = QuotaGuardPaths(guardDir: dir, hooksFileURL: dir.appending(path: "hooks.json"))
        let manager = RemoteSyncManager(configStore: store, policyStore: QuotaPolicyStore(paths: paths),
                                        guardInstaller: QuotaGuardInstaller(paths: paths), cycleSummaryStore: cache)
        let now = try XCTUnwrap(RemoteSyncDateFormatting.parseISO8601(summary.generatedAt))
        XCTAssertEqual(manager.cycleWindows(at: now)?[.gemini].state, .active)
        manager.selectCyclePool(2)
        let windows = try XCTUnwrap(manager.cycleWindows(at: now))
        XCTAssertEqual(manager.selectedCyclePool?.buckets.first?.isExhausted, true)
        XCTAssertEqual(windows[.gemini].state, .exhausted)
        XCTAssertEqual(windows[.claudeGPT].exhaustedAt, now.addingTimeInterval(-7200))
        XCTAssertFalse(windows[.gemini].contains(now, now: now))
        manager.updateConfig { $0.enabled = false }
        XCTAssertNil(manager.cycleWindows(at: now))
    }

    func testLegacyCycleStateFallbacksAndCalendarPriority() throws {
        let now = try XCTUnwrap(RemoteSyncDateFormatting.parseISO8601("2026-01-02T00:00:00Z"))
        func state(_ fields: String) throws -> CycleState {
            let json = #"{"bucket_id":"c","family":"claude_gpt","label":"Claude",\#(fields)}"#
            return try JSONDecoder().decode(RemoteCycleBucket.self, from: Data(json.utf8)).state(at: now)
        }
        XCTAssertEqual(try state(#""cycle_source":"calendar_week","is_expired":true"#), .calendarWeek)
        XCTAssertEqual(try state(#""is_expired":true"#), .resetIdle)
        XCTAssertEqual(try state(#""remaining_fraction":0.9999"#), .resetIdle)
        XCTAssertEqual(try state(#""remaining_fraction":0"#), .exhausted)
        XCTAssertEqual(try state(#""remaining_fraction":0.2"#), .active)
        XCTAssertEqual(try state(#""remaining_fraction":1,"cycle_state":"active""#), .active)
        XCTAssertEqual(try state(#""remaining_fraction":0,"cycle_reset_at":"2026-01-02T00:00:00Z""#), .resetIdle)
    }

    func testCycleSummaryURLAndAtomicStorePermissions() throws {
        let push = try XCTUnwrap(URL(string: "https://panel.example.com/api/v1/usage/push?keep=1"))
        let summaryURL = try XCTUnwrap(RemoteSyncProtocol.cycleSummaryURL(from: push, deviceID: "dev-1"))
        XCTAssertEqual(summaryURL.path, "/api/v1/cycle/summary")
        XCTAssertEqual(URLComponents(url: summaryURL, resolvingAgainstBaseURL: false)?.queryItems?.first(where: { $0.name == "device_id" })?.value, "dev-1")

        let dir = FileManager.default.temporaryDirectory.appending(path: "agy-cycle-store-\(UUID().uuidString)", directoryHint: .isDirectory)
        defer { try? FileManager.default.removeItem(at: dir) }
        let store = CycleSummaryStore(fileURL: dir.appending(path: "cycle-summary.json"))
        let summary = try XCTUnwrap(try JSONDecoder().decode(RemoteCycleSummary.self, from: Data(#"{"ok":true,"schema_version":1,"generated_at":"2026-01-01T00:00:00+08:00","timezone":"Asia/Shanghai","group_name":"Test","device_id":"dev-1","current_user_id":null,"current_user_name":null,"default_pool_id":null,"can_switch_pools":false,"pools":[],"fallback_group":null}"#.utf8)))
        try store.save(summary)
        XCTAssertEqual(store.load(), summary)
        var info = stat()
        XCTAssertEqual(stat(store.fileURL.path, &info), 0)
        XCTAssertEqual(info.st_mode & 0o777, 0o600)
    }

    func testCycleSummaryDecodesBucketSegmentsAndUnassignedParticipant() throws {
        let json = #"""
        {
          "ok": true,
          "schema_version": 1,
          "generated_at": "2026-01-01T00:00:00+08:00",
          "timezone": "Asia/Shanghai",
          "group_name": "Test",
          "device_id": "dev-1",
          "current_user_id": null,
          "current_user_name": null,
          "default_pool_id": 1,
          "can_switch_pools": false,
          "pools": [{
            "pool_id": 1, "pool_name": "Pro", "pool_color": "indigo", "plan_type": "pro",
            "is_current_device_pool": true, "has_weekly_quota": true, "cycle_source": "live_quota",
            "cycle_start": "2025-12-29T00:00:00+08:00", "cycle_end": null, "cycle_reset_at": "2026-01-05T00:00:00+08:00",
            "reset_in_seconds": 3600, "cycle_total_tokens": 10, "overall_used_fraction": 0.1,
            "overall_remaining_fraction": 0.9, "observed_at": "2026-01-01T00:00:00+08:00", "participant_count": 1,
            "buckets": [{
              "bucket_id": "gemini", "label": "Gemini", "family": "gemini", "remaining_fraction": 0.9,
              "used_fraction": 0.1, "reset_time": null, "is_expired": false, "reset_in_seconds": 3600,
              "cycle_start": "2025-12-29T00:00:00+08:00", "cycle_reset_at": "2026-01-05T00:00:00+08:00",
              "cycle_source": "live_quota", "cycle_tokens": 10, "estimated_full_week_tokens": 100,
              "segments": [{"user_id": null, "user_name": "待分配设备", "user_color": "slate", "is_self": false,
                "tokens": 10, "api_cost_usd": 0.01, "share_of_used": 1.0, "share_of_quota": 0.1}]
            }],
            "participants": [{"user_id": null, "user_name": "待分配设备", "user_color": "slate", "is_self": false,
              "cycle_tokens": 10, "share_of_used": 1.0, "share_of_weekly_quota": null}]
          }],
          "fallback_group": null
        }
        """#
        let summary = try JSONDecoder().decode(RemoteCycleSummary.self, from: Data(json.utf8))
        let participant = try XCTUnwrap(summary.pools.first?.participants.first)
        XCTAssertTrue(participant.byFamily.isEmpty)
        XCTAssertFalse(summary.pools[0].lowConfidence)
        let usage = summary.pools[0].currentUsage(at: try XCTUnwrap(RemoteSyncDateFormatting.parseISO8601(summary.generatedAt)))
        XCTAssertEqual(usage.members.first?.byFamily["gemini"]?.shareOfQuota, 0.1)
        XCTAssertNil(participant.userID)
        XCTAssertEqual(participant.userName, "待分配设备")
        let segment = try XCTUnwrap(summary.pools.first?.buckets.first?.segments.first)
        XCTAssertEqual(segment.userColor, "slate")
        XCTAssertEqual(segment.tokens, 10)
    }

    func testFetchCycleSummaryTreats404AsUnsupportedAndRejectsRedirect() async throws {
        let responses = [404, 302]
        for status in responses {
            MockRemoteSyncURLProtocol.handlerLock.withLock {
                $0 = { request, _ in
                let headers = status == 302 ? ["Location": "https://other.example.com"] : nil
                let body = status == 404 ? Data(#"{"detail":"old route"}"#.utf8) : Data()
                return (HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: "HTTP/1.1", headerFields: headers)!, body)
                }
            }
            let client = RemoteSyncClient(session: makeMockSession())
            if status == 404 {
                let result = try await client.fetchCycleSummary(
                    from: "https://panel.example.com/api/v1/usage/push",
                    deviceID: "dev-1",
                    token: "secret"
                )
                XCTAssertNil(result)
            } else {
                do {
                    _ = try await client.fetchCycleSummary(
                        from: "https://panel.example.com/api/v1/usage/push",
                        deviceID: "dev-1",
                        token: "secret"
                    )
                    XCTFail("Expected redirect rejection")
                } catch let error as RemoteSyncError {
                    XCTAssertEqual(error, .redirectBlocked(statusCode: 302))
                }
            }
        }
    }

    func testFetchCycleSummaryDistinguishesUnknownDeviceFromUnsupportedRoute() async throws {
        MockRemoteSyncURLProtocol.handlerLock.withLock {
            $0 = { request, _ in
                let response = HTTPURLResponse(url: request.url!, statusCode: 404, httpVersion: "HTTP/1.1", headerFields: nil)!
                return (response, Data(#"{"detail":"device not found"}"#.utf8))
            }
        }
        let client = RemoteSyncClient(session: makeMockSession())
        do {
            _ = try await client.fetchCycleSummary(from: "https://panel.example.com/push", deviceID: "dev-1", token: "secret")
            XCTFail("Expected device-not-found error")
        } catch let error as RemoteSyncError {
            XCTAssertEqual(error, .cycleDeviceNotFound)
        }
    }

    private func waitUntil(timeout: Duration, condition: @escaping @Sendable () async -> Bool) async throws {
        let deadline = ContinuousClock.now + timeout
        while ContinuousClock.now < deadline {
            if await condition() {
                return
            }
            try await Task.sleep(for: .milliseconds(15))
        }
        XCTFail("Condition not met within \(timeout)")
    }

    private func makeMockSession() -> URLSession {
        let cfg = URLSessionConfiguration.ephemeral
        cfg.protocolClasses = [MockRemoteSyncURLProtocol.self]
        return URLSession(configuration: cfg)
    }
}

@MainActor
private final class MockConnectivityMonitor: RemoteSyncConnectivityMonitoring {
    private var onNetworkChange: (@MainActor (RemoteSyncNetworkSnapshot) -> Void)?
    private var onSystemWake: (@MainActor () -> Void)?

    func start(
        onNetworkChange: @escaping @MainActor (RemoteSyncNetworkSnapshot) -> Void,
        onSystemWake: @escaping @MainActor () -> Void
    ) {
        self.onNetworkChange = onNetworkChange
        self.onSystemWake = onSystemWake
    }

    func stop() {
        onNetworkChange = nil
        onSystemWake = nil
    }

    func emitNetwork(_ snapshot: RemoteSyncNetworkSnapshot) {
        onNetworkChange?(snapshot)
    }

    func emitWake() {
        onSystemWake?()
    }
}
