#include "worker.h"

#include <inttypes.h>
#include <stdio.h>
#include <sys/time.h>

#include "esp_err.h"
#include "esp_mac.h"
#include "esp_random.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "freertos/task.h"

#include "mqtt_out.h"
#include "trace_format.h"

#define TRACE_QUEUE_LENGTH 32

static QueueHandle_t s_queue;
static char s_device_id[20];
static char s_boot_id[12];
static volatile uint32_t s_last_seq;
static volatile uint32_t s_queue_dropped;

bool worker_enqueue(const trace_record_t *record)
{
    if (xQueueSend(s_queue, record, 0) != pdTRUE) {
        s_queue_dropped++;
        return false;
    }
    return true;
}

uint32_t worker_last_seq(void)
{
    return s_last_seq;
}

uint32_t worker_queue_dropped(void)
{
    return s_queue_dropped;
}

static int64_t wall_clock_ms(void)
{
    struct timeval now;
    gettimeofday(&now, NULL);
    return (int64_t)now.tv_sec * 1000 + now.tv_usec / 1000;
}

static void worker_task(void *arg)
{
    static char json[TRACE_JSON_SIZE];
    trace_entry_t entry;
    uint32_t seq = 0;
    uint32_t last_mono_ms = 0;

    for (;;) {
        xQueueReceive(s_queue, &entry.record, portMAX_DELAY);
        const uint32_t mono_ms = entry.record.mono_ms;

        entry.seq = ++seq;
        entry.delta_t = (seq > 1 && mono_ms > last_mono_ms) ? (mono_ms - last_mono_ms) / 1000.0 : 0.0;
        last_mono_ms = mono_ms;

        /* Wall clock at the moment the producer stamped mono_ms */
        entry.unix_ms = wall_clock_ms() - (int64_t)((uint32_t)(esp_timer_get_time() / 1000) - mono_ms);
        entry.time_synced = mqtt_out_time_synced();
        s_last_seq = seq;

        /* MQTT first: the console line takes about 40 ms at 115200 baud and must not hold the record back. */
        mqtt_out_push(&entry);
        trace_format(json, sizeof(json), s_device_id, s_boot_id, &entry);
        printf("TRACE %s\n", json);
    }
}

void worker_start(void)
{
    uint8_t mac[6];
    ESP_ERROR_CHECK(esp_read_mac(mac, ESP_MAC_WIFI_STA));
    snprintf(s_device_id, sizeof(s_device_id), "esp32s3-%02x%02x%02x", mac[3], mac[4], mac[5]);
    snprintf(s_boot_id, sizeof(s_boot_id), "%08" PRIx32, esp_random());

    s_queue = xQueueCreate(TRACE_QUEUE_LENGTH, sizeof(trace_record_t));
    mqtt_out_start(s_device_id, s_boot_id);
    xTaskCreate(worker_task, "worker", 4096, NULL, 5, NULL);
}
