/* trace/1 JSON of one Interaction Trace record (handoff contract 5.2). Plain C, no ESP-IDF. */

#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "worker.h"

#ifdef __cplusplus
extern "C" {
#endif

#define TRACE_JSON_SIZE 768

/* One record as it is numbered and sent. The USB line and every MQTT (re)send are written from this. */
typedef struct {
    trace_record_t record;
    uint32_t seq;     /* from 1 on every boot */
    double delta_t;   /* seconds since the previous record of any source, 0 for the first */
    int64_t unix_ms;  /* UTC wall clock of the record; counts from 1970 until the clock is set */
    bool time_synced; /* false until SNTP has set the clock */
} trace_entry_t;

/** Write the record as one JSON object, field names and order as in the contract. */
void trace_format(char *out, size_t size, const char *device_id, const char *boot_id, const trace_entry_t *entry);

#ifdef __cplusplus
}
#endif
