#pragma once
typedef int esp_err_t;
#define ESP_OK 0
#define ESP_FAIL -1

static inline const char *esp_err_to_name(esp_err_t e) { return e ? "error" : "ok"; }
#define ESP_ERR_NO_MEM 0x101
