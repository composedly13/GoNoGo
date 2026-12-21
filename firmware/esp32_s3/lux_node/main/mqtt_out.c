#include "mqtt_out.h"

#include <inttypes.h>
#include <stdbool.h>
#include <stdio.h>

#include "esp_err.h"
#include "esp_event.h"
#include "esp_log.h"
#include "esp_mac.h"
#include "esp_netif.h"
#include "esp_random.h"
#include "esp_system.h"
#include "esp_timer.h"
#include "esp_wifi.h"
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "freertos/task.h"
#include "mqtt_client.h"

#if __has_include("secrets.local.h")
#include "secrets.local.h"
#else
#error "Copy main/secrets.local.h.example to main/secrets.local.h and fill in the MQTT settings."
#endif

#define FW_VERSION "0.2.1"
#define MQTT_KEEPALIVE_S 15
#define STATUS_PERIOD_MS 10000
#define LUX_JSON_SIZE 160

static const char *TAG = "mqtt_out";

static esp_mqtt_client_handle_t s_mqtt;
static QueueHandle_t s_latest_lux;
static volatile bool s_connected;
static volatile bool s_sensor_ok;
static volatile uint32_t s_sensor_errors;
static bool s_mqtt_started;

static char s_device_id[20];
static char s_boot_id[12];
static char s_client_id[32];
static char s_topic_lux[48];
static char s_topic_status[48];
static uint32_t s_seq;

static void push_lux(const char *value)
{
    if (!s_latest_lux) {
        return;
    }
    /* Only the newest reading matters: overwrite whatever the publisher has not taken yet.
     * boot_id tells the hub that seq started again with this boot (issue #15). */
    char message[LUX_JSON_SIZE];
    snprintf(message, sizeof(message),
             "{\"schema\":\"lux/1\",\"device_id\":\"%s\",\"boot_id\":\"%s\",\"seq\":%" PRIu32 ",\"mono_ms\":%" PRIu32
             ",\"value\":%s}",
             s_device_id, s_boot_id, ++s_seq, (uint32_t)(esp_timer_get_time() / 1000), value);
    xQueueOverwrite(s_latest_lux, message);
}

void mqtt_out_publish_lux(double lux)
{
    char value[16];
    snprintf(value, sizeof(value), "%.1f", lux);
    s_sensor_ok = true;
    push_lux(value);
}

void mqtt_out_publish_lux_failed(void)
{
    s_sensor_ok = false;
    s_sensor_errors++;
    push_lux("null");
}

/* Publishing can stall with the network. It runs here so that the sensor task never waits for it. */
static void lux_task(void *arg)
{
    static char message[LUX_JSON_SIZE];

    for (;;) {
        xQueueReceive(s_latest_lux, message, portMAX_DELAY);
        if (s_connected) {
            esp_mqtt_client_publish(s_mqtt, s_topic_lux, message, 0, 0, 0);
        }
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

    /* Sensor node: same fields as the pressure node, no trace counters (PR #11 S14). sensor_ok is
     * the last BH1750 read, sensor_errors the failed reads since boot. */
    char json[256];
    snprintf(json, sizeof(json),
             "{\"online\":true,\"device_id\":\"%s\",\"boot_id\":\"%s\",\"uptime_s\":%" PRIu32
             "%s,\"free_heap\":%" PRIu32 ",\"sensor_ok\":%s,\"sensor_errors\":%" PRIu32
             ",\"fw_version\":\"" FW_VERSION "\"}",
             s_device_id, s_boot_id, (uint32_t)(esp_timer_get_time() / 1000000), rssi, esp_get_free_heap_size(),
             s_sensor_ok ? "true" : "false", s_sensor_errors);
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
    if (id == MQTT_EVENT_CONNECTED) {
        ESP_LOGI(TAG, "MQTT connected as %s", s_device_id);
        s_connected = true;
    } else if (id == MQTT_EVENT_DISCONNECTED) {
        ESP_LOGW(TAG, "MQTT disconnected");
        s_connected = false;
    }
}

static void start_mqtt(void)
{
    if (__atomic_exchange_n(&s_mqtt_started, true, __ATOMIC_SEQ_CST)) {
        return;
    }
    esp_mqtt_client_start(s_mqtt);
}

static void ip_event(void *arg, esp_event_base_t base, int32_t id, void *data)
{
    start_mqtt();
}

void mqtt_out_start(void)
{
    uint8_t mac[6];
    ESP_ERROR_CHECK(esp_read_mac(mac, ESP_MAC_WIFI_STA));
    snprintf(s_device_id, sizeof(s_device_id), "esp32s3-%02x%02x%02x", mac[3], mac[4], mac[5]);
    snprintf(s_boot_id, sizeof(s_boot_id), "%08" PRIx32, esp_random());
    snprintf(s_client_id, sizeof(s_client_id), "gonogo-%s", s_device_id);
    snprintf(s_topic_lux, sizeof(s_topic_lux), "gonogo/v1/%s/lux", s_device_id);
    snprintf(s_topic_status, sizeof(s_topic_status), "gonogo/v1/%s/status", s_device_id);

    const esp_mqtt_client_config_t mqtt = {
        .broker.address.uri = GONOGO_MQTT_URI,
        /* The broker only lets a device write under gonogo/v1/<user name>/, so the user name is the device_id. */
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

    s_latest_lux = xQueueCreate(1, LUX_JSON_SIZE);
    xTaskCreate(lux_task, "lux_tx", 4096, NULL, 4, NULL);
    xTaskCreate(status_task, "status", 4096, NULL, 4, NULL);

    /* Wi-Fi comes from Matter commissioning. Start now if the node already has an address. */
    ESP_ERROR_CHECK(esp_event_handler_instance_register(IP_EVENT, IP_EVENT_STA_GOT_IP, ip_event, NULL, NULL));
    esp_netif_ip_info_t ip;
    esp_netif_t *sta = esp_netif_get_handle_from_ifkey("WIFI_STA_DEF");
    if (sta && esp_netif_get_ip_info(sta, &ip) == ESP_OK && ip.ip.addr != 0) {
        start_mqtt();
    }
}
