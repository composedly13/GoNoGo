/* Counters and states that the status message reports. */

#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/** OnOff commands that arrived over PASE (during commissioning) and were therefore not traced. */
uint32_t app_pase_commands(void);

/** OnOff commands that were not traced because the fabric of their session could not be resolved. */
uint32_t app_source_unresolved(void);

/** Number of fabrics the node is commissioned into. Takes the Matter stack lock. */
uint8_t app_fabric_count(void);

/** Compressed Fabric IDs of those fabrics as a JSON array of 16-digit upper-case hex strings,
 *  e.g. ["3A9F0C21B7D45E10"]. Read from the fabric table, never from a label. Takes the Matter stack lock. */
void app_fabric_ids_json(char *out, size_t size);

/** Wall switch presses since boot, counted after the debounce. Each press queues one LOCAL trace record. */
uint32_t app_button_presses(void);

/** true while the bulb pin reads back at its ON level. Read from the pin, not from the OnOff attribute. */
bool app_output_on(void);

#ifdef __cplusplus
}
#endif
