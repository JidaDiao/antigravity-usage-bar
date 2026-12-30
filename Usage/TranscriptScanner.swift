import Darwin
import Foundation

struct UsageSnapshot: Sendable {
    let reports: [UsageRange: UsageReport]
    let fileCount: Int
    let readFailures: Int
}

actor TranscriptScanner {
    private struct Transcript: Hashable {
        let url: URL
        let source: UsageSource
        let sessionID: String
    }

    private struct CachedTranscript {
        let stamp: FileStamp
        let inode: UInt64
        let device: UInt64
        let parsedByteOffset: UInt64
        let responses: [UsageResponse]
        let userInputs: [UsageUserInput]
    }

    private static let skippedDirectories: Set<String> = [".git", "node_modules"]

    private let appRoot: URL
    private let cliRoot: URL
    private let filename = "transcript_full.jsonl"
    private var metadataReader: SessionMetadataReader
    private var cache: [Transcript: CachedTranscript] = [:]
    private var previousDay: Date?
    private var previousHour: Date?
    private var previousCycleStart: Date?
    private var previousCycleWindows: LocalCycleWindows?
    private var nextEvent: Date?
    private var previousFailures = 0

    init(geminiRoot: URL = FileManager.default.homeDirectoryForCurrentUser.appending(path: ".gemini")) {
        appRoot = geminiRoot.appending(path: "antigravity/brain", directoryHint: .isDirectory)
        cliRoot = geminiRoot.appending(path: "antigravity-cli", directoryHint: .isDirectory)
        metadataReader = SessionMetadataReader(geminiRoot: geminiRoot)
    }

    func refresh(now: Date = .now, cycleStart: Date? = nil, cycleWindows: LocalCycleWindows? = nil) -> UsageSnapshot? {
        let (files, discoveryFailures) = discover()
        let (sessionMetadata, metadataChanged) = metadataReader.refresh()
        var failures = discoveryFailures
        var nextCache: [Transcript: CachedTranscript] = [:]
        var changed = metadataChanged || cycleStart != previousCycleStart
        changed = changed || previousCycleWindows != cycleWindows || nextEvent.map { $0 <= now } == true
        previousCycleWindows = cycleWindows
        previousCycleStart = cycleStart

        for file in files {
            guard let stamp = FileSystemProbe.regularFileStamp(at: file.url) else { continue }
            let previous = cache[file]
            if let previous, previous.stamp == stamp {
                nextCache[file] = previous
                continue
            }

            do {
                let result = try readIncremental(file, stamp: stamp, previous: previous)
                nextCache[file] = result.cached
                if result.didMutateData {
                    changed = true
                }
            } catch {
                // Retry on the next poll and keep the last complete snapshot of this file in the meantime.
                nextCache[file] = previous
                failures += 1
            }
        }

        changed = changed || cache.count != nextCache.count
        cache = nextCache
        let day = UsageCalendar.shanghai.startOfDay(for: now)
        let hour = UsageCalendar.shanghai.dateInterval(of: .hour, for: now)?.start
        guard changed || day != previousDay || hour != previousHour || failures != previousFailures else { return nil }
        previousDay = day
        previousHour = hour
        previousFailures = failures

        let responses = cache.values.flatMap(\.responses)
        let userInputs = cache.values.flatMap(\.userInputs)
        nextEvent = [
            responses.lazy.map(\.time).filter { $0 > now }.min(),
            userInputs.lazy.map(\.time).filter { $0 > now }.min()
        ].compactMap { $0 }.min()
        let reports = Dictionary(uniqueKeysWithValues: UsageRange.allCases.map { range in
            (
                range,
                UsageReport(
                    responses: responses,
                    userInputs: userInputs,
                    sessionMetadata: sessionMetadata,
                    range: range,
                    now: now,
                    cycleStart: cycleStart,
                    cycleWindows: cycleWindows
                )
            )
        })
        return UsageSnapshot(reports: reports, fileCount: cache.count, readFailures: failures)
    }

    /// Builds a fresh remote-push usage payload on demand using the current clock `now`,
    /// ensuring `generated_at` and sliding 192h/90d windows never go stale during idle periods
    /// while avoiding aggregation work when remote push is disabled.
    func remoteUsage(now: Date = .now) -> RemoteUsageData {
        let responses = cache.values.flatMap(\.responses)
        let userInputs = cache.values.flatMap(\.userInputs)
        return RemoteUsageBuilder.build(
            responses: responses,
            userInputs: userInputs,
            fileCount: cache.count,
            readFailures: previousFailures,
            now: now
        )
    }

    private func discover() -> ([Transcript], Int) {
        let manager = FileManager.default
        var files: [Transcript] = []
        var failures = 0

        if FileSystemProbe.isDirectory(appRoot.deletingLastPathComponent()),
           FileSystemProbe.isDirectory(appRoot) {
            do {
                for session in try manager.contentsOfDirectory(at: appRoot, includingPropertiesForKeys: nil)
                where FileSystemProbe.isDirectory(session) {
                    let generated = session.appending(path: ".system_generated", directoryHint: .isDirectory)
                    guard FileSystemProbe.isDirectory(generated) else { continue }
                    let logs = generated.appending(path: "logs", directoryHint: .isDirectory)
                    guard FileSystemProbe.isDirectory(logs) else { continue }
                    files.append(
                        Transcript(
                            url: logs.appending(path: filename),
                            source: .app,
                            sessionID: session.lastPathComponent
                        )
                    )
                }
            } catch {
                failures += 1
            }
        }

        if FileSystemProbe.isDirectory(cliRoot) {
            if let entries = manager.enumerator(
                at: cliRoot,
                includingPropertiesForKeys: nil,
                errorHandler: { _, _ in
                    failures += 1
                    return true
                }
            ) {
                for case let url as URL in entries {
                    let name = url.lastPathComponent
                    guard let info = FileSystemProbe.lstatInfo(url) else { continue }
                    let fileType = info.st_mode & S_IFMT
                    if fileType == S_IFDIR {
                        // Only skip descendants on real directories; calling skipDescendants() on
                        // non-directories skips the remaining siblings of the parent directory.
                        if Self.skippedDirectories.contains(name) {
                            entries.skipDescendants()
                        }
                        continue
                    }
                    if fileType == S_IFREG, name == filename {
                        files.append(
                            Transcript(
                                url: url,
                                source: .cli,
                                sessionID: cliSessionID(for: url)
                            )
                        )
                    }
                }
            } else {
                failures += 1
            }
        }
        return (files, failures)
    }

    private func cliSessionID(for url: URL) -> String {
        let rootParts = cliRoot.standardizedFileURL.pathComponents
        let fileParts = url.standardizedFileURL.pathComponents
        let relative = fileParts.starts(with: rootParts)
            ? Array(fileParts.dropFirst(rootParts.count))
            : fileParts

        if let brainIndex = relative.firstIndex(of: "brain"), brainIndex + 1 < relative.count {
            let candidate = relative[brainIndex + 1]
            if candidate != filename, !candidate.isEmpty {
                return candidate
            }
        }
        let directoryParts = relative.dropLast()
        if !directoryParts.isEmpty {
            return directoryParts.joined(separator: "/")
        }
        return url.deletingLastPathComponent().lastPathComponent
    }

    private func readIncremental(
        _ file: Transcript,
        stamp: FileStamp,
        previous: CachedTranscript?
    ) throws -> (cached: CachedTranscript, didMutateData: Bool) {
        let descriptor = file.url.withUnsafeFileSystemRepresentation { path in
            path.map { open($0, O_RDONLY | O_NOFOLLOW | O_NONBLOCK) } ?? -1
        }
        guard descriptor >= 0 else { throw CocoaError(.fileReadUnknown) }
        let handle = FileHandle(fileDescriptor: descriptor, closeOnDealloc: true)
        defer { try? handle.close() }

        var info = stat()
        guard fstat(descriptor, &info) == 0, (info.st_mode & S_IFMT) == S_IFREG else {
            throw CocoaError(.fileReadUnknown)
        }

        let inode = UInt64(info.st_ino)
        let device = UInt64(bitPattern: Int64(info.st_dev))
        let fileSize = info.st_size >= 0 ? UInt64(info.st_size) : 0

        let canTail: Bool
        let startOffset: UInt64
        if let previous,
           previous.inode == inode,
           previous.device == device,
           fileSize > previous.parsedByteOffset {
            canTail = true
            startOffset = previous.parsedByteOffset
            if startOffset > 0 {
                guard startOffset <= UInt64(off_t.max),
                      lseek(descriptor, off_t(startOffset), SEEK_SET) >= 0 else {
                    throw CocoaError(.fileReadUnknown)
                }
            }
        } else {
            canTail = false
            startOffset = 0
        }

        let data = try handle.readToEnd() ?? Data()
        let (parsed, consumedBytes) = TranscriptParser.parseTranscriptWithConsumedBytes(
            data,
            source: file.source,
            sessionID: file.sessionID
        )
        let nextOffset = startOffset + UInt64(consumedBytes)

        let responses: [UsageResponse]
        let userInputs: [UsageUserInput]
        let didMutateData: Bool
        if canTail, let previous {
            responses = previous.responses + parsed.responses
            userInputs = previous.userInputs + parsed.userInputs
            didMutateData = !parsed.responses.isEmpty || !parsed.userInputs.isEmpty
        } else {
            responses = parsed.responses
            userInputs = parsed.userInputs
            didMutateData = previous == nil
                || responses != previous?.responses
                || userInputs != previous?.userInputs
        }

        let cached = CachedTranscript(
            stamp: stamp,
            inode: inode,
            device: device,
            parsedByteOffset: nextOffset,
            responses: responses,
            userInputs: userInputs
        )
        return (cached, didMutateData)
    }
}
