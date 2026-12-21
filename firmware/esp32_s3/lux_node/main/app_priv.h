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

/** Lux node pins (common contract A.5). BH1750 ADDR is left open, which selects address 0x23. */
#define LUX_SDA_GPIO GPIO_NUM_8
#define LUX_SCL_GPIO GPIO_NUM_9

/** Illuminance Measurement range (common contract A.6) */
#define LUX_MIN_MEASURED_VALUE 1
#define LUX_MAX_MEASURED_VALUE 65534

/** Start the BH1750 sensor task
 *
 * Reads the sensor every 200 ms and updates MeasuredValue of the Illuminance Measurement cluster.
 * Call after `esp_matter::start()`.
 *
 * @param[in] endpoint_id Endpoint ID of the light sensor.
 */
void app_sensor_start(uint16_t endpoint_id);
