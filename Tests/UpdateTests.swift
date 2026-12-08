import Darwin
import Foundation
import os
import XCTest

private final class MockUpdateURLProtocol: URLProtocol, @unchecked Sendable {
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
            if (300...399).contains(response.statusCode),
               let location = response.value(forHTTPHeaderField: "Location"),
               let redirectURL = URL(string: location) {
                let redirected = URLRequest(url: redirectURL)
                client?.urlProtocol(self, wasRedirectedTo: redirected, redirectResponse: response)
                return
            }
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
final class UpdateTests: XCTestCase {
    // MARK: - SemVer Parsing & Comparison

    func testAppVersionParsingAndComparison() throws {
        let v100 = try XCTUnwrap(AppVersion("v1.0.0"))
        let v100Bare = try XCTUnwrap(AppVersion("1.0.0"))
        let v10 = try XCTUnwrap(AppVersion("1.0"))
        let v101 = try XCTUnwrap(AppVersion("1.0.1"))
        let v120 = try XCTUnwrap(AppVersion("1.2.0"))
        let v1100 = try XCTUnwrap(AppVersion("1.10.0"))
        let v200 = try XCTUnwrap(AppVersion("V2.0.0"))

        XCTAssertEqual(v100, v100Bare)
        XCTAssertEqual(v100, v10)
        XCTAssertEqual(v100.displayString, "v1.0.0")
        XCTAssertLessThan(v100, v101)
        XCTAssertLessThan(v101, v120)
        XCTAssertLessThan(v120, v1100)
        XCTAssertLessThan(v1100, v200)

        let alpha = try XCTUnwrap(AppVersion("1.2.0-alpha"))
        let alpha1 = try XCTUnwrap(AppVersion("1.2.0-alpha.1"))
        let beta2 = try XCTUnwrap(AppVersion("1.2.0-beta.2"))
        let beta10 = try XCTUnwrap(AppVersion("1.2.0-beta.10"))
        let rc1 = try XCTUnwrap(AppVersion("1.2.0-rc.1"))
        XCTAssertLessThan(alpha, alpha1)
        XCTAssertLessThan(alpha1, beta2)
        XCTAssertLessThan(beta2, beta10)
        XCTAssertLessThan(beta10, rc1)
        XCTAssertLessThan(rc1, v120)

        XCTAssertEqual(AppVersion("1.0.0+build.1"), AppVersion("1.0.0+build.2"))

        for invalid in ["", "   ", "v", "1..0", "1.a.0", "1.0.0-", "1.0.0+", "1.0.0-beta..1", "abc"] {
            XCTAssertNil(AppVersion(invalid), "Expected nil for '\(invalid)'")
        }
    }

    // MARK: - GitHub Release Parsing & Trust Policy

    func testGitHubReleaseParserPrefersZipAndFallsBackToDmg() throws {
        let bothJSON = """
        {
          "tag_name": "v1.1.0",
          "name": "Antigravity Usage Bar v1.1.0",
          "html_url": "https://github.com/JidaDiao/antigravity-usage-bar/releases/tag/v1.1.0",
          "body": "Release notes",
          "draft": false,
          "prerelease": false,
          "published_at": "2026-11-28T10:00:00Z",
          "assets": [
            {
              "name": "Antigravity-Usage-Bar-1.1.0-macOS.dmg",
              "browser_download_url": "https://github.com/JidaDiao/antigravity-usage-bar/releases/download/v1.1.0/Antigravity-Usage-Bar-1.1.0-macOS.dmg",
              "size": 2900000
            },
            {
              "name": "Antigravity-Usage-Bar-1.1.0-macOS.dmg.sha256",
              "browser_download_url": "https://github.com/JidaDiao/antigravity-usage-bar/releases/download/v1.1.0/Antigravity-Usage-Bar-1.1.0-macOS.dmg.sha256",
              "size": 104
            },
            {
              "name": "Antigravity-Usage-Bar-1.1.0-macOS.zip",
              "browser_download_url": "https://github.com/JidaDiao/antigravity-usage-bar/releases/download/v1.1.0/Antigravity-Usage-Bar-1.1.0-macOS.zip",
              "size": 2700000
            },
            {
              "name": "Antigravity-Usage-Bar-1.1.0-macOS.zip.sha256",
              "browser_download_url": "https://github.com/JidaDiao/antigravity-usage-bar/releases/download/v1.1.0/Antigravity-Usage-Bar-1.1.0-macOS.zip.sha256",
              "size": 104
            }
          ]
        }
        """

        let preferred = try XCTUnwrap(GitHubReleaseParser.parse(data: Data(bothJSON.utf8), architecture: "arm64"))
        XCTAssertEqual(preferred.version, AppVersion("1.1.0"))
        XCTAssertEqual(preferred.asset.format, .zip)
        XCTAssertEqual(preferred.asset.name, "Antigravity-Usage-Bar-1.1.0-macOS.zip")
        if case let .assetURL(url, expectedName) = preferred.checksum {
            XCTAssertTrue(url.absoluteString.hasSuffix(".zip.sha256"))
            XCTAssertEqual(expectedName, "Antigravity-Usage-Bar-1.1.0-macOS.zip")
        } else {
            XCTFail("Expected sidecar .sha256 checksum URL")
        }

        let dmgOnlyJSON = """
        {
          "tag_name": "v1.0.1",
          "html_url": "https://github.com/JidaDiao/antigravity-usage-bar/releases/tag/v1.0.1",
          "assets": [
            {
              "name": "Antigravity-Usage-Bar-1.0.1-macOS.dmg",
              "browser_download_url": "https://github.com/JidaDiao/antigravity-usage-bar/releases/download/v1.0.1/Antigravity-Usage-Bar-1.0.1-macOS.dmg",
              "size": 2800000,
              "digest": "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
            }
          ]
        }
        """
        let fallback = try XCTUnwrap(GitHubReleaseParser.parse(data: Data(dmgOnlyJSON.utf8), architecture: "arm64"))
        XCTAssertEqual(fallback.asset.format, .dmg)
        XCTAssertEqual(
            fallback.checksum,
            .inlineSHA256("aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa")
        )
    }

    func testGitHubReleaseParserFiltersArchDraftsUntrustedAndMissingChecksum() throws {
        let draftJSON = """
        {
          "tag_name": "v2.0.0",
          "html_url": "https://github.com/JidaDiao/antigravity-usage-bar/releases/tag/v2.0.0",
          "draft": true,
          "assets": []
        }
        """
        XCTAssertNil(try GitHubReleaseParser.parse(data: Data(draftJSON.utf8), architecture: "arm64"))

        let wrongArchJSON = """
        {
          "tag_name": "v1.2.0",
          "html_url": "https://github.com/JidaDiao/antigravity-usage-bar/releases/tag/v1.2.0",
          "assets": [
            {
              "name": "Antigravity-Usage-Bar-1.2.0-macOS-x86_64.dmg",
              "browser_download_url": "https://github.com/JidaDiao/antigravity-usage-bar/releases/download/v1.2.0/Antigravity-Usage-Bar-1.2.0-macOS-x86_64.dmg",
              "size": 1000,
              "digest": "sha256:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
            }
          ]
        }
        """
        XCTAssertThrowsError(try GitHubReleaseParser.parse(data: Data(wrongArchJSON.utf8), architecture: "arm64")) { error in
            XCTAssertEqual(error as? UpdateError, .noCompatibleAsset)
        }
        let intelMatch = try XCTUnwrap(GitHubReleaseParser.parse(data: Data(wrongArchJSON.utf8), architecture: "x86_64"))
        XCTAssertEqual(intelMatch.asset.name, "Antigravity-Usage-Bar-1.2.0-macOS-x86_64.dmg")

        let untrustedJSON = """
        {
          "tag_name": "v1.2.0",
          "html_url": "https://github.com/JidaDiao/antigravity-usage-bar/releases/tag/v1.2.0",
          "assets": [
            {
              "name": "Antigravity-Usage-Bar-1.2.0-macOS.zip",
              "browser_download_url": "https://evil.example.test/Antigravity-Usage-Bar-1.2.0-macOS.zip",
              "size": 1000,
              "digest": "sha256:cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc"
            }
          ]
        }
        """
        XCTAssertThrowsError(try GitHubReleaseParser.parse(data: Data(untrustedJSON.utf8), architecture: "arm64")) { error in
            XCTAssertEqual(error as? UpdateError, .untrustedURL("evil.example.test"))
        }

        let noChecksumJSON = """
        {
          "tag_name": "v1.2.0",
          "html_url": "https://github.com/JidaDiao/antigravity-usage-bar/releases/tag/v1.2.0",
          "assets": [
            {
              "name": "Antigravity-Usage-Bar-1.2.0-macOS.zip",
              "browser_download_url": "https://github.com/JidaDiao/antigravity-usage-bar/releases/download/v1.2.0/Antigravity-Usage-Bar-1.2.0-macOS.zip",
              "size": 1000
            }
          ]
        }
        """
        XCTAssertThrowsError(try GitHubReleaseParser.parse(data: Data(noChecksumJSON.utf8), architecture: "arm64")) { error in
            XCTAssertEqual(error as? UpdateError, .missingChecksum)
        }
    }

    func testParseSHA256TextValidatesDigestAndFilename() throws {
        let hex = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
        XCTAssertEqual(
            try GitHubReleaseParser.parseSHA256Text("\(hex.uppercased())  Antigravity-Usage-Bar-1.1.0-macOS.zip\n", expectedFilename: "Antigravity-Usage-Bar-1.1.0-macOS.zip"),
            hex
        )
        XCTAssertEqual(
            try GitHubReleaseParser.parseSHA256Text("\(hex) *dist/Antigravity-Usage-Bar-1.1.0-macOS.zip", expectedFilename: "Antigravity-Usage-Bar-1.1.0-macOS.zip"),
            hex
        )
        XCTAssertEqual(
            try GitHubReleaseParser.parseSHA256Text("  \(hex)  \n", expectedFilename: "Antigravity-Usage-Bar-1.1.0-macOS.zip"),
            hex
        )
        XCTAssertThrowsError(
            try GitHubReleaseParser.parseSHA256Text("\(hex)  other.zip", expectedFilename: "Antigravity-Usage-Bar-1.1.0-macOS.zip")
        )
        XCTAssertThrowsError(
            try GitHubReleaseParser.parseSHA256Text("not-a-hash  Antigravity-Usage-Bar-1.1.0-macOS.zip", expectedFilename: "Antigravity-Usage-Bar-1.1.0-macOS.zip")
        )
    }

    func testTrustPolicyValidation() {
        XCTAssertTrue(UpdateTrust.isTrustedGitHubURL(URL(string: "https://api.github.com/repos/JidaDiao/antigravity-usage-bar/releases/latest")!))
        XCTAssertTrue(UpdateTrust.isTrustedGitHubURL(URL(string: "https://github.com/JidaDiao/antigravity-usage-bar/releases/download/v1.0.0/a.zip")!))
        XCTAssertTrue(UpdateTrust.isTrustedGitHubURL(URL(string: "https://objects.githubusercontent.com/github-production-release-asset-123/file")!))
        XCTAssertTrue(UpdateTrust.isTrustedGitHubURL(URL(string: "https://release-assets.githubusercontent.com/file")!))
        XCTAssertFalse(UpdateTrust.isTrustedGitHubURL(URL(string: "http://github.com/a/b")!))
        XCTAssertFalse(UpdateTrust.isTrustedGitHubURL(URL(string: "https://github.com.evil.test/a/b")!))
        XCTAssertFalse(UpdateTrust.isTrustedGitHubURL(URL(string: "https://notgithubusercontent.com/file")!))
    }

    // MARK: - Install Eligibility

    func testInstallEligibilityDetectsWritableTranslocatedAndReadOnlyParents() throws {
        let root = try makeTemporaryRoot()
        defer { try? FileManager.default.removeItem(at: root) }

        let writableApp = root.appending(path: "Antigravity Usage Bar.app", directoryHint: .isDirectory)
        try FileManager.default.createDirectory(at: writableApp, withIntermediateDirectories: true)
        XCTAssertEqual(
            UpdateInstallEligibility.evaluate(bundleURL: writableApp),
            .writableDirect(targetApp: writableApp.standardizedFileURL)
        )

        let translocated = root.appending(path: "AppTranslocation/ABC/d/Antigravity Usage Bar.app", directoryHint: .isDirectory)
        try FileManager.default.createDirectory(at: translocated, withIntermediateDirectories: true)
        if case .ineligible(let reason) = UpdateInstallEligibility.evaluate(bundleURL: translocated) {
            XCTAssertTrue(reason.contains("隔离目录"))
        } else {
            XCTFail("Expected translocated app to be ineligible")
        }

        let nonApp = root.appending(path: "PlainFolder", directoryHint: .isDirectory)
        try FileManager.default.createDirectory(at: nonApp, withIntermediateDirectories: true)
        if case .ineligible = UpdateInstallEligibility.evaluate(bundleURL: nonApp) {
            // Expected.
        } else {
            XCTFail("Expected non-.app directory to be ineligible")
        }

        let lockedDir = root.appending(path: "LockedApps", directoryHint: .isDirectory)
        let lockedApp = lockedDir.appending(path: "Antigravity Usage Bar.app", directoryHint: .isDirectory)
        try FileManager.default.createDirectory(at: lockedApp, withIntermediateDirectories: true)
        XCTAssertEqual(chmod(lockedDir.path(percentEncoded: false), 0o555), 0)
        defer { _ = chmod(lockedDir.path(percentEncoded: false), 0o755) }
        XCTAssertEqual(
            UpdateInstallEligibility.evaluate(bundleURL: lockedApp),
            .requiresAdminAuthorization(targetApp: lockedApp.standardizedFileURL)
        )
    }

    // MARK: - Archive Extraction & Bundle Validation

    func testZipExtractionAndBundleValidation() async throws {
        let root = try makeTemporaryRoot()
        defer { try? FileManager.default.removeItem(at: root) }

        let sourceApp = try await makeSignedDummyApp(
            in: root.appending(path: "build"),
            bundleID: "com.jixiaojian.antigravity-usage-board",
            version: "1.1.0"
        )

        let zipURL = root.appending(path: "Antigravity-Usage-Bar-1.1.0-macOS.zip")
        let zipResult = try await SubprocessRunner.run(
            executable: "/usr/bin/ditto",
            arguments: ["-c", "-k", "--keepParent", "--norsrc", sourceApp.path(percentEncoded: false), zipURL.path(percentEncoded: false)]
        )
        XCTAssertEqual(zipResult.status, 0, zipResult.stderrString)

        let workDir = root.appending(path: "work", directoryHint: .isDirectory)
        try FileManager.default.createDirectory(at: workDir, withIntermediateDirectories: true)

        let stagedApp = try await UpdateArchiveExtractor.extractCleanApp(from: zipURL, format: .zip, workDir: workDir)
        let expectedVersion = try XCTUnwrap(AppVersion("1.1.0"))

        try await UpdateBundleValidator.validate(
            stagedApp: stagedApp,
            expectedBundleID: "com.jixiaojian.antigravity-usage-board",
            expectedVersion: expectedVersion
        )

        // Wrong bundle ID must fail.
        do {
            try await UpdateBundleValidator.validate(
                stagedApp: stagedApp,
                expectedBundleID: "com.other.app",
                expectedVersion: expectedVersion
            )
            XCTFail("Expected bundle ID mismatch error")
        } catch let error as UpdateError {
            if case .bundleValidationFailed = error {} else { XCTFail("Unexpected error: \(error)") }
        }

        // Wrong version must fail.
        do {
            try await UpdateBundleValidator.validate(
                stagedApp: stagedApp,
                expectedBundleID: "com.jixiaojian.antigravity-usage-board",
                expectedVersion: try XCTUnwrap(AppVersion("1.2.0"))
            )
            XCTFail("Expected version mismatch error")
        } catch let error as UpdateError {
            if case .bundleValidationFailed = error {} else { XCTFail("Unexpected error: \(error)") }
        }

        // Tampering with executable must fail codesign verification.
        let execURL = stagedApp.appending(path: "Contents/MacOS/DummyApp")
        try Data("#!/bin/sh\necho tampered\n".utf8).write(to: execURL)
        do {
            try await UpdateBundleValidator.validate(
                stagedApp: stagedApp,
                expectedBundleID: "com.jixiaojian.antigravity-usage-board",
                expectedVersion: expectedVersion
            )
            XCTFail("Expected codesign verification failure after tampering")
        } catch let error as UpdateError {
            if case .bundleValidationFailed = error {} else { XCTFail("Unexpected error: \(error)") }
        }
    }

    func testDmgExtractionMountsCopiesDetachesAndValidatesBundle() async throws {
        let root = try makeTemporaryRoot()
        defer { try? FileManager.default.removeItem(at: root) }

        let stageDir = root.appending(path: "dmg-src", directoryHint: .isDirectory)
        _ = try await makeSignedDummyApp(
            in: stageDir,
            bundleID: "com.jixiaojian.antigravity-usage-board",
            version: "1.1.0"
        )
        // Include /Applications symlink just like scripts/build-dmg.sh to verify symlink entries are ignored.
        try FileManager.default.createSymbolicLink(
            at: stageDir.appending(path: "Applications"),
            withDestinationURL: URL(fileURLWithPath: "/Applications")
        )

        let dmgURL = root.appending(path: "Antigravity-Usage-Bar-1.1.0-macOS.dmg")
        let create = try await SubprocessRunner.run(
            executable: "/usr/bin/hdiutil",
            arguments: [
                "create",
                "-volname", "Antigravity Usage Bar",
                "-srcfolder", stageDir.path(percentEncoded: false),
                "-ov",
                "-format", "UDZO",
                dmgURL.path(percentEncoded: false),
            ]
        )
        XCTAssertEqual(create.status, 0, create.stderrString)

        let workDir = root.appending(path: "work-dmg", directoryHint: .isDirectory)
        try FileManager.default.createDirectory(at: workDir, withIntermediateDirectories: true)

        let stagedApp = try await UpdateArchiveExtractor.extractCleanApp(from: dmgURL, format: .dmg, workDir: workDir)
        try await UpdateBundleValidator.validate(
            stagedApp: stagedApp,
            expectedBundleID: "com.jixiaojian.antigravity-usage-board",
            expectedVersion: try XCTUnwrap(AppVersion("1.1.0"))
        )

        // Ensure the temporary mount directory was cleanly detached (no mounted files remain).
        let mountContents = try FileManager.default.contentsOfDirectory(
            at: workDir.appending(path: "mount"),
            includingPropertiesForKeys: nil
        )
        XCTAssertTrue(mountContents.isEmpty, "DMG mountpoint should be detached after extraction")
    }

    // MARK: - Network Client, ETag, Redirect Guard & Updater State Machine

    func testAppUpdaterCheckETagDismissAndRateLimit() async throws {
        let suiteName = "UpdateTests.\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suiteName))
        defer { defaults.removePersistentDomain(forName: suiteName) }

        let root = try makeTemporaryRoot()
        defer { try? FileManager.default.removeItem(at: root) }
        let appURL = root.appending(path: "Antigravity Usage Bar.app", directoryHint: .isDirectory)
        try FileManager.default.createDirectory(at: appURL, withIntermediateDirectories: true)

        let releaseJSON = """
        {
          "tag_name": "v1.2.0",
          "name": "Antigravity Usage Bar v1.2.0",
          "html_url": "https://github.com/JidaDiao/antigravity-usage-bar/releases/tag/v1.2.0",
          "body": "New update",
          "assets": [
            {
              "name": "Antigravity-Usage-Bar-1.2.0-macOS.zip",
              "browser_download_url": "https://github.com/JidaDiao/antigravity-usage-bar/releases/download/v1.2.0/Antigravity-Usage-Bar-1.2.0-macOS.zip",
              "size": 1234,
              "digest": "sha256:dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd"
            }
          ]
        }
        """

        let requestCount = OSAllocatedUnfairLock(initialState: 0)
        MockUpdateURLProtocol.handlerLock.withLock { handler in
            handler = { request in
                let count = requestCount.withLock { c -> Int in
                    c += 1
                    return c
                }
                if count == 1 {
                    let response = HTTPURLResponse(
                        url: request.url!,
                        statusCode: 200,
                        httpVersion: "HTTP/1.1",
                        headerFields: ["Content-Type": "application/json", "ETag": "\"etag-120\""]
                    )!
                    return (response, Data(releaseJSON.utf8))
                } else if count == 2 {
                    XCTAssertEqual(request.value(forHTTPHeaderField: "If-None-Match"), "\"etag-120\"")
                    let response = HTTPURLResponse(
                        url: request.url!,
                        statusCode: 304,
                        httpVersion: "HTTP/1.1",
                        headerFields: ["ETag": "\"etag-120\""]
                    )!
                    return (response, Data())
                } else {
                    let response = HTTPURLResponse(
                        url: request.url!,
                        statusCode: 403,
                        httpVersion: "HTTP/1.1",
                        headerFields: ["X-RateLimit-Remaining": "0"]
                    )!
                    return (response, Data())
                }
            }
        }
        defer { MockUpdateURLProtocol.handlerLock.withLock { $0 = nil } }

        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [MockUpdateURLProtocol.self]
        let client = UpdateNetworkClient(
            repository: "JidaDiao/antigravity-usage-bar",
            currentVersionString: "1.0.0",
            sessionConfiguration: config,
            architecture: "arm64"
        )

        let updater = AppUpdater(
            client: client,
            defaults: defaults,
            bundleURL: appURL,
            currentVersionOverride: "1.0.0",
            terminateApp: {}
        )

        await updater.performCheck(userInitiated: true)
        guard case .available(let release) = updater.phase else {
            return XCTFail("Expected .available, got \(updater.phase)")
        }
        XCTAssertEqual(release.version, AppVersion("1.2.0"))
        XCTAssertTrue(updater.shouldShowBanner)

        // Dismiss hides banner on main panel while keeping pending update visible in Settings.
        updater.dismissBanner()
        XCTAssertFalse(updater.shouldShowBanner)
        XCTAssertTrue(updater.hasPendingUpdate)

        // Second check sends If-None-Match and handles 304 Not Modified without losing cached release.
        await updater.performCheck(userInitiated: false)
        XCTAssertEqual(updater.phase, .available(release))
        XCTAssertFalse(updater.shouldShowBanner)

        // Third check hits rate limit (403 with X-RateLimit-Remaining: 0).
        await updater.performCheck(userInitiated: true)
        guard case .failed(let message, let keptRelease, let canRetry) = updater.phase else {
            return XCTFail("Expected .failed on rate limit, got \(updater.phase)")
        }
        XCTAssertTrue(message.contains("受限"))
        XCTAssertEqual(keptRelease, release)
        XCTAssertTrue(canRetry)
    }

    func testAppUpdaterPersistsReleaseAcrossRestartAndThrottlesPanelOpenChecks() async throws {
        let suiteName = "UpdateTests.Persistence.\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suiteName))
        defer { defaults.removePersistentDomain(forName: suiteName) }

        let root = try makeTemporaryRoot()
        defer { try? FileManager.default.removeItem(at: root) }
        let appURL = root.appending(path: "Antigravity Usage Bar.app", directoryHint: .isDirectory)
        try FileManager.default.createDirectory(at: appURL, withIntermediateDirectories: true)

        let releaseJSON = """
        {
          "tag_name": "v1.3.0",
          "name": "Antigravity Usage Bar v1.3.0",
          "html_url": "https://github.com/JidaDiao/antigravity-usage-bar/releases/tag/v1.3.0",
          "body": "Persisted update",
          "assets": [
            {
              "name": "Antigravity-Usage-Bar-1.3.0-macOS.zip",
              "browser_download_url": "https://github.com/JidaDiao/antigravity-usage-bar/releases/download/v1.3.0/Antigravity-Usage-Bar-1.3.0-macOS.zip",
              "size": 2048,
              "digest": "sha256:eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee"
            }
          ]
        }
        """

        let requestCount = OSAllocatedUnfairLock(initialState: 0)
        MockUpdateURLProtocol.handlerLock.withLock { handler in
            handler = { request in
                let count = requestCount.withLock { c -> Int in
                    c += 1
                    return c
                }
                if count == 1 {
                    let response = HTTPURLResponse(
                        url: request.url!,
                        statusCode: 200,
                        httpVersion: "HTTP/1.1",
                        headerFields: ["Content-Type": "application/json", "ETag": "\"etag-130\""]
                    )!
                    return (response, Data(releaseJSON.utf8))
                }
                XCTAssertEqual(request.value(forHTTPHeaderField: "If-None-Match"), "\"etag-130\"")
                let response = HTTPURLResponse(
                    url: request.url!,
                    statusCode: 304,
                    httpVersion: "HTTP/1.1",
                    headerFields: ["ETag": "\"etag-130\""]
                )!
                return (response, Data())
            }
        }
        defer { MockUpdateURLProtocol.handlerLock.withLock { $0 = nil } }

        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [MockUpdateURLProtocol.self]
        let client = UpdateNetworkClient(
            repository: "JidaDiao/antigravity-usage-bar",
            currentVersionString: "1.0.0",
            sessionConfiguration: config,
            architecture: "arm64"
        )

        let first = AppUpdater(
            client: client,
            defaults: defaults,
            bundleURL: appURL,
            currentVersionOverride: "1.0.0",
            terminateApp: {}
        )
        var stateChanges = 0
        first.onStateChange = { stateChanges += 1 }
        await first.performCheck(userInitiated: false)
        XCTAssertGreaterThanOrEqual(stateChanges, 1)

        // Simulate app restart with same defaults: phase must immediately be .available without network call.
        let restarted = AppUpdater(
            client: client,
            defaults: defaults,
            bundleURL: appURL,
            currentVersionOverride: "1.0.0",
            terminateApp: {}
        )
        guard case .available(let restoredRelease) = restarted.phase else {
            return XCTFail("Expected restored .available on restart, got \(restarted.phase)")
        }
        XCTAssertEqual(restoredRelease.version, AppVersion("1.3.0"))
        XCTAssertTrue(restarted.shouldShowBanner)
        XCTAssertTrue(restarted.hasPendingUpdate)

        // Within 15-minute throttle window, opening the panel should NOT hit the network.
        restarted.checkIfNeededOnPanelOpen()
        try? await Task.sleep(for: .milliseconds(50))
        XCTAssertEqual(requestCount.withLock { $0 }, 1)

        // Backdate lastUpdateCheck beyond 15 minutes; opening panel sends conditional If-None-Match check.
        defaults.set(Date().timeIntervalSince1970 - AppUpdater.panelOpenCheckInterval - 5, forKey: UpdateDefaults.lastCheck)
        let expiredCheckUpdater = AppUpdater(
            client: client,
            defaults: defaults,
            bundleURL: appURL,
            currentVersionOverride: "1.0.0",
            terminateApp: {}
        )
        expiredCheckUpdater.checkIfNeededOnPanelOpen()
        for _ in 0..<20 where requestCount.withLock({ $0 }) < 2 {
            try? await Task.sleep(for: .milliseconds(25))
        }
        XCTAssertEqual(requestCount.withLock { $0 }, 2)

        // Dismissed version and cached payload must be cleaned once upgraded to >= 1.3.0.
        expiredCheckUpdater.dismissBanner()
        XCTAssertFalse(expiredCheckUpdater.shouldShowBanner)
        XCTAssertTrue(expiredCheckUpdater.hasPendingUpdate)

        let upgraded = AppUpdater(
            client: UpdateNetworkClient(
                repository: "JidaDiao/antigravity-usage-bar",
                currentVersionString: "1.3.0",
                sessionConfiguration: config,
                architecture: "arm64"
            ),
            defaults: defaults,
            bundleURL: appURL,
            currentVersionOverride: "1.3.0",
            terminateApp: {}
        )
        XCTAssertEqual(upgraded.phase, .idle)
        XCTAssertNil(upgraded.bannerDismissedVersion)
        XCTAssertNil(defaults.data(forKey: UpdateDefaults.cachedReleasePayload))
        XCTAssertNil(defaults.string(forKey: UpdateDefaults.dismissedVersion))
    }

    func testDownloadVerifiesSHA256AndRejectsUntrustedRedirectAndOversize() async throws {
        let root = try makeTemporaryRoot()
        defer { try? FileManager.default.removeItem(at: root) }

        let payload = Data(repeating: 0x42, count: 4096)
        let payloadFile = root.appending(path: "source.bin")
        try payload.write(to: payloadFile)
        let expectedHex = try UpdateNetworkClient.sha256Hex(of: payloadFile)

        MockUpdateURLProtocol.handlerLock.withLock { handler in
            handler = { request in
                let path = request.url?.path ?? ""
                if path.hasSuffix("/good.zip") {
                    let response = HTTPURLResponse(
                        url: request.url!,
                        statusCode: 200,
                        httpVersion: "HTTP/1.1",
                        headerFields: ["Content-Length": "\(payload.count)"]
                    )!
                    return (response, payload)
                }
                if path.hasSuffix("/redirect-evil.zip") {
                    let response = HTTPURLResponse(
                        url: request.url!,
                        statusCode: 302,
                        httpVersion: "HTTP/1.1",
                        headerFields: ["Location": "https://evil.example.test/malware.zip"]
                    )!
                    return (response, Data())
                }
                let response = HTTPURLResponse(url: request.url!, statusCode: 404, httpVersion: "HTTP/1.1", headerFields: nil)!
                return (response, Data())
            }
        }
        defer { MockUpdateURLProtocol.handlerLock.withLock { $0 = nil } }

        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [MockUpdateURLProtocol.self]
        let client = UpdateNetworkClient(sessionConfiguration: config)

        let destination = root.appending(path: "downloaded.zip")
        try await client.downloadFile(
            from: URL(string: "https://github.com/JidaDiao/antigravity-usage-bar/releases/download/v1.1.0/good.zip")!,
            to: destination,
            maxBytes: 100_000,
            onProgress: { _, _ in }
        )
        XCTAssertEqual(try UpdateNetworkClient.sha256Hex(of: destination), expectedHex)

        // Oversize guard.
        let smallDest = root.appending(path: "oversize.zip")
        do {
            try await client.downloadFile(
                from: URL(string: "https://github.com/JidaDiao/antigravity-usage-bar/releases/download/v1.1.0/good.zip")!,
                to: smallDest,
                maxBytes: 1024,
                onProgress: { _, _ in }
            )
            XCTFail("Expected .fileTooLarge")
        } catch let error as UpdateError {
            XCTAssertEqual(error, .fileTooLarge)
        }

        // Untrusted redirect host guard.
        let redirectDest = root.appending(path: "redirect.zip")
        do {
            try await client.downloadFile(
                from: URL(string: "https://github.com/JidaDiao/antigravity-usage-bar/releases/download/v1.1.0/redirect-evil.zip")!,
                to: redirectDest,
                maxBytes: 100_000,
                onProgress: { _, _ in }
            )
            XCTFail("Expected .untrustedURL on redirect")
        } catch let error as UpdateError {
            XCTAssertEqual(error, .untrustedURL("evil.example.test"))
        }
    }

    // MARK: - Atomic Swap Helper Script

    func testSwapHelperScriptReplacesAndRollsBackCleanly() async throws {
        let root = try makeTemporaryRoot()
        defer { try? FileManager.default.removeItem(at: root) }

        let targetApp = root.appending(path: "Apps/Antigravity Usage Bar.app", directoryHint: .isDirectory)
        try FileManager.default.createDirectory(at: targetApp, withIntermediateDirectories: true)
        try Data("v1.0.0".utf8).write(to: targetApp.appending(path: "version.txt"))

        let workDir = root.appending(path: "work-success", directoryHint: .isDirectory)
        let stagedApp = workDir.appending(path: "staged/Antigravity Usage Bar.app", directoryHint: .isDirectory)
        try FileManager.default.createDirectory(at: stagedApp, withIntermediateDirectories: true)
        try Data("v1.1.0".utf8).write(to: stagedApp.appending(path: "version.txt"))

        let scriptURL = try UpdateInstaller.writeHelperScript(in: workDir)
        let logFile = root.appending(path: "update.log")

        let success = try await SubprocessRunner.run(
            executable: "/bin/sh",
            arguments: [
                scriptURL.path(percentEncoded: false),
                "0",
                stagedApp.path(percentEncoded: false),
                targetApp.path(percentEncoded: false),
                workDir.path(percentEncoded: false),
                String(getuid()),
                logFile.path(percentEncoded: false),
                "skip",
            ]
        )
        XCTAssertEqual(success.status, 0, success.stderrString)
        XCTAssertEqual(try String(contentsOf: targetApp.appending(path: "version.txt"), encoding: .utf8), "v1.1.0")
        XCTAssertFalse(FileManager.default.fileExists(atPath: workDir.path(percentEncoded: false)))

        // Rollback case: missing staged app causes second `mv` to fail; original targetApp must be restored.
        let failWorkDir = root.appending(path: "work-fail", directoryHint: .isDirectory)
        try FileManager.default.createDirectory(at: failWorkDir, withIntermediateDirectories: true)
        let failScriptURL = try UpdateInstaller.writeHelperScript(in: failWorkDir)
        let missingStaged = failWorkDir.appending(path: "staged/DoesNotExist.app")

        let failure = try await SubprocessRunner.run(
            executable: "/bin/sh",
            arguments: [
                failScriptURL.path(percentEncoded: false),
                "0",
                missingStaged.path(percentEncoded: false),
                targetApp.path(percentEncoded: false),
                failWorkDir.path(percentEncoded: false),
                String(getuid()),
                logFile.path(percentEncoded: false),
                "skip",
            ]
        )
        XCTAssertNotEqual(failure.status, 0)
        XCTAssertEqual(try String(contentsOf: targetApp.appending(path: "version.txt"), encoding: .utf8), "v1.1.0")

        // Elevated inline script syntax check + symlinked log file protection check.
        let syntaxCheck = try await SubprocessRunner.run(
            executable: "/bin/sh",
            arguments: ["-n", "-c", UpdateInstaller.elevatedHelperScriptBody]
        )
        XCTAssertEqual(syntaxCheck.status, 0, syntaxCheck.stderrString)

        let secretTarget = root.appending(path: "secret.txt")
        try Data("do-not-clobber".utf8).write(to: secretTarget)
        let symlinkLog = root.appending(path: "symlink.log")
        try FileManager.default.createSymbolicLink(at: symlinkLog, withDestinationURL: secretTarget)

        let symlinkWorkDir = root.appending(path: "work-symlink", directoryHint: .isDirectory)
        let symlinkStaged = symlinkWorkDir.appending(path: "staged/Antigravity Usage Bar.app", directoryHint: .isDirectory)
        try FileManager.default.createDirectory(at: symlinkStaged, withIntermediateDirectories: true)
        try Data("v1.2.0".utf8).write(to: symlinkStaged.appending(path: "version.txt"))
        let symlinkScript = try UpdateInstaller.writeHelperScript(in: symlinkWorkDir)
        let symlinkSwap = try await SubprocessRunner.run(
            executable: "/bin/sh",
            arguments: [
                symlinkScript.path(percentEncoded: false),
                "0",
                symlinkStaged.path(percentEncoded: false),
                targetApp.path(percentEncoded: false),
                symlinkWorkDir.path(percentEncoded: false),
                String(getuid()),
                symlinkLog.path(percentEncoded: false),
                "skip",
            ]
        )
        XCTAssertEqual(symlinkSwap.status, 0, symlinkSwap.stderrString)
        XCTAssertEqual(try String(contentsOf: secretTarget, encoding: .utf8), "do-not-clobber")
    }

    // MARK: - Helpers

    private func makeTemporaryRoot() throws -> URL {
        let root = FileManager.default.temporaryDirectory.appending(path: "agy-update-tests-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        return root
    }

    private func makeSignedDummyApp(in parent: URL, bundleID: String, version: String) async throws -> URL {
        let appURL = parent.appending(path: "Antigravity Usage Bar.app", directoryHint: .isDirectory)
        let macOSDir = appURL.appending(path: "Contents/MacOS", directoryHint: .isDirectory)
        try FileManager.default.createDirectory(at: macOSDir, withIntermediateDirectories: true)

        let plist = """
        <?xml version="1.0" encoding="UTF-8"?>
        <!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
        <plist version="1.0">
        <dict>
            <key>CFBundleIdentifier</key>
            <string>\(bundleID)</string>
            <key>CFBundleName</key>
            <string>Antigravity Usage Bar</string>
            <key>CFBundleExecutable</key>
            <string>DummyApp</string>
            <key>CFBundlePackageType</key>
            <string>APPL</string>
            <key>CFBundleShortVersionString</key>
            <string>\(version)</string>
            <key>CFBundleVersion</key>
            <string>2</string>
        </dict>
        </plist>
        """
        try Data(plist.utf8).write(to: appURL.appending(path: "Contents/Info.plist"))

        let execURL = macOSDir.appending(path: "DummyApp")
        try Data("#!/bin/sh\nexit 0\n".utf8).write(to: execURL)
        XCTAssertEqual(chmod(execURL.path(percentEncoded: false), 0o755), 0)

        let sign = try await SubprocessRunner.run(
            executable: "/usr/bin/codesign",
            arguments: ["--force", "--sign", "-", appURL.path(percentEncoded: false)]
        )
        XCTAssertEqual(sign.status, 0, sign.stderrString)
        return appURL
    }
}
