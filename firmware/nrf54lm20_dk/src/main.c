#include <zephyr/kernel.h>
#include <zephyr/drivers/gpio.h>
#include <zephyr/drivers/uart.h>
#include <zephyr/logging/log.h>
#include <zephyr/sys/atomic.h>
#include <zephyr/sys_clock.h>
#include <zephyr/sys/ring_buffer.h>
#include "base_core.h"
#include "link_core.h"
#include "n5_axon.h"

LOG_MODULE_REGISTER(nordic_link, LOG_LEVEL_INF);

static const struct device *const link_uart = DEVICE_DT_GET(DT_ALIAS(gng_uart));
static const struct gpio_dt_spec leds[] = {
    GPIO_DT_SPEC_GET(DT_ALIAS(led0), gpios),
    GPIO_DT_SPEC_GET(DT_ALIAS(led1), gpios),
    GPIO_DT_SPEC_GET(DT_ALIAS(led2), gpios),
    GPIO_DT_SPEC_GET(DT_ALIAS(led3), gpios),
};
static const struct gpio_dt_spec button = GPIO_DT_SPEC_GET(DT_ALIAS(sw0), gpios);
RING_BUF_DECLARE(rx_bytes, 512);
static atomic_t rx_overflow;
static struct base_app app;
static struct link_app protocol;
static int64_t activity_until;

static bool infer_n5_model(uint8_t selection, const uint8_t features[68],
                           uint8_t *engine, uint8_t *p_q, uint32_t *infer_us,
                           void *context)
{
    ARG_UNUSED(context);
    if (selection != 2) {
        return false;
    }
    uint32_t start_cycles = k_cycle_get_32();
    int result = n5_axon_predict(features, p_q);
    uint32_t elapsed_cycles = k_cycle_get_32() - start_cycles;
    uint64_t elapsed_us = k_cyc_to_us_floor64(elapsed_cycles);
    if (result != 0 || elapsed_us > UINT32_MAX) {
        return false;
    }
    *engine = 2; /* LiteRT model compiled for Axon NPU; contract engine id. */
    *infer_us = (uint32_t)elapsed_us;
    return true;
}

static void uart_rx(const struct device *dev, void *context)
{
    ARG_UNUSED(context);
    if (uart_irq_update(dev) <= 0) { return; }
    if (uart_err_check(dev) > 0) { atomic_set(&rx_overflow, 1); }
    while (uart_irq_rx_ready(dev)) {
        uint8_t data[32];
        int count = uart_fifo_read(dev, data, sizeof(data));
        if (count <= 0) { break; }
        if (ring_buf_put(&rx_bytes, data, (uint32_t)count) != (uint32_t)count) {
            atomic_set(&rx_overflow, 1);
        }
    }
}

static void send_reply(const uint8_t *reply, size_t length, void *context)
{
    ARG_UNUSED(context);
    for (size_t i = 0; i < length; i++) { uart_poll_out(link_uart, reply[i]); }
    activity_until = k_uptime_get() + 100;
}

static int init_hardware(void)
{
    for (size_t i = 0; i < ARRAY_SIZE(leds); i++) {
        if (!gpio_is_ready_dt(&leds[i]) ||
            gpio_pin_configure_dt(&leds[i], GPIO_OUTPUT_INACTIVE) < 0) {
            LOG_ERR("LED initialization failed at %u", (unsigned)i);
            return -ENODEV;
        }
    }
    if (!gpio_is_ready_dt(&button) || gpio_pin_configure_dt(&button, GPIO_INPUT) < 0) {
        LOG_ERR("BUTTON 0 initialization failed");
        return -ENODEV;
    }
    if (!device_is_ready(link_uart)) {
        LOG_ERR("Application UART not ready");
        return -ENODEV;
    }
    int result = uart_irq_callback_user_data_set(link_uart, uart_rx, NULL);
    if (result < 0) { return result; }
    uart_irq_rx_enable(link_uart);
    return 0;
}

int main(void)
{
    int result;
    base_init(&app);
    link_init(&protocol);
    link_set_model_callback(&protocol, infer_n5_model, NULL);
    result = n5_axon_init();
    if (result < 0) {
        LOG_ERR("Axon model initialization failed: %d", result);
        if (gpio_is_ready_dt(&leds[3])) { gpio_pin_set_dt(&leds[3], 1); }
        return result;
    }
    link_set_model_info(&protocol, LINK_MODEL_AXON, 0, N5_AXON_MODEL_ID);
    result = init_hardware();
    if (result < 0) {
        LOG_ERR("Initialization failed: %d", result);
        if (gpio_is_ready_dt(&leds[3])) { gpio_pin_set_dt(&leds[3], 1); }
        return result;
    }
    LOG_INF("Go/No-Go Nordic binary link build %u", LINK_FW_BUILD);
    LOG_INF("UART: %s, 115200 8N1; protocol gonogo-infer/1 candidate", link_uart->name);
    LOG_INF("N5-v2 MLP8 Axon model loaded; feature_spec 1, engine 2.");
    LOG_INF("Experimental spec FD/engine 4 and FE fixture routes are diagnostic only.");

    bool last_led = false;
    bool last_heartbeat = false;
    bool last_activity = false;

    while (true) {
        int64_t now = k_uptime_get();
        if (atomic_get(&rx_overflow)) {
            /* Ring has one IRQ producer; exclude it while dropping a damaged burst. */
            unsigned int key = irq_lock();
            ring_buf_reset(&rx_bytes);
            atomic_clear(&rx_overflow);
            irq_unlock(key);
            link_rx_lost(&protocol);
            LOG_WRN("UART receive loss; discarding damaged burst");
        }
        uint8_t byte;
        for (unsigned i = 0; i < 128 && !atomic_get(&rx_overflow) &&
             ring_buf_get(&rx_bytes, &byte, 1) == 1; i++) {
            link_feed(&protocol, byte, (uint64_t)k_uptime_get(), send_reply, NULL);
        }

        link_tick(&protocol, (uint64_t)k_uptime_get(), send_reply, NULL);
        int pressed = gpio_pin_get_dt(&button);
        if (pressed >= 0 && base_button_sample(&app, pressed != 0, (uint64_t)now)) {
            LOG_INF("BUTTON 0 press %u: LED 1 %s", (unsigned)app.button_presses,
                    app.led_on ? "ON" : "OFF");
        }
        if (app.led_on != last_led) {
            gpio_pin_set_dt(&leds[1], app.led_on);
            last_led = app.led_on;
        }
        bool heartbeat = (now / 500) % 2 != 0;
        bool activity = now < activity_until;
        if (heartbeat != last_heartbeat) {
            gpio_pin_set_dt(&leds[0], heartbeat);
            last_heartbeat = heartbeat;
        }
        if (activity != last_activity) {
            gpio_pin_set_dt(&leds[2], activity);
            last_activity = activity;
        }
        k_msleep(2);
    }
    return 0;
}
