#ifndef AWAI_CORE_H
#define AWAI_CORE_H

#if defined(_WIN32) && defined(AWAI_SHARED)
# ifdef AWAI_IMPLEMENTATION
#  define AWAI_API __declspec(dllexport)
# else
#  define AWAI_API __declspec(dllimport)
# endif
#elif defined(__clang__) || defined(__GNUC__)
# define AWAI_API __attribute__((visibility("default")))
#else
# define AWAI_API
#endif

#ifdef __cplusplus
extern "C" {
#endif

/* Inputs and returned JSON are UTF-8, NUL-terminated. Free every non-null
 * result with awai_free. NULL indicates allocation failure. */
AWAI_API char *awai_probe_sqlite(void);
AWAI_API char *awai_solve(const char *mode, const char *input);
AWAI_API char *awai_search(const char *mode, const char *query);
/* Activate a verified SQLite index in read-only mode. Failed replacement
 * preserves the previous index. Close before removing an active file. */
AWAI_API char *awai_open_knowledge(const char *path);
AWAI_API void awai_close_knowledge(void);
AWAI_API char *awai_index_terms(const char *text);
AWAI_API void awai_free(char *result);

#ifdef __cplusplus
}
#endif
#endif
