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

    private struct FileStamp: Equatable {
        let size: off_t
        let seconds: Int
        let nanoseconds: Int
        let inode: ino_t
        let device: dev_t

        init(_ info: stat) {
            size = info.st_size
            seconds = info.st_mtimespec.tv_sec
            nanoseconds = info.st_mtimespec.tv_nsec
            inode = info.st_ino
            device = info.st_dev
        }
    }

    private struct CachedTranscript {
        let stamp: FileStamp
        let parsed: ParsedTranscript
    }

    private let appRoot: URL
    private let cliRoot: URL
    private let filename = "transcript_full.jsonl"
    private var metadataReader: SessionMetadataReader
    private var cache: [Transcript: CachedTranscript] = [:]
    private var previousDay: Date?
    private var previousFailures = 0

    init(geminiRoot: URL = FileManager.default.homeDirectoryForCurrentUser.appending(path: ".gemini")) {
        appRoot = geminiRoot.appending(path: "antigravity/brain", directoryHint: .isDirectory)
        cliRoot = geminiRoot.appending(path: "antigravity-cli", directoryHint: .isDirectory)
        metadataReader = SessionMetadataReader(geminiRoot: geminiRoot)
    }

    func refresh(now: Date = .now) -> UsageSnapshot? {
        let (files, discoveryFailures) = discover()
        let (sessionMetadata, metadataChanged) = metadataReader.refresh()
        var failures = discoveryFailures
        var nextCache: [Transcript: CachedTranscript] = [:]
        var changed = metadataChanged

        for file in files {
            guard let info = metadata(file.url), (info.st_mode & S_IFMT) == S_IFREG else { continue }
            let stamp = FileStamp(info)
            let previous = cache[file]
            if let previous, previous.stamp == stamp {
                nextCache[file] = previous
                continue
            }

            do {
                let data = try read(file.url, matching: stamp)
                nextCache[file] = CachedTranscript(
                    stamp: stamp,
                    parsed: TranscriptParser.parseTranscript(data, source: file.source, sessionID: file.sessionID)
                )
                changed = true
            } catch {
                // Retry on the next poll and keep the last complete snapshot of this file in the meantime.
                nextCache[file] = previous
                failures += 1
            }
        }

        changed = changed || cache.count != nextCache.count
        cache = nextCache
        let day = UsageCalendar.shanghai.startOfDay(for: now)
        guard changed || day != previousDay || failures != previousFailures else { return nil }
        previousDay = day
        previousFailures = failures

        let responses = cache.values.flatMap(\.parsed.responses)
        let userInputs = cache.values.flatMap(\.parsed.userInputs)
        let reports = Dictionary(uniqueKeysWithValues: UsageRange.allCases.map { range in
            (
                range,
                UsageReport(
                    responses: responses,
                    userInputs: userInputs,
                    sessionMetadata: sessionMetadata,
                    range: range,
                    now: now
                )
            )
        })
        return UsageSnapshot(reports: reports, fileCount: cache.count, readFailures: failures)
    }

    private func discover() -> ([Transcript], Int) {
        let manager = FileManager.default
        var files: [Transcript] = []
        var failures = 0

        if isDirectory(appRoot) {
            do {
                for session in try manager.contentsOfDirectory(at: appRoot, includingPropertiesForKeys: nil)
                where isDirectory(session) {
                    let generated = session.appending(path: ".system_generated", directoryHint: .isDirectory)
                    guard isDirectory(generated) else { continue }
                    let logs = generated.appending(path: "logs", directoryHint: .isDirectory)
                    guard isDirectory(logs) else { continue }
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

        if isDirectory(cliRoot) {
            if let entries = manager.enumerator(
                at: cliRoot,
                includingPropertiesForKeys: nil,
                errorHandler: { _, _ in
                    failures += 1
                    return true
                }
            ) {
                for case let url as URL in entries where url.lastPathComponent == filename {
                    files.append(
                        Transcript(
                            url: url,
                            source: .cli,
                            sessionID: cliSessionID(for: url)
                        )
                    )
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

    private func isDirectory(_ url: URL) -> Bool {
        guard let info = metadata(url) else { return false }
        return (info.st_mode & S_IFMT) == S_IFDIR
    }

    private func metadata(_ url: URL) -> stat? {
        var info = stat()
        let result = url.withUnsafeFileSystemRepresentation { path in
            path.map { lstat($0, &info) } ?? -1
        }
        return result == 0 ? info : nil
    }

    private func read(_ url: URL, matching stamp: FileStamp) throws -> Data {
        let descriptor = url.withUnsafeFileSystemRepresentation { path in
            path.map { open($0, O_RDONLY | O_NOFOLLOW | O_NONBLOCK) } ?? -1
        }
        guard descriptor >= 0 else { throw CocoaError(.fileReadUnknown) }
        let file = FileHandle(fileDescriptor: descriptor, closeOnDealloc: true)
        defer { try? file.close() }

        var info = stat()
        guard fstat(descriptor, &info) == 0, (info.st_mode & S_IFMT) == S_IFREG, FileStamp(info) == stamp else {
            throw CocoaError(.fileReadUnknown)
        }
        let data = try file.readToEnd() ?? Data()
        guard fstat(descriptor, &info) == 0, FileStamp(info) == stamp else {
            throw CocoaError(.fileReadUnknown)
        }
        return data
    }
}
