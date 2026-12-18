# Persistent data for the ear badges: appdata files first, NVS when there is no appdata partition.
idf_component_register(SRCS "app_data_store.c" INCLUDE_DIRS "."
    REQUIRES sdgoods_board sdgoods_launcher esp_app_format esp_rom fatfs heap log nvs_flash)
