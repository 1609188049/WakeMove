import Foundation
import SQLite3

struct HistoryItem: Identifiable {
    let id: String
    let date: Date
    let event: String
    let reps: Int
}

final class History {
    private var database: OpaquePointer?
    let file: URL

    init(file: URL) throws {
        self.file = file
        try FileManager.default.createDirectory(at: file.deletingLastPathComponent(),
                                                withIntermediateDirectories: true)
        var opened: OpaquePointer?
        let result = sqlite3_open(file.path, &opened)
        guard result == SQLITE_OK, let opened else {
            sqlite3_close(opened)
            throw HistoryFailure.database
        }
        let created = sqlite3_exec(opened, """
            CREATE TABLE IF NOT EXISTS events(
              id INTEGER PRIMARY KEY,
              run_id TEXT NOT NULL,
              at REAL NOT NULL,
              event TEXT NOT NULL,
              reps INTEGER NOT NULL
            )
            """, nil, nil, nil)
        guard created == SQLITE_OK else {
            sqlite3_close(opened)
            throw HistoryFailure.database
        }
        database = opened
    }

    func add(run: UUID, event: String, reps: Int, at date: Date = .now) throws {
        var query: OpaquePointer?
        guard sqlite3_prepare_v2(database,
            "INSERT INTO events(run_id, at, event, reps) VALUES (?, ?, ?, ?)",
            -1, &query, nil) == SQLITE_OK else { throw HistoryFailure.database }
        defer { sqlite3_finalize(query) }
        let copy = unsafeBitCast(-1, to: sqlite3_destructor_type.self)
        sqlite3_bind_text(query, 1, run.uuidString, -1, copy)
        sqlite3_bind_double(query, 2, date.timeIntervalSince1970)
        sqlite3_bind_text(query, 3, event, -1, copy)
        sqlite3_bind_int(query, 4, Int32(reps))
        guard sqlite3_step(query) == SQLITE_DONE else { throw HistoryFailure.database }
    }

    func recent() -> [HistoryItem] {
        var query: OpaquePointer?
        guard sqlite3_prepare_v2(database,
            """
            SELECT run_id, at, event, reps FROM events
            WHERE event IN ('Completed','Manually stopped','Connection lost','Interrupted')
            ORDER BY id DESC LIMIT 5
            """, -1, &query, nil) == SQLITE_OK else { return [] }
        defer { sqlite3_finalize(query) }
        var items: [HistoryItem] = []
        while sqlite3_step(query) == SQLITE_ROW {
            guard let id = sqlite3_column_text(query, 0), let event = sqlite3_column_text(query, 2) else { continue }
            items.append(HistoryItem(id: String(cString: id),
                                     date: Date(timeIntervalSince1970: sqlite3_column_double(query, 1)),
                                     event: String(cString: event), reps: Int(sqlite3_column_int(query, 3))))
        }
        return items
    }

    deinit { sqlite3_close(database) }
}

private enum HistoryFailure: Error { case database }
