import Darwin
import Foundation
import SQLite3

struct FileStamp: Equatable, Sendable {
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

enum FileSystemProbe {
    static func lstatInfo(_ url: URL) -> stat? {
        var info = stat()
        let result = url.withUnsafeFileSystemRepresentation { path in
            path.map { lstat($0, &info) } ?? -1
        }
        return result == 0 ? info : nil
    }

    static func isDirectory(_ url: URL) -> Bool {
        guard let info = lstatInfo(url) else { return false }
        return (info.st_mode & S_IFMT) == S_IFDIR
    }

    static func regularFileStamp(at url: URL) -> FileStamp? {
        guard let info = lstatInfo(url), (info.st_mode & S_IFMT) == S_IFREG else { return nil }
        return FileStamp(info)
    }
}

struct SessionMetadata: Equatable, Sendable {
    let title: String?
    let parentSessionID: String?
    let agentName: String?
}

struct SessionMetadataReader {
    private struct DatabaseStamp: Equatable {
        let main: FileStamp?
        let wal: FileStamp?
        let shm: FileStamp?
    }

    private struct CachedDatabase {
        let stamp: DatabaseStamp
        let metadata: [String: SessionMetadata]
    }

    private let databases: [(source: UsageSource, url: URL)]
    private var cache: [UsageSource: CachedDatabase] = [:]

    init(geminiRoot: URL = FileManager.default.homeDirectoryForCurrentUser.appending(path: ".gemini")) {
        databases = [
            (.app, geminiRoot.appending(path: "antigravity/conversation_summaries.db")),
            (.cli, geminiRoot.appending(path: "antigravity-cli/conversation_summaries.db")),
        ]
    }

    mutating func refresh() -> (metadata: [SessionKey: SessionMetadata], changed: Bool) {
        var changed = false
        var merged: [SessionKey: SessionMetadata] = [:]

        for entry in databases {
            let parentIsDirectory = FileSystemProbe.isDirectory(entry.url.deletingLastPathComponent())
            let stamp = parentIsDirectory ? databaseStamp(for: entry.url) : DatabaseStamp(main: nil, wal: nil, shm: nil)
            if let previous = cache[entry.source], previous.stamp == stamp {
                for (sessionID, meta) in previous.metadata {
                    merged[SessionKey(source: entry.source, sessionID: sessionID)] = meta
                }
                continue
            }

            let loaded: [String: SessionMetadata]
            if stamp.main != nil {
                guard let fresh = readDatabase(at: entry.url) else {
                    // Keep the previous stamp so transient locks or checkpoints are retried on the next poll.
                    if let previous = cache[entry.source] {
                        for (sessionID, meta) in previous.metadata {
                            merged[SessionKey(source: entry.source, sessionID: sessionID)] = meta
                        }
                    }
                    continue
                }
                loaded = fresh
            } else {
                loaded = [:]
            }

            if (cache[entry.source]?.metadata ?? [:]) != loaded {
                changed = true
            }
            cache[entry.source] = CachedDatabase(stamp: stamp, metadata: loaded)
            for (sessionID, meta) in loaded {
                merged[SessionKey(source: entry.source, sessionID: sessionID)] = meta
            }
        }

        return (merged, changed)
    }

    private func databaseStamp(for url: URL) -> DatabaseStamp {
        let basePath = url.path(percentEncoded: false)
        let walURL = URL(fileURLWithPath: basePath + "-wal")
        let shmURL = URL(fileURLWithPath: basePath + "-shm")
        return DatabaseStamp(
            main: FileSystemProbe.regularFileStamp(at: url),
            wal: FileSystemProbe.regularFileStamp(at: walURL),
            shm: FileSystemProbe.regularFileStamp(at: shmURL)
        )
    }

    private func readDatabase(at url: URL) -> [String: SessionMetadata]? {
        guard FileSystemProbe.regularFileStamp(at: url) != nil else { return nil }
        var db: OpaquePointer?
        let path = url.path(percentEncoded: false)
        guard sqlite3_open_v2(path, &db, SQLITE_OPEN_READONLY | SQLITE_OPEN_NOMUTEX, nil) == SQLITE_OK,
              let db else {
            if let db { sqlite3_close(db) }
            return nil
        }
        defer { sqlite3_close(db) }

        sqlite3_busy_timeout(db, 150)
        sqlite3_exec(db, "PRAGMA query_only = ON;", nil, nil, nil)

        let query = """
            SELECT conversation_id, title, parent_conversation_id, agent_name
            FROM conversation_summaries
            """
        var statement: OpaquePointer?
        guard sqlite3_prepare_v2(db, query, -1, &statement, nil) == SQLITE_OK, let statement else {
            return nil
        }
        defer { sqlite3_finalize(statement) }

        var results: [String: SessionMetadata] = [:]
        var stepResult = sqlite3_step(statement)
        while stepResult == SQLITE_ROW {
            if let id = columnText(statement, index: 0) {
                let meta = SessionMetadata(
                    title: columnText(statement, index: 1),
                    parentSessionID: columnText(statement, index: 2),
                    agentName: columnText(statement, index: 3)
                )
                results[id] = meta
            }
            stepResult = sqlite3_step(statement)
        }
        guard stepResult == SQLITE_DONE else { return nil }
        return results
    }

    private func columnText(_ statement: OpaquePointer, index: Int32) -> String? {
        guard let raw = sqlite3_column_text(statement, index) else { return nil }
        let trimmed = String(cString: raw).trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.isEmpty ? nil : trimmed
    }
}
