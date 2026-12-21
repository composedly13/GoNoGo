#include "base_core.h"
#include <inttypes.h>
#include <stdio.h>
#include <string.h>

void base_init(struct base_app *app)
{
    memset(app, 0, sizeof(*app));
}

static size_t error_reply(struct base_app *app, const char *code,
                          char reply[BASE_REPLY_CAP])
{
    app->errors++;
    return (size_t)snprintf(reply, BASE_REPLY_CAP,
                           "{\"type\":\"error\",\"code\":\"%s\"}\n", code);
}

static size_t dispatch(struct base_app *app, uint64_t now,
                       char reply[BASE_REPLY_CAP])
{
    if (strcmp(app->line, "PING") == 0) {
        return (size_t)snprintf(reply, BASE_REPLY_CAP,
            "{\"type\":\"pong\",\"uptime_ms\":%" PRIu64 "}\n", now);
    }
    if (strcmp(app->line, "INFO") == 0) {
        return (size_t)snprintf(reply, BASE_REPLY_CAP,
            "{\"type\":\"info\",\"app\":\"gonogo-nordic-base\","
            "\"firmware\":\"%s\",\"protocol\":\"bringup-text-v1\","
            "\"adr0002_compatible\":false,\"inference_ready\":false,"
            "\"model_id\":null,\"feature_spec\":null}\n", BASE_FIRMWARE_VERSION);
    }
    if (strcmp(app->line, "LED ON") == 0) {
        app->led_on = true;
    } else if (strcmp(app->line, "LED OFF") == 0) {
        app->led_on = false;
    } else if (strcmp(app->line, "STATUS") != 0) {
        return error_reply(app, "UNKNOWN_COMMAND", reply);
    }
    return (size_t)snprintf(reply, BASE_REPLY_CAP,
        "{\"type\":\"status\",\"uptime_ms\":%" PRIu64 ",\"led_on\":%s,"
        "\"button_presses\":%" PRIu32 ",\"requests\":%" PRIu32 ","
        "\"errors\":%" PRIu32 "}\n",
        now, app->led_on ? "true" : "false", app->button_presses,
        app->requests, app->errors);
}

size_t base_feed(struct base_app *app, uint8_t byte, uint64_t uptime_ms,
                 char reply[BASE_REPLY_CAP])
{
    if (byte == '\r' || byte == '\n') {
        if (app->line_len == 0 && app->rx_error == BASE_RX_OK) { return 0; }
        app->requests++;
        app->line[app->line_len] = '\0';
        size_t length;
        switch (app->rx_error) {
        case BASE_RX_TOO_LONG: length = error_reply(app, "LINE_TOO_LONG", reply); break;
        case BASE_RX_INVALID: length = error_reply(app, "INVALID_CHARACTER", reply); break;
        case BASE_RX_LOST: length = error_reply(app, "RX_OVERFLOW", reply); break;
        default: length = dispatch(app, uptime_ms, reply); break;
        }
        app->line_len = 0;
        app->rx_error = BASE_RX_OK;
        /* Never allow a future longer message to over-read the reply buffer. */
        return length < BASE_REPLY_CAP ? length : BASE_REPLY_CAP - 1;
    }
    if (app->rx_error != BASE_RX_OK) { return 0; }
    if (byte < 32 || byte > 126) {
        app->rx_error = BASE_RX_INVALID;
    } else if (app->line_len >= BASE_LINE_CAP - 1) {
        app->rx_error = BASE_RX_TOO_LONG;
    } else {
        app->line[app->line_len++] = (char)byte;
    }
    return 0;
}

void base_rx_lost(struct base_app *app)
{
    app->line_len = 0;
    app->rx_error = BASE_RX_LOST;
}

bool base_button_sample(struct base_app *app, bool pressed, uint64_t uptime_ms)
{
    if (pressed != app->button_raw) {
        app->button_raw = pressed;
        app->button_changed_ms = uptime_ms;
    }
    if (pressed != app->button_stable &&
        uptime_ms - app->button_changed_ms >= BASE_DEBOUNCE_MS) {
        app->button_stable = pressed;
        if (pressed) {
            app->button_presses++;
            app->led_on = !app->led_on;
            return true;
        }
    }
    return false;
}
