/*
   This example code is in the Public Domain (or CC0 licensed, at your option.)

   Unless required by applicable law or agreed to in writing, this
   software is distributed on an "AS IS" BASIS, WITHOUT WARRANTIES OR
   CONDITIONS OF ANY KIND, either express or implied.
*/

#include <driver/gpio.h>
#include <sdkconfig.h>

#include <esp_matter.h>
#include <app_priv.h>
#include <app_stats.h>

using namespace chip::app::Clusters;
using namespace esp_matter;

extern uint16_t light_endpoint_id;

#ifdef CONFIG_GONOGO_BULB_ACTIVE_HIGH
#define BULB_ON_LEVEL 1
#else
#define BULB_ON_LEVEL 0
#endif

static void app_driver_light_set_power(bool on)
{
    gpio_set_level(BULB_GPIO, on ? BULB_ON_LEVEL : !BULB_ON_LEVEL);
}

bool app_output_on(void)
{
    return gpio_get_level(BULB_GPIO) == BULB_ON_LEVEL;
}

esp_err_t app_driver_attribute_update(uint16_t endpoint_id, uint32_t cluster_id, uint32_t attribute_id,
                                      esp_matter_attr_val_t *val)
{
    if (endpoint_id == light_endpoint_id && cluster_id == OnOff::Id &&
        attribute_id == OnOff::Attributes::OnOff::Id) {
        app_driver_light_set_power(val->val.b);
    }
    return ESP_OK;
}

esp_err_t app_driver_light_set_defaults(uint16_t endpoint_id)
{
    esp_matter_attr_val_t val = esp_matter_invalid(NULL);

    /* Setting power */
    attribute_t *attribute = attribute::get(endpoint_id, OnOff::Id, OnOff::Attributes::OnOff::Id);
    esp_err_t err = attribute::get_val(attribute, &val);
    if (err == ESP_OK) {
        app_driver_light_set_power(val.val.b);
    }
    return err;
}

void app_driver_light_init()
{
    /* Latch the OFF level before the pin becomes an output. */
    app_driver_light_set_power(false);

    gpio_config_t config = {};
    config.pin_bit_mask = 1ULL << BULB_GPIO;
    /* The input stays enabled so that the status message can read the real pin level back. */
    config.mode = GPIO_MODE_INPUT_OUTPUT;
    config.pull_up_en = GPIO_PULLUP_DISABLE;
    config.pull_down_en = GPIO_PULLDOWN_DISABLE;
    config.intr_type = GPIO_INTR_DISABLE;
    gpio_config(&config);

    app_driver_light_set_power(false);
}
