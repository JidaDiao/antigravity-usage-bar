import Darwin
import Foundation
import SQLite3

struct SessionMetadata: Equatable, Sendable {
    let title: String?
    let parentSessionID: String?
    let agentName: String?
}

struct SessionMetadataReader {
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

    private struct DatabaseStamp: Equatable {
        let main: FileStamp?
        let wal: FileStamp?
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
            let stamp = databaseStamp(for: entry.url)
            if let previous = cache[entry.source], previous.stamp == stamp {
                for (sessionID, meta) in previous.metadata {
                    merged[SessionKey(source: entry.source, sessionID: sessionID)] = meta
                }
                continue
            }

            let loaded: [String: SessionMetadata]
            if stamp.main != nil {
                loaded = readDatabase(at: entry.url) ?? cache[entry.source]?.metadata ?? [:]
            } else {
                loaded = [:]
            }

            if cache[entry.source]?.metadata != loaded {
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
        let walURL = URL(fileURLWithPath: url.path(percentEncoded: false) + "-wal")
        return DatabaseStamp(
            main: regularFileStamp(at: url),
            wal: regularFileStamp(at: walURL)
        )
    }

    private func regularFileStamp(at url: URL) -> FileStamp? {
        var info = stat()
        let result = url.withUnsafeFileSystemRepresentation { path in
            path.map { lstat($0, &info) } ?? -1
        }
        guard result == 0, (info.st_mode & S_IFMT) == S_IFREG else { return nil }
        return FileStamp(info)
    }

    private func readDatabase(at url: URL) -> [String: SessionMetadata]? {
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
        while sqlite3_step(statement) == SQLITE_ROW {
            guard let id = columnText(statement, index: 0) else { continue }
            let meta = SessionMetadata(
                title: columnText(statement, index: 1),
                parentSessionID: columnText(statement, index: 2),
                agentName: columnText(statement, index: 3)
            )
            results[id] = meta
        }
        return results
    }

    private func columnText(_ statement: OpaquePointer, index: Int32) -> String? {
        guard let raw = sqlite3_column_text(statement, index) else { return nil }
        let trimmed = String(cString: raw).trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.isEmpty ? nil : trimmed
    }
}
