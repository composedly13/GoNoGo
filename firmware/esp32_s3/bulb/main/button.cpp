/*
 * Wall switch of the bulb node (LOCAL input).
 *
 * GPIO5, internal pull-up, pressed = LOW. Falling edge + 50 ms debounce, one toggle at the
 * moment of the press. The press does not come through a Matter command, so the LOCAL
 * Interaction Trace record is queued from here.
 */

#include <driver/gpio.h>
#include <esp_attr.h>
#include <esp_err.h>
#include <esp_timer.h>
#include <freertos/FreeRTOS.h>
#include <freertos/task.h>

#include <esp_matter.h>

#include <app_priv.h>
#include <app_stats.h>
#include <worker.h>

using namespace chip::app::Clusters;
using namespace esp_matter;

extern uint16_t light_endpoint_id;

#define SWITCH_DEBOUNCE_MS 50
#define SWITCH_RELEASE_POLL_MS 10

static TaskHandle_t s_switch_task;
static uint32_t s_presses; /* for status.button_presses */

uint32_t app_button_presses(void)
{
    return s_presses;
}

static void IRAM_ATTR switch_isr(void *arg)
{
    BaseType_t woken = pdFALSE;
    vTaskNotifyGiveFromISR(s_switch_task, &woken);
    portYIELD_FROM_ISR(woken);
}

static void switch_toggle()
{
    trace_record_t record = {};
    record.source = TRACE_SOURCE_LOCAL;

    /* Hold the stack lock over read, update and enqueue so a Matter command cannot slip in between. */
    lock::ScopedChipStackLock lock(portMAX_DELAY);

    attribute_t *attribute = attribute::get(light_endpoint_id, OnOff::Id, OnOff::Attributes::OnOff::Id);
    esp_matter_attr_val_t val = esp_matter_invalid(NULL);
    attribute::get_val(attribute, &val);

    record.mono_ms = (uint32_t)(esp_timer_get_time() / 1000);
    record.pre_state = val.val.b;

    /* Updating the attribute reports the new value to the subscribers of every fabric. */
    val.val.b = !val.val.b;
    esp_err_t err = attribute::update(light_endpoint_id, OnOff::Id, OnOff::Attributes::OnOff::Id, &val);

    record.post_state = (err == ESP_OK) ? val.val.b : record.pre_state;
    record.failure = (err == ESP_OK) ? nullptr : esp_err_to_name(err);
    record.command_kind = record.post_state ? TRACE_COMMAND_ON : TRACE_COMMAND_OFF;
    worker_enqueue(&record);
}

static void switch_task(void *arg)
{
    for (;;) {
        ulTaskNotifyTake(pdTRUE, portMAX_DELAY);

        /* Falling edge seen. Still LOW after the debounce time means a real press. */
        vTaskDelay(pdMS_TO_TICKS(SWITCH_DEBOUNCE_MS));
        if (gpio_get_level(SWITCH_GPIO) != 0) {
            continue;
        }
        s_presses++;
        switch_toggle();

        /* One toggle per press: wait until the switch has stayed released for the debounce time. */
        int released_ms = 0;
        while (released_ms < SWITCH_DEBOUNCE_MS) {
            vTaskDelay(pdMS_TO_TICKS(SWITCH_RELEASE_POLL_MS));
            released_ms = gpio_get_level(SWITCH_GPIO) ? released_ms + SWITCH_RELEASE_POLL_MS : 0;
        }
        ulTaskNotifyTake(pdTRUE, 0);
    }
}

void app_button_init()
{
    gpio_config_t config = {};
    config.pin_bit_mask = 1ULL << SWITCH_GPIO;
    config.mode = GPIO_MODE_INPUT;
    config.pull_up_en = GPIO_PULLUP_ENABLE;
    config.pull_down_en = GPIO_PULLDOWN_DISABLE;
    config.intr_type = GPIO_INTR_NEGEDGE;
    gpio_config(&config);

    xTaskCreate(switch_task, "switch", 4096, NULL, 5, &s_switch_task);
    gpio_install_isr_service(0);
    gpio_isr_handler_add(SWITCH_GPIO, switch_isr, NULL);
}
