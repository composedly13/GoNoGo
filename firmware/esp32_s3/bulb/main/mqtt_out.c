#include "mqtt_out.h"

#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "esp_err.h"
#include "esp_event.h"
#include "esp_log.h"
#include "esp_netif.h"
#include "esp_netif_sntp.h"
#include "esp_system.h"
#include "esp_timer.h"
#include "esp_wifi.h"
#include "freertos/FreeRTOS.h"
#include "freertos/semphr.h"
#include "freertos/task.h"
#include "mqtt_client.h"

#include "app_stats.h"
#include "worker.h"

#if __has_include("secrets.local.h")
#include "secrets.local.h"
#else
#error "Copy main/secrets.local.h.example to main/secrets.local.h and fill in the MQTT and SNTP settings."
#endif

#define FW_VERSION "0.2.1"
#define MQTT_KEEPALIVE_S 15
#define STATUS_PERIOD_MS 10000
#define PUBACK_WAIT_MS 5000
#define TRACE_RING_SIZE 256
#define ACK_HISTORY 8

static const char *TAG = "mqtt_out";

static esp_mqtt_client_handle_t s_mqtt;
static volatile bool s_connected;
static volatile bool s_time_synced;
static bool s_ip_services_started;

static char s_device_id[20];
static char s_boot_id[12];
static char s_client_id[32];
static char s_topic_trace[48];
static char s_topic_status[48];

/* Records waiting for the broker's PUBACK, oldest at s_head */
static trace_entry_t *s_ring;
static uint16_t s_head;
static uint16_t s_count;
static SemaphoreHandle_t s_ring_lock;
static volatile uint32_t s_ring_dropped;

static TaskHandle_t s_sender;
static volatile int s_acks[ACK_HISTORY];
static volatile unsigned s_ack_next;

bool mqtt_out_time_synced(void)
{
    return s_time_synced;
}

void mqtt_out_push(const trace_entry_t *entry)
{
    xSemaphoreTake(s_ring_lock, portMAX_DELAY);
    if (s_count == TRACE_RING_SIZE) {
        /* Keep the newest: the oldest unsent record goes and shows up as a seq gap on the hub. */
        s_head = (s_head + 1) % TRACE_RING_SIZE;
        s_count--;
        s_ring_dropped++;
    }
    s_ring[(s_head + s_count) % TRACE_RING_SIZE] = *entry;
    s_count++;
    xSemaphoreGive(s_ring_lock);
    xTaskNotifyGive(s_sender);
}

static bool acked(int msg_id)
{
    for (int i = 0; i < ACK_HISTORY; i++) {
        if (s_acks[i] == msg_id) {
            return true;
        }
    }
    return false;
}

/* One record at a time, oldest first: the next one goes out only after the PUBACK of this one. */
static void sender_task(void *arg)
{
    static char json[TRACE_JSON_SIZE];
    trace_entry_t entry;

    for (;;) {
        bool pending = false;
        xSemaphoreTake(s_ring_lock, portMAX_DELAY);
        if (s_count > 0) {
            entry = s_ring[s_head];
            pending = true;
        }
        xSemaphoreGive(s_ring_lock);

        if (!pending || !s_connected) {
            ulTaskNotifyTake(pdTRUE, portMAX_DELAY);
            continue;
        }

        trace_format(json, sizeof(json), s_device_id, s_boot_id, &entry);
        for (int i = 0; i < ACK_HISTORY; i++) {
            s_acks[i] = -1;
        }
        int msg_id = esp_mqtt_client_publish(s_mqtt, s_topic_trace, json, 0, 1, 0);
        if (msg_id < 0) {
            vTaskDelay(pdMS_TO_TICKS(500));
            continue;
        }

        const TickType_t started = xTaskGetTickCount();
        while (s_connected && !acked(msg_id) && xTaskGetTickCount() - started < pdMS_TO_TICKS(PUBACK_WAIT_MS)) {
            ulTaskNotifyTake(pdTRUE, pdMS_TO_TICKS(100));
        }
        if (!acked(msg_id)) {
            /* No PUBACK: the record stays and is sent again. The hub removes duplicates by (boot_id, seq). */
            continue;
        }

        xSemaphoreTake(s_ring_lock, portMAX_DELAY);
        if (s_count > 0 && s_ring[s_head].seq == entry.seq) {
            s_head = (s_head + 1) % TRACE_RING_SIZE;
            s_count--;
        }
        xSemaphoreGive(s_ring_lock);
    }
}

static void publish_status(bool log)
{
    /* No AP record, no rssi field: 0 dBm would be a made-up reading. */
    char rssi[20] = "";
    wifi_ap_record_t ap;
    if (esp_wifi_sta_get_ap_info(&ap) == ESP_OK) {
        snprintf(rssi, sizeof(rssi), ",\"rssi\":%d", ap.rssi);
    }

    /* fabric_ids lets the hub compare its Controllers' fabric_context with what the node really holds (issue #15). */
    char fabric_ids[112];
    app_fabric_ids_json(fabric_ids, sizeof(fabric_ids));

    /* source_unresolved: the Source hook saw a command but could not name its fabric (contract 5.4, E15).
     * button_presses and output_on let the hub notice a dead switch or bulb line (PR #11). */
    char json[512];
    snprintf(json, sizeof(json),
             "{\"online\":true,\"device_id\":\"%s\",\"boot_id\":\"%s\",\"uptime_s\":%" PRIu32 "%s"
             ",\"free_heap\":%" PRIu32 ",\"fabrics\":%u,\"fabric_ids\":%s,\"last_seq\":%" PRIu32
             ",\"trace_dropped\":%" PRIu32 ",\"pase_commands\":%" PRIu32 ",\"source_unresolved\":%" PRIu32
             ",\"button_presses\":%" PRIu32 ",\"output_on\":%s,\"fw_version\":\"" FW_VERSION "\"}",
             s_device_id, s_boot_id, (uint32_t)(esp_timer_get_time() / 1000000), rssi, esp_get_free_heap_size(),
             (unsigned)app_fabric_count(), fabric_ids, worker_last_seq(), worker_queue_dropped() + s_ring_dropped,
             app_pase_commands(), app_source_unresolved(), app_button_presses(),
             app_output_on() ? "true" : "false");
    esp_mqtt_client_enqueue(s_mqtt, s_topic_status, json, 0, 1, 1, true);
    if (log) {
        ESP_LOGI(TAG, "status %s", json);
    }
}

static void status_task(void *arg)
{
    bool was_connected = false;
    TickType_t last = 0;

    for (;;) {
        vTaskDelay(pdMS_TO_TICKS(200));
        const bool connected = s_connected;
        const TickType_t now = xTaskGetTickCount();
        /* Right after every (re)connect, then every 10 s */
        if (connected && (!was_connected || now - last >= pdMS_TO_TICKS(STATUS_PERIOD_MS))) {
            /* The first one after a (re)connect is also shown on the console. */
            publish_status(!was_connected);
            last = now;
        }
        was_connected = connected;
    }
}

static void mqtt_event(void *arg, esp_event_base_t base, int32_t id, void *data)
{
    const esp_mqtt_event_handle_t event = data;

    if (id == MQTT_EVENT_CONNECTED) {
        ESP_LOGI(TAG, "MQTT connected as %s", s_device_id);
        s_connected = true;
        xTaskNotifyGive(s_sender);
    } else if (id == MQTT_EVENT_DISCONNECTED) {
        ESP_LOGW(TAG, "MQTT disconnected");
        s_connected = false;
        xTaskNotifyGive(s_sender);
    } else if (id == MQTT_EVENT_PUBLISHED) {
        s_acks[s_ack_next++ % ACK_HISTORY] = event->msg_id;
        xTaskNotifyGive(s_sender);
    }
}

static void time_synced(struct timeval *tv)
{
    if (!s_time_synced) {
        ESP_LOGI(TAG, "clock set by SNTP");
    }
    s_time_synced = true;
}

static void start_ip_services(void)
{
    if (__atomic_exchange_n(&s_ip_services_started, true, __ATOMIC_SEQ_CST)) {
        return;
    }
    esp_sntp_config_t sntp = ESP_NETIF_SNTP_DEFAULT_CONFIG(GONOGO_SNTP_SERVER);
    sntp.sync_cb = time_synced;
    esp_netif_sntp_init(&sntp);
    esp_mqtt_client_start(s_mqtt);
}

static void ip_event(void *arg, esp_event_base_t base, int32_t id, void *data)
{
    start_ip_services();
}

void mqtt_out_start(const char *device_id, const char *boot_id)
{
    snprintf(s_device_id, sizeof(s_device_id), "%s", device_id);
    snprintf(s_boot_id, sizeof(s_boot_id), "%s", boot_id);
    snprintf(s_client_id, sizeof(s_client_id), "gonogo-%s", device_id);
    snprintf(s_topic_trace, sizeof(s_topic_trace), "gonogo/v1/%s/trace", device_id);
    snprintf(s_topic_status, sizeof(s_topic_status), "gonogo/v1/%s/status", device_id);

    s_ring = calloc(TRACE_RING_SIZE, sizeof(trace_entry_t));
    ESP_ERROR_CHECK(s_ring ? ESP_OK : ESP_ERR_NO_MEM);
    s_ring_lock = xSemaphoreCreateMutex();

    const esp_mqtt_client_config_t mqtt = {
        .broker.address.uri = GONOGO_MQTT_URI,
        .credentials =
            {
                .username = s_device_id,
                .client_id = s_client_id,
                .authentication.password = GONOGO_MQTT_PASSWORD,
            },
        .session =
            {
                .last_will =
                    {
                        .topic = s_topic_status,
                        .msg = "{\"online\":false}",
                        .qos = 1,
                        .retain = 1,
                    },
                .keepalive = MQTT_KEEPALIVE_S,
                .protocol_ver = MQTT_PROTOCOL_V_3_1_1,
            },
    };
    s_mqtt = esp_mqtt_client_init(&mqtt);
    ESP_ERROR_CHECK(esp_mqtt_client_register_event(s_mqtt, ESP_EVENT_ANY_ID, mqtt_event, NULL));

    xTaskCreate(sender_task, "trace_tx", 4096, NULL, 5, &s_sender);
    xTaskCreate(status_task, "status", 4096, NULL, 4, NULL);

    /* Wi-Fi comes from Matter commissioning. Start now if the node already has an address. */
    ESP_ERROR_CHECK(esp_event_handler_instance_register(IP_EVENT, IP_EVENT_STA_GOT_IP, ip_event, NULL, NULL));
    esp_netif_ip_info_t ip;
    esp_netif_t *sta = esp_netif_get_handle_from_ifkey("WIFI_STA_DEF");
    if (sta && esp_netif_get_ip_info(sta, &ip) == ESP_OK && ip.ip.addr != 0) {
        start_ip_services();
    }
}
