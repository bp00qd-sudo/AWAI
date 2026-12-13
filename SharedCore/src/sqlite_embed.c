/* No sqlite3.h or prefix header in this translation unit. Use an ordinary
 * C build, never SQLite's private test, debug or I/O tracing options. */
#if defined(SQLITE_DEBUG) || defined(SQLITE_TEST) || defined(SQLITE_ENABLE_IOTRACE)
#error SQLite debug, test and I/O tracing macros conflict with internal linkage
#endif
#define SQLITE_API static
#define SQLITE_ENABLE_FTS5 1
#define SQLITE_OMIT_LOAD_EXTENSION 1
#define SQLITE_TEMP_STORE 2
#define SQLITE_THREADSAFE 1
#define SQLITE_DQS 0
#if defined(__APPLE__)
/* Local read-only databases and in-memory FTS indexes do not need macOS
 * network-filesystem locking or its host-identity dependency. */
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

/* The C++ layer serializes access, including replacement and close. */
static sqlite3 *knowledge = NULL;
static int knowledge_version = 0;

void awai_db_deactivate(void) {
    sqlite3_close(knowledge);
    knowledge = NULL;
    knowledge_version = 0;
}

static int kb_scalar(sqlite3 *db, const char *sql) {
    sqlite3_stmt *q = NULL;
    int value = -1;
    if (sqlite3_prepare_v2(db, sql, -1, &q, NULL) == SQLITE_OK &&
        sqlite3_step(q) == SQLITE_ROW) value = sqlite3_column_int(q, 0);
    sqlite3_finalize(q);
    return value;
}

int awai_db_activate(const char *path) {
    sqlite3 *db = NULL;
    int count, version;
    if (sqlite3_open_v2(path, &db, SQLITE_OPEN_READONLY | SQLITE_OPEN_NOMUTEX,
                        NULL) != SQLITE_OK) goto fail;
    sqlite3_db_config(db, SQLITE_DBCONFIG_DEFENSIVE, 1, NULL);
    sqlite3_db_config(db, SQLITE_DBCONFIG_TRUSTED_SCHEMA, 0, NULL);
    sqlite3_limit(db, SQLITE_LIMIT_LENGTH, 1024*1024);
    if (sqlite3_exec(db, "PRAGMA query_only=ON; PRAGMA cache_size=-1024; PRAGMA mmap_size=0;",
                     NULL, NULL, NULL) != SQLITE_OK ||
        sqlite3_db_readonly(db, "main") != 1 ||
        kb_scalar(db, "PRAGMA application_id") != 0x41574149)
        goto fail;
    version = kb_scalar(db, "PRAGMA user_version");
    if ((version != 1 && version != 2) ||
        kb_scalar(db, "SELECT count(*) FROM cards WHERE cards MATCH '数学'") < 0)
        goto fail;
    if (version == 2 && kb_scalar(db, "SELECT count(chapter) FROM cards WHERE rowid=0") < 0)
        goto fail;
    count = kb_scalar(db, "SELECT count(*) FROM cards_content");
    if (count <= 0) goto fail;
    awai_db_deactivate();
    knowledge = db;
    knowledge_version = version;
    return count;
fail:
    sqlite3_close(db);
    return -1;
}

int awai_db_query(const char *subject, const char *chapter, const char *match, AwaiCard *output) {
    if (!knowledge) return 0;
    const char *chap = chapter ? chapter : "";
    if (knowledge_version == 1 && *chap) return 0;
    sqlite3_stmt *q = NULL;
    int n=0;
    const char *sql = knowledge_version == 2
        ? "SELECT rowid, bm25(cards), body, chapter FROM cards WHERE cards MATCH ?1 "
          "AND (?2='general' OR subject=?2) AND (?3='' OR chapter=?3) ORDER BY 2,rowid LIMIT 3"
        : "SELECT rowid, bm25(cards), body FROM cards WHERE cards MATCH ?1 "
          "AND (?2='general' OR subject=?2) ORDER BY 2,rowid LIMIT 3";
    int rc=sqlite3_prepare_v2(knowledge, sql, -1, &q, NULL);
    if (rc!=SQLITE_OK || sqlite3_bind_text(q,1,match,-1,SQLITE_STATIC)!=SQLITE_OK ||
        sqlite3_bind_text(q,2,subject,-1,SQLITE_STATIC)!=SQLITE_OK ||
        (knowledge_version == 2 && sqlite3_bind_text(q,3,chap,-1,SQLITE_STATIC)!=SQLITE_OK)) goto fail;
    while ((rc=sqlite3_step(q))==SQLITE_ROW && n<3) {
        const unsigned char *body=sqlite3_column_text(q,2);
        int len=sqlite3_column_bytes(q,2);
        if (!body || len<1 || len>2048 || memchr(body,0,len)) goto fail;
        output[n].hit.row=sqlite3_column_int(q,0);
        output[n].hit.score=sqlite3_column_double(q,1);
        memcpy(output[n].text,body,len);
        output[n].text[len]=0;
        output[n].chapter[0]=0;
        if (knowledge_version == 2) {
            const unsigned char *ch=sqlite3_column_text(q,3);
            int clen=sqlite3_column_bytes(q,3);
            if (ch && clen>0 && clen<=128 && !memchr(ch,0,clen)) {
                memcpy(output[n].chapter,ch,clen);
                output[n].chapter[clen]=0;
            }
        }
        ++n;
    }
    if (rc!=SQLITE_DONE) goto fail;
    sqlite3_finalize(q);
    return n;
fail:
    sqlite3_finalize(q);
    return -1;
}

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
