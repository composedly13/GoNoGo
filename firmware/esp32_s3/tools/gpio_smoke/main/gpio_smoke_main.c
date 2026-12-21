/*
 * Stage 0 wiring check for the Go/No-Go bulb node. No Matter.
 *
 * GPIO4 (bulb drive) toggles every second and prints "LED ON" / "LED OFF".
 * GPIO5 (wall switch, internal pull-up, pressed = LOW) prints one "BUTTON"
 * line per press.
 */

#include <stdbool.h>
#include <stdio.h>

#include "driver/gpio.h"
#include "esp_attr.h"
#include "esp_err.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "sdkconfig.h"

#define BULB_GPIO GPIO_NUM_4
#define SWITCH_GPIO GPIO_NUM_5

#define DEBOUNCE_MS 50
#define RELEASE_POLL_MS 10

#ifdef CONFIG_GONOGO_BULB_ACTIVE_HIGH
#define BULB_ON_LEVEL 1
#else
#define BULB_ON_LEVEL 0
#endif

static TaskHandle_t s_switch_task;

static void bulb_set(bool on)
{
    gpio_set_level(BULB_GPIO, on ? BULB_ON_LEVEL : !BULB_ON_LEVEL);
}

static void bulb_init(void)
{
    /* Latch the OFF level before the pin becomes an output so the bulb does not flash at power-up. */
    bulb_set(false);
    const gpio_config_t cfg = {
        .pin_bit_mask = 1ULL << BULB_GPIO,
        .mode = GPIO_MODE_OUTPUT,
        .pull_up_en = GPIO_PULLUP_DISABLE,
        .pull_down_en = GPIO_PULLDOWN_DISABLE,
        .intr_type = GPIO_INTR_DISABLE,
    };
    ESP_ERROR_CHECK(gpio_config(&cfg));
    bulb_set(false);
}

static void IRAM_ATTR switch_isr(void *arg)
{
    BaseType_t woken = pdFALSE;
    vTaskNotifyGiveFromISR(s_switch_task, &woken);
    portYIELD_FROM_ISR(woken);
}

static void switch_task(void *arg)
{
    for (;;) {
        ulTaskNotifyTake(pdTRUE, portMAX_DELAY);

        /* Falling edge seen. Still LOW after the debounce time means a real press. */
        vTaskDelay(pdMS_TO_TICKS(DEBOUNCE_MS));
        if (gpio_get_level(SWITCH_GPIO) != 0) {
            continue;
        }
        puts("BUTTON");

        /* One line per press: wait until the switch has stayed released for the debounce time. */
        int released_ms = 0;
        while (released_ms < DEBOUNCE_MS) {
            vTaskDelay(pdMS_TO_TICKS(RELEASE_POLL_MS));
            released_ms = gpio_get_level(SWITCH_GPIO) ? released_ms + RELEASE_POLL_MS : 0;
        }
        ulTaskNotifyTake(pdTRUE, 0);
    }
}

static void switch_init(void)
{
    const gpio_config_t cfg = {
        .pin_bit_mask = 1ULL << SWITCH_GPIO,
        .mode = GPIO_MODE_INPUT,
        .pull_up_en = GPIO_PULLUP_ENABLE,
        .pull_down_en = GPIO_PULLDOWN_DISABLE,
        .intr_type = GPIO_INTR_NEGEDGE,
    };
    ESP_ERROR_CHECK(gpio_config(&cfg));

    xTaskCreate(switch_task, "switch", 3072, NULL, 5, &s_switch_task);
    ESP_ERROR_CHECK(gpio_install_isr_service(0));
    ESP_ERROR_CHECK(gpio_isr_handler_add(SWITCH_GPIO, switch_isr, NULL));
}

void app_main(void)
{
    bulb_init();
    switch_init();

    printf("gpio_smoke: bulb=GPIO%d (on level %d), switch=GPIO%d\n", BULB_GPIO, BULB_ON_LEVEL, SWITCH_GPIO);

    bool on = false;
    for (;;) {
        on = !on;
        bulb_set(on);
        puts(on ? "LED ON" : "LED OFF");
        vTaskDelay(pdMS_TO_TICKS(1000));
    }
}
