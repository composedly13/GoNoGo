/*
 * MQTT output of the bulb node (handoff contract 5): Interaction Trace and status to the hub.
 *
 * Trace goes to gonogo/v1/<device_id>/trace with QoS 1. The newest 256 records are kept until
 * the broker acknowledges them and are sent again in order after a reconnect. Status goes to
 * gonogo/v1/<device_id>/status every 10 s, retained, with a Last Will.
 */

#pragma once

#include <stdbool.h>

#include "trace_format.h"

#ifdef __cplusplus
extern "C" {
#endif

/** Start MQTT and SNTP as soon as the node has an address. The MQTT user name is the device_id. */
void mqtt_out_start(const char *device_id, const char *boot_id);

/** Keep the record for sending. Never blocks; the oldest unsent record is dropped when 256 are waiting. */
void mqtt_out_push(const trace_entry_t *entry);

/** true once SNTP has set the clock. */
bool mqtt_out_time_synced(void);

#ifdef __cplusplus
}
#endif
