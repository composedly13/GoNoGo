/*
 * Interaction Trace worker for the bulb node.
 *
 * Producers (the wall switch and the Matter command hook) only put a record on the queue.
 * One task numbers the records, prints each as "TRACE {json}" (the USB copy) and hands it to
 * mqtt_out, so records come out in queue order. The node records; it does not decide.
 */

#pragma once

#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef enum {
    TRACE_SOURCE_CASE,
    TRACE_SOURCE_GROUP,
    TRACE_SOURCE_LOCAL,
} trace_source_t;

typedef enum {
    TRACE_COMMAND_ON,
    TRACE_COMMAND_OFF,
    TRACE_COMMAND_TOGGLE,
} trace_command_t;

typedef struct {
    trace_source_t source;
    trace_command_t command_kind; /* LOCAL: the resulting direction */
    const char *matter_command;   /* static string, NULL for LOCAL */
    uint32_t mono_ms;             /* ms since boot */
    bool pre_state;
    bool post_state;
    const char *failure;          /* NULL on success, else a static status name */

    /* CASE and GROUP only */
    uint8_t fabric_index;
    uint64_t compressed_fabric_id;
    uint64_t subject;             /* CASE: peer node id, GROUP: group id */
} trace_record_t;

void worker_start(void);

/** Put a record on the worker queue without blocking.
 *
 * @return false when the queue is full. The record is then counted as dropped.
 */
bool worker_enqueue(const trace_record_t *record);

/** seq of the newest record, 0 before the first one. */
uint32_t worker_last_seq(void);

/** Records lost because the worker queue was full. */
uint32_t worker_queue_dropped(void);

#ifdef __cplusplus
}
#endif
