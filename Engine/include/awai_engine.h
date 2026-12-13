#pragma once
#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

// One serial worker owns a model. Returned strings are borrowed until the next call.
typedef struct awai_engine awai_engine;
typedef struct {
    int32_t input_count, generated, cached, processed, threads;
    uint64_t available_min;
    double prefill_ms, eval_ms;
    bool thinking, forced_end, loop_detected;
} awai_metrics;

// kv: 0 = F16, 1 = F16+FA, 2 = Q8_0+FA.
awai_engine * awai_open(const char * path, int32_t capacity, int32_t kv, int32_t threads);
void awai_close(awai_engine * engine);
// Read a verified GGUF LoRA from an open seekable descriptor. Ownership stays
// with the caller. A negative descriptor detaches all adapters and clears KV.
bool awai_set_lora(awai_engine * engine, int32_t fd, float scale);
bool awai_has_lora(const awai_engine * engine);
const char * awai_error(void);
const char * awai_load_log(void);
uint64_t awai_available(void);
// prompt is complete ChatML. resume contains generated token IDs only.
// sampling: 0 greedy, 1 Qwen3 thinking, 2 Qwen3.5 thinking.
bool awai_start(awai_engine * engine, const char * prompt, int32_t max_output,
                int32_t sampling, bool reuse, const int32_t * resume, int32_t count);
// Optional GBNF sampler for a NEW tool request. Never pass user-authored grammars.
bool awai_tool_grammar(awai_engine * engine, const char * subject);
// One microbatch at most. 0 = more, 1 = EOG, 2 = budget exhausted, 3 = repetition loop, -1 = error.
int32_t awai_step(awai_engine * engine, int32_t threads, bool finish_thinking);
awai_metrics awai_stats(const awai_engine * engine);
const int32_t * awai_output(const awai_engine * engine);
const char * awai_answer(const awai_engine * engine);
// Snapshots contain only already processed tokens. Revalidate digest before restoring.
bool awai_save(awai_engine * engine, const char * path);
bool awai_restore(awai_engine * engine, const char * path);
#ifdef __cplusplus
}
#endif
