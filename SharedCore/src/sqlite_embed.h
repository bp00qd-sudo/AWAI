#ifndef AWAI_SQLITE_EMBED_H
#define AWAI_SQLITE_EMBED_H
#ifdef __cplusplus
extern "C" {
#endif
typedef struct {
    int row;
    double score;
} AwaiHit;
const char *awai_db_version(void);
int awai_db_fts5(void);
typedef struct {
    AwaiHit hit;
    char text[2049];
    char chapter[129];
} AwaiCard;
int awai_db_activate(const char *path);
void awai_db_deactivate(void);
int awai_db_query(const char *subject, const char *chapter, const char *match, AwaiCard *output);
/* IDs are 1-based. Returns a hit count, or a negative SQLite error. */
int awai_db_rank(const char *const *docs, int count, const char *match,
                 AwaiHit *out, int limit);
#ifdef __cplusplus
}
#endif
#endif
