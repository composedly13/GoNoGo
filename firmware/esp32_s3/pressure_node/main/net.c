#include "net.h"

#include <inttypes.h>
#include <stdbool.h>
#include <stdio.h>
#include <string.h>

#include "esp_err.h"
#include "esp_event.h"
#include "esp_log.h"
#include "esp_netif.h"
#include "esp_netif_sntp.h"
#include "esp_random.h"
#include "esp_system.h"
#include "esp_timer.h"
#include "esp_wifi.h"
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "freertos/task.h"
#include "mqtt_client.h"
#include "nvs_flash.h"

#if __has_include("secrets.local.h")
#include "secrets.local.h"
#else
#error "Copy main/secrets.local.h.example to main/secrets.local.h and fill in the Wi-Fi and MQTT settings."
#endif

#define FW_VERSION "0.2.1"
#define MQTT_KEEPALIVE_S 15
#define STATUS_PERIOD_MS 10000
#define PRESSURE_JSON_SIZE 192

static const char *TAG = "net";

static esp_mqtt_client_handle_t s_mqtt;
static QueueHandle_t s_latest_pressure;
static volatile bool s_mqtt_connected;
static volatile bool s_sensor_ok;
static volatile uint32_t s_sensor_errors;
static bool s_ip_services_started;

static char s_device_id[24];
static char s_boot_id[12];
static char s_client_id[40];
static char s_topic_pressure[64];
static char s_topic_status[64];

static void publish_status(bool log)
{
    /* No AP record, no rssi field: 0 dBm would be a made-up reading. */
    char rssi[20] = "";
    wifi_ap_record_t ap;
    if (esp_wifi_sta_get_ap_info(&ap) == ESP_OK) {
        snprintf(rssi, sizeof(rssi), ",\"rssi\":%d", ap.rssi);
    }

    /* Sensor node: no trace counters and no fabrics (PR #11 S14). sensor_ok is the last ADC read,
     * sensor_errors the failed reads since boot. */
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
    for (;;) {
        vTaskDelay(pdMS_TO_TICKS(STATUS_PERIOD_MS));
        if (s_mqtt_connected) {
            publish_status(false);
        }
    }
}

static void mqtt_event(void *arg, esp_event_base_t base, int32_t id, void *data)
{
    if (id == MQTT_EVENT_CONNECTED) {
        ESP_LOGI(TAG, "MQTT connected as %s", s_client_id);
        s_mqtt_connected = true;
        /* The first one after a (re)connect is also shown on the console. */
        publish_status(true);
    } else if (id == MQTT_EVENT_DISCONNECTED) {
        ESP_LOGW(TAG, "MQTT disconnected");
        s_mqtt_connected = false;
    }
}

static void wifi_event(void *arg, esp_event_base_t base, int32_t id, void *data)
{
    if (base == WIFI_EVENT && id == WIFI_EVENT_STA_START) {
        esp_wifi_connect();
    } else if (base == WIFI_EVENT && id == WIFI_EVENT_STA_DISCONNECTED) {
        const wifi_event_sta_disconnected_t *event = data;
        ESP_LOGW(TAG, "Wi-Fi disconnected (reason %d), connecting again", event->reason);
        esp_wifi_connect();
    } else if (base == IP_EVENT && id == IP_EVENT_STA_GOT_IP) {
        const ip_event_got_ip_t *event = data;
        ESP_LOGI(TAG, "Wi-Fi connected, address " IPSTR, IP2STR(&event->ip_info.ip));
        if (!s_ip_services_started) {
            s_ip_services_started = true;
            const esp_sntp_config_t sntp = ESP_NETIF_SNTP_DEFAULT_CONFIG(GONOGO_SNTP_SERVER);
            esp_netif_sntp_init(&sntp);
            esp_mqtt_client_start(s_mqtt);
        }
    }
}

const char *net_boot_id(void)
{
    return s_boot_id;
}

void net_sensor_result(bool ok)
{
    s_sensor_ok = ok;
    if (!ok) {
        s_sensor_errors++;
    }
}

void net_publish_pressure(const char *json)
{
    /* Only the newest reading matters: overwrite whatever the publisher has not taken yet. */
    char message[PRESSURE_JSON_SIZE];
    snprintf(message, sizeof(message), "%s", json);
    xQueueOverwrite(s_latest_pressure, message);
}

/* Publishing can stall with the network. It runs here so that sampling never waits for it. */
static void pressure_task(void *arg)
{
    static char message[PRESSURE_JSON_SIZE];

    for (;;) {
        xQueueReceive(s_latest_pressure, message, portMAX_DELAY);
        if (s_mqtt_connected) {
            esp_mqtt_client_publish(s_mqtt, s_topic_pressure, message, 0, 0, 0);
        }
    }
}

void net_start(const char *device_id)
{
    snprintf(s_device_id, sizeof(s_device_id), "%s", device_id);
    snprintf(s_client_id, sizeof(s_client_id), "gonogo-%s", device_id);
    snprintf(s_topic_pressure, sizeof(s_topic_pressure), "gonogo/v1/%s/pressure", device_id);
    snprintf(s_topic_status, sizeof(s_topic_status), "gonogo/v1/%s/status", device_id);

    esp_err_t err = nvs_flash_init();
    if (err == ESP_ERR_NVS_NO_FREE_PAGES || err == ESP_ERR_NVS_NEW_VERSION_FOUND) {
        ESP_ERROR_CHECK(nvs_flash_erase());
        err = nvs_flash_init();
    }
    ESP_ERROR_CHECK(err);
    ESP_ERROR_CHECK(esp_netif_init());
    ESP_ERROR_CHECK(esp_event_loop_create_default());
    esp_netif_create_default_wifi_sta();

    const wifi_init_config_t init = WIFI_INIT_CONFIG_DEFAULT();
    ESP_ERROR_CHECK(esp_wifi_init(&init));
    ESP_ERROR_CHECK(esp_event_handler_instance_register(WIFI_EVENT, ESP_EVENT_ANY_ID, wifi_event, NULL, NULL));
    ESP_ERROR_CHECK(esp_event_handler_instance_register(IP_EVENT, IP_EVENT_STA_GOT_IP, wifi_event, NULL, NULL));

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

    wifi_config_t wifi = {0};
    snprintf((char *)wifi.sta.ssid, sizeof(wifi.sta.ssid), "%s", GONOGO_WIFI_SSID);
    snprintf((char *)wifi.sta.password, sizeof(wifi.sta.password), "%s", GONOGO_WIFI_PASSWORD);
    /* The settings live in the firmware image; keep them out of the Wi-Fi NVS copy. */
    ESP_ERROR_CHECK(esp_wifi_set_storage(WIFI_STORAGE_RAM));
    ESP_ERROR_CHECK(esp_wifi_set_mode(WIFI_MODE_STA));
    ESP_ERROR_CHECK(esp_wifi_set_config(WIFI_IF_STA, &wifi));
    ESP_ERROR_CHECK(esp_wifi_start());

    snprintf(s_boot_id, sizeof(s_boot_id), "%08" PRIx32, esp_random());
    s_latest_pressure = xQueueCreate(1, PRESSURE_JSON_SIZE);
    xTaskCreate(pressure_task, "pressure_tx", 4096, NULL, 4, NULL);
    xTaskCreate(status_task, "status", 4096, NULL, 4, NULL);
}
