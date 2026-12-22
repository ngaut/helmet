idf_component_register(
    SRCS "main.c" "../core/visor_ctl.c" "../core/sts_bus.c" "../core/turret_pwr.c" "../../ear-voice/main/jarvis/jv_visor.c"
    INCLUDE_DIRS "." "../core" "../../ear-voice/main/jarvis"
    REQUIRES esp_wifi nvs_flash esp_driver_uart esp_adc esp_timer esp_driver_gpio)
