/*
 * BH1750 illuminance sensor of the lux node.
 *
 * I2C at 100 kHz, address 0x23, continuous high resolution mode. One reading every 200 ms.
 * MeasuredValue follows the Matter encoding (common contract A.6):
 *   lux >= 1  ->  round(10000 * log10(lux) + 1), at most 65534
 *   lux <  1  ->  0
 * The attribute is updated when it moved by 100 or more since the last update, or crossed
 * between zero and non-zero. With a 200 ms period that is at most five updates per second.
 *
 * The same reading also goes to MQTT in plain lux every 200 ms (PR #11 S1), see mqtt_out.h.
 * A failed read sets MeasuredValue to null and sends "value":null on MQTT.
 */

#include <math.h>
#include <stdlib.h>

#include <driver/i2c_master.h>
#include <esp_err.h>
#include <esp_log.h>
#include <freertos/FreeRTOS.h>
#include <freertos/task.h>

#include <esp_matter.h>

#include <app_priv.h>
#include <mqtt_out.h>

using namespace chip::app::Clusters;
using namespace esp_matter;

static const char *TAG = "app_sensor";

#define BH1750_ADDRESS 0x23
#define BH1750_POWER_ON 0x01
#define BH1750_CONTINUOUS_HIGH_RES_MODE 0x10
#define BH1750_FIRST_MEASUREMENT_MS 180

#define I2C_SPEED_HZ 100000
#define I2C_TIMEOUT_MS 50
#define I2C_PROBE_TIMEOUT_MS 10

#define SAMPLE_PERIOD_MS 200
#define UPDATE_MIN_DELTA 100
#define SAMPLES_PER_LOG 5

static i2c_master_bus_handle_t s_bus;
static i2c_master_dev_handle_t s_bh1750;
static uint16_t s_endpoint_id;

/* A powered BH1750 module pulls SDA and SCL up through its own resistors. With only the weak
 * internal pull-down switched on, a line that still reads high reaches such a module. */
static bool line_reaches_powered_module(gpio_num_t pin)
{
    gpio_set_pull_mode(pin, GPIO_PULLDOWN_ONLY);
    vTaskDelay(pdMS_TO_TICKS(2));
    bool high = gpio_get_level(pin) != 0;
    gpio_set_pull_mode(pin, GPIO_PULLUP_ONLY);
    vTaskDelay(pdMS_TO_TICKS(2));
    return high;
}

/* Wiring check: line levels, then which addresses answer. 0x5c instead of 0x23 means ADDR reads high. */
static void i2c_scan()
{
    bool sda_module = line_reaches_powered_module(LUX_SDA_GPIO);
    bool scl_module = line_reaches_powered_module(LUX_SCL_GPIO);
    ESP_LOGW(TAG, "I2C lines: SDA GPIO%d %s, SCL GPIO%d %s", LUX_SDA_GPIO,
             sda_module ? "pulled up by a powered module" : "NOT pulled up by a module", LUX_SCL_GPIO,
             scl_module ? "pulled up by a powered module" : "NOT pulled up by a module");

    /* Both lines idle high on a healthy bus. A line held low makes every probe time out. */
    int sda = gpio_get_level(LUX_SDA_GPIO);
    int scl = gpio_get_level(LUX_SCL_GPIO);
    if (!sda || !scl) {
        ESP_LOGW(TAG, "I2C bus is held low (SDA GPIO%d=%d, SCL GPIO%d=%d): sensor without power or a wire on the wrong pin",
                 LUX_SDA_GPIO, sda, LUX_SCL_GPIO, scl);
        return;
    }

    char found[80] = "";
    size_t used = 0;
    for (uint16_t address = 0x08; address <= 0x77 && used + 6 < sizeof(found); address++) {
        if (i2c_master_probe(s_bus, address, I2C_PROBE_TIMEOUT_MS) == ESP_OK) {
            used += snprintf(found + used, sizeof(found) - used, " 0x%02x", address);
        }
    }
    if (used == 0) {
        ESP_LOGW(TAG, "I2C scan (SDA GPIO%d, SCL GPIO%d): nothing answers", LUX_SDA_GPIO, LUX_SCL_GPIO);
    } else {
        ESP_LOGW(TAG, "I2C scan (SDA GPIO%d, SCL GPIO%d): answers at%s", LUX_SDA_GPIO, LUX_SCL_GPIO, found);
    }
}

static uint16_t lux_to_measured_value(double lux)
{
    if (lux < 1.0) {
        return 0;
    }
    long value = lround(10000.0 * log10(lux) + 1.0);
    return value > LUX_MAX_MEASURED_VALUE ? LUX_MAX_MEASURED_VALUE : (uint16_t)value;
}

static esp_err_t bh1750_configure()
{
    const uint8_t power_on = BH1750_POWER_ON;
    esp_err_t err = i2c_master_transmit(s_bh1750, &power_on, 1, I2C_TIMEOUT_MS);
    if (err != ESP_OK) {
        return err;
    }
    const uint8_t mode = BH1750_CONTINUOUS_HIGH_RES_MODE;
    return i2c_master_transmit(s_bh1750, &mode, 1, I2C_TIMEOUT_MS);
}

static void sensor_task(void *arg)
{
    bool configured = false;
    bool updated = false;
    uint16_t last_value = 0;
    uint32_t samples = 0;
    uint32_t failures = 0;
    TickType_t wake = xTaskGetTickCount();

    for (;;) {
        vTaskDelayUntil(&wake, pdMS_TO_TICKS(SAMPLE_PERIOD_MS));

        uint8_t data[2];
        esp_err_t err = ESP_OK;
        if (!configured) {
            err = bh1750_configure();
            if (err == ESP_OK) {
                configured = true;
                vTaskDelay(pdMS_TO_TICKS(BH1750_FIRST_MEASUREMENT_MS));
            }
        }
        if (err == ESP_OK) {
            err = i2c_master_receive(s_bh1750, data, sizeof(data), I2C_TIMEOUT_MS);
        }
        if (err != ESP_OK) {
            /* Sensor missing or unplugged: say so every 5 s and set it up again when it answers. */
            configured = false;
            mqtt_out_publish_lux_failed();
            if (updated) {
                /* Matter as well: the last reading is not kept, MeasuredValue goes back to null (unknown).
                 * Clearing `updated` makes the next good reading go out whatever its distance from the old one. */
                esp_matter_attr_val_t val = esp_matter_nullable_uint16(nullable<uint16_t>());
                attribute::update(s_endpoint_id, IlluminanceMeasurement::Id,
                                  IlluminanceMeasurement::Attributes::MeasuredValue::Id, &val);
                updated = false;
            }
            if (failures++ % 25 == 0) {
                ESP_LOGW(TAG, "BH1750 at 0x%02x does not answer: %s", BH1750_ADDRESS, esp_err_to_name(err));
                i2c_scan();
                wake = xTaskGetTickCount();
            }
            continue;
        }
        failures = 0;

        double lux = ((data[0] << 8) | data[1]) / 1.2;
        uint16_t value = lux_to_measured_value(lux);

        /* Every reading goes to MQTT in lux; Matter gets the encoded value below. */
        mqtt_out_publish_lux(lux);

        if (!updated || abs((int)value - (int)last_value) >= UPDATE_MIN_DELTA || (value == 0) != (last_value == 0)) {
            esp_matter_attr_val_t val = esp_matter_nullable_uint16(nullable<uint16_t>(value));
            attribute::update(s_endpoint_id, IlluminanceMeasurement::Id,
                              IlluminanceMeasurement::Attributes::MeasuredValue::Id, &val);
            updated = true;
            last_value = value;
        }

        if (++samples % SAMPLES_PER_LOG == 0) {
            ESP_LOGI(TAG, "lux=%.1f measured_value=%u reported=%u", lux, value, last_value);
        }
    }
}

void app_sensor_start(uint16_t endpoint_id)
{
    s_endpoint_id = endpoint_id;

    i2c_master_bus_config_t bus_config = {};
    bus_config.i2c_port = I2C_NUM_0;
    bus_config.sda_io_num = LUX_SDA_GPIO;
    bus_config.scl_io_num = LUX_SCL_GPIO;
    bus_config.clk_source = I2C_CLK_SRC_DEFAULT;
    bus_config.glitch_ignore_cnt = 7;
    bus_config.flags.enable_internal_pullup = true;

    ESP_ERROR_CHECK(i2c_new_master_bus(&bus_config, &s_bus));

    i2c_device_config_t device_config = {};
    device_config.dev_addr_length = I2C_ADDR_BIT_LEN_7;
    device_config.device_address = BH1750_ADDRESS;
    device_config.scl_speed_hz = I2C_SPEED_HZ;
    ESP_ERROR_CHECK(i2c_master_bus_add_device(s_bus, &device_config, &s_bh1750));

    xTaskCreate(sensor_task, "sensor", 4096, NULL, 5, NULL);
}
