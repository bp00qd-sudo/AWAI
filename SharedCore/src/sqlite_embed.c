/* No sqlite3.h or prefix header in this translation unit. Use an ordinary
 * C build, never SQLite's private test, debug or I/O tracing options. */
#if defined(SQLITE_DEBUG) || defined(SQLITE_TEST) || defined(SQLITE_ENABLE_IOTRACE)
#error SQLite debug, test and I/O tracing macros conflict with internal linkage
#endif
#define SQLITE_API static
#define SQLITE_ENABLE_FTS5 1
#define SQLITE_OMIT_LOAD_EXTENSION 1
#define SQLITE_TEMP_STORE 3
#define SQLITE_THREADSAFE 1
#define SQLITE_DQS 0
#if defined(__APPLE__)
/* Only in-memory FTS indexes are used here. Disable macOS network-filesystem
 * locking and its host-identity dependency on Apple embedded targets. */
#define SQLITE_ENABLE_LOCKING_STYLE 0
#define HAVE_GETHOSTUUID 0
#endif
#if defined(__clang__)
#pragma clang diagnostic push
#pragma clang diagnostic ignored "-Wunused-function"
#endif
#include "sqlite3.c"
#if defined(__clang__)
#pragma clang diagnostic pop
#endif
#include "sqlite_embed.h"

const char *awai_db_version(void) { return sqlite3_libversion(); }
int awai_db_fts5(void) { return sqlite3_compileoption_used("ENABLE_FTS5"); }

int awai_db_rank(const char *const *docs, int count, const char *match,
                 AwaiHit *out, int limit) {
    sqlite3 *db = NULL;
    sqlite3_stmt *stmt = NULL;
    int n = 0;
    int rc = sqlite3_open_v2(":memory:", &db, SQLITE_OPEN_READWRITE |
        SQLITE_OPEN_CREATE | SQLITE_OPEN_NOMUTEX, NULL);
    if (rc != SQLITE_OK) goto done;
    rc = sqlite3_exec(db, "CREATE VIRTUAL TABLE docs USING fts5(text, tokenize='unicode61')",
                      NULL, NULL, NULL);
    if (rc != SQLITE_OK) goto done;
    rc = sqlite3_prepare_v2(db, "INSERT INTO docs(text) VALUES (?)", -1, &stmt, NULL);
    if (rc != SQLITE_OK) goto done;
    for (int i = 0; i < count; ++i) {
        rc = sqlite3_bind_text(stmt, 1, docs[i], -1, SQLITE_STATIC);
        if (rc != SQLITE_OK) goto done;
        rc = sqlite3_step(stmt);
        if (rc != SQLITE_DONE) goto done;
        rc = sqlite3_reset(stmt);
        if (rc != SQLITE_OK) goto done;
    }
    sqlite3_finalize(stmt);
    stmt = NULL;
    rc = sqlite3_prepare_v2(db, "SELECT rowid,bm25(docs) FROM docs WHERE docs MATCH ? "
                               "ORDER BY 2,rowid LIMIT ?", -1, &stmt, NULL);
    if (rc != SQLITE_OK) goto done;
    rc = sqlite3_bind_text(stmt, 1, match, -1, SQLITE_STATIC);
    if (rc != SQLITE_OK) goto done;
    rc = sqlite3_bind_int(stmt, 2, limit);
    if (rc != SQLITE_OK) goto done;
    while ((rc = sqlite3_step(stmt)) == SQLITE_ROW) {
        out[n].row = sqlite3_column_int(stmt, 0);
        out[n++].score = sqlite3_column_double(stmt, 1);
    }
    if (rc == SQLITE_DONE) rc = SQLITE_OK;
done:
    sqlite3_finalize(stmt);
    sqlite3_close(db);
    return rc == SQLITE_OK ? n : -rc;
}
