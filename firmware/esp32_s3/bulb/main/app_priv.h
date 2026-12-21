/*
   This example code is in the Public Domain (or CC0 licensed, at your option.)

   Unless required by applicable law or agreed to in writing, this
   software is distributed on an "AS IS" BASIS, WITHOUT WARRANTIES OR
   CONDITIONS OF ANY KIND, either express or implied.
*/

#pragma once

#include <driver/gpio.h>
#include <esp_err.h>
#include <esp_matter.h>

/** Bulb node pins (common contract A.5). GPIO17/18 are reserved for the nRF54 UART link. */
#define BULB_GPIO GPIO_NUM_4
#define SWITCH_GPIO GPIO_NUM_5

/** Initialize the wall switch
 *
 * Each press toggles OnOff and queues a LOCAL Interaction Trace record.
 * Call after `esp_matter::start()` and `worker_start()`.
 */
void app_button_init();

/** Install the Source Attribution hook
 *
 * Every OnOff command on the light endpoint is queued as an Interaction Trace record with the
 * fabric and the authenticated subject it came from. Commands are always processed normally.
 * Call after `worker_start()`.
 */
void app_source_hook_init();

/** Initialize the bulb driver
 *
 * Drives the bulb pin to its OFF level. Call this first at boot so the bulb does not flash at power-up.
 */
void app_driver_light_init();

/** Driver Update
 *
 * This API should be called to update the driver for the attribute being updated.
 * This is usually called from the common `app_attribute_update_cb()`.
 *
 * @param[in] endpoint_id Endpoint ID of the attribute.
 * @param[in] cluster_id Cluster ID of the attribute.
 * @param[in] attribute_id Attribute ID of the attribute.
 * @param[in] val Pointer to `esp_matter_attr_val_t`. Use appropriate elements as per the value type.
 *
 * @return ESP_OK on success.
 * @return error in case of failure.
 */
esp_err_t app_driver_attribute_update(uint16_t endpoint_id, uint32_t cluster_id, uint32_t attribute_id,
                                      esp_matter_attr_val_t *val);

/** Set defaults for bulb driver
 *
 * Set the bulb pin from the OnOff attribute of the created data model.
 *
 * @param[in] endpoint_id Endpoint ID of the driver.
 *
 * @return ESP_OK on success.
 * @return error in case of failure.
 */
esp_err_t app_driver_light_set_defaults(uint16_t endpoint_id);
