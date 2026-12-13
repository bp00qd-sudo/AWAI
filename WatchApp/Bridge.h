#ifndef AWAI_BRIDGE_H
#define AWAI_BRIDGE_H
#include <stddef.h>
#include <sys/types.h>
#include <sys/sysctl.h>
#include "awai_core.h"
#include <stdint.h>
#ifdef AWAI_ENGINE
#include "awai_engine.h"
#endif

typedef struct {
    uint64_t available, footprint;
    int64_t pageins, major;
    int32_t footprint_status, events_status, usage_status;
} AWAIStats;

AWAIStats awai_probe_stats(void);
uint64_t awai_memory_test(uint64_t ceiling);
int awai_touch_pass(const char *path, AWAIStats *snapshots, double *elapsed, uint64_t *sum);
int awai_read_feature(const char *name, uint64_t *value, size_t *length, int *err);
uint64_t awai_load_chunk(uint64_t seed);
#endif
