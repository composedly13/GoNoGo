idf_component_register(SRCS "pressure_main.c" "net.c"
                       INCLUDE_DIRS "."
                       PRIV_REQUIRES esp_adc esp_timer esp_hw_support esp_psram
                                     esp_wifi esp_netif esp_event nvs_flash mqtt lwip)
