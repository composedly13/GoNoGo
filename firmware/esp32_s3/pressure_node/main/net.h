/* Wi-Fi, SNTP and MQTT of the pressure node (common contract A.4, A.7). */

#pragma once

#include <stdbool.h>

/** Start Wi-Fi with the settings of secrets.local.h. MQTT and SNTP start once the node has an address.
 *
 * The status message goes out every 10 s (QoS 1, retained) and the broker keeps a Last Will.
 */
void net_start(const char *device_id);

/** Hand one pressure/1 message to MQTT (QoS 0). Does not block; the message is dropped while offline. */
void net_publish_pressure(const char *json);

/** Record the result of one sensor read for the status message (sensor_ok, sensor_errors). */
void net_sensor_result(bool ok);

/** Name of this boot, the same value as boot_id in the status message. Valid after net_start(). */
const char *net_boot_id(void);
