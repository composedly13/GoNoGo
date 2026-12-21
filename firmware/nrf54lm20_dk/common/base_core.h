#ifndef GNG_BASE_CORE_H
#define GNG_BASE_CORE_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define BASE_LINE_CAP 64
#define BASE_REPLY_CAP 320
#define BASE_DEBOUNCE_MS 30
#define BASE_FIRMWARE_VERSION "0.1.0"

enum base_rx_error { BASE_RX_OK, BASE_RX_TOO_LONG, BASE_RX_INVALID, BASE_RX_LOST };

struct base_app {
    bool led_on;
    uint32_t button_presses;
    uint32_t requests;
    uint32_t errors;
    char line[BASE_LINE_CAP];
    size_t line_len;
    enum base_rx_error rx_error;
    bool button_raw;
    bool button_stable;
    uint64_t button_changed_ms;
};

void base_init(struct base_app *app);
/* Caller provides BASE_REPLY_CAP bytes. Returns response length, or zero. */
size_t base_feed(struct base_app *app, uint8_t byte, uint64_t uptime_ms,
                 char reply[BASE_REPLY_CAP]);
/* Discard the damaged input through the next line ending, then resynchronize. */
void base_rx_lost(struct base_app *app);
/* True only on a debounced press; holding the button never repeats. */
bool base_button_sample(struct base_app *app, bool pressed, uint64_t uptime_ms);

#endif
