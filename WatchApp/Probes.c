#include <stddef.h>
#include "Bridge.h"
#include <os/proc.h>
#include <mach/mach.h>
#include <sys/mman.h>
#include <sys/resource.h>
#include <sys/sysctl.h>
#include <sys/stat.h>
#include <fcntl.h>
#include <unistd.h>
#include <stdlib.h>
#include <stdint.h>
#include <time.h>
#include <errno.h>

AWAIStats awai_probe_stats(void) {
    AWAIStats output = {0};
    output.available = os_proc_available_memory();
    task_vm_info_data_t vm = {0};
    mach_msg_type_number_t count = TASK_VM_INFO_COUNT;
    output.footprint_status = task_info(mach_task_self(), TASK_VM_INFO, (task_info_t)&vm, &count);
    if (!output.footprint_status) output.footprint = vm.phys_footprint;
    task_events_info_data_t events = {0};
    count = TASK_EVENTS_INFO_COUNT;
    output.events_status = task_info(mach_task_self(), TASK_EVENTS_INFO, (task_info_t)&events, &count);
    output.pageins = output.events_status ? -1 : events.pageins;
    struct rusage usage = {0};
    output.usage_status = getrusage(RUSAGE_SELF, &usage);
    output.major = output.usage_status ? -1 : usage.ru_majflt;
    return output;
}

int awai_read_feature(const char *name, uint64_t *value, size_t *length, int *err) {
    *value = 0;
    *length = sizeof(*value);
    int status = sysctlbyname(name, value, length, NULL, 0);
    *err = status == 0 ? 0 : errno;
    return status;
}

// Probe only a bounded allocation. The OS may adjust the process budget at any time.
uint64_t awai_memory_test(uint64_t ceiling) {
    void *tiles[16] = {0};
    uint64_t count = 0, bytes = 1024*1024;
    uint64_t stride = (uint64_t)getpagesize();
    while (count < 16 && os_proc_available_memory() > ceiling + 2*bytes) {
        volatile unsigned char *p = malloc(bytes);
        if (!p) break;
        tiles[count++] = (void *)p;
        for (uint64_t j=0; j<bytes; j+=stride) p[j] = (unsigned char)(j+1);
    }
    for (uint64_t i=0; i<count; i++) free(tiles[i]);
    return count*bytes;
}

int awai_touch_pass(const char *path, AWAIStats *snapshots, double *elapsed, uint64_t *sum) {
    int fd = open(path, O_RDONLY);
    if (fd < 0) return errno;
    struct stat st;
    if (fstat(fd, &st) || st.st_size != 50000000) { close(fd); return EINVAL; }
    const size_t length = (size_t)st.st_size, stride = (size_t)getpagesize();
    void *raw = mmap(NULL, length, PROT_READ, MAP_PRIVATE, fd, 0);
    int err = errno;
    close(fd);
    if (raw == MAP_FAILED) return err;
    volatile const uint8_t *p = raw;
    int rc = 0;
    for (int pass=0; pass<2; pass++) {
        snapshots[pass*2] = awai_probe_stats();
        uint64_t start = clock_gettime_nsec_np(CLOCK_UPTIME_RAW);
        for (size_t i=0; i<length; i+=stride) {
            if (i % (1024*1024) == 0 && os_proc_available_memory() < 64*1024*1024) {
                rc = ENOMEM;
                break;
            }
            sum[pass] += p[i];
        }
        elapsed[pass] = (clock_gettime_nsec_np(CLOCK_UPTIME_RAW) - start) / 1e9;
        snapshots[pass*2+1] = awai_probe_stats();
        if (rc) break;
    }
    munmap(raw, length);
    return rc;
}

uint64_t awai_load_chunk(uint64_t x) {
    for (int i=0; i<100000; i++) {
        x ^= x << 13; x ^= x >> 7; x ^= x << 17;
    }
    return x;
}
