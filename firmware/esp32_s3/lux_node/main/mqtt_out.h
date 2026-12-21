/*
 * MQTT output of the lux node (PR #11 S1, S14): illuminance and status to the hub.
 *
 * Lux goes to gonogo/v1/<device_id>/lux with QoS 0, one lux/1 message per sensor read. A failed
 * read is sent with "value":null and counted in the status message (sensor_ok, sensor_errors).
 * Status goes to gonogo/v1/<device_id>/status every 10 s, retained, with a Last Will.
 * The Matter Light Sensor endpoint is unchanged; this is a second path for the same reading.
 */

#pragma once

#ifdef __cplusplus
extern "C" {
#endif

/** Start MQTT as soon as the node has an address. The MQTT user name is the device_id. */
void mqtt_out_start(void);

/** Hand one reading to MQTT (QoS 0). Does not block; the message is dropped while offline. */
void mqtt_out_publish_lux(double lux);

/** Report a failed read. Goes out as "value":null, never as the previous value. */
void mqtt_out_publish_lux_failed(void);

#ifdef __cplusplus
}
#endif
