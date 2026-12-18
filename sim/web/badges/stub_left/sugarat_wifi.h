#pragma once
#include <stdbool.h>
#include <stdint.h>
#include "esp_err.h"
typedef struct sugarat_wifi sugarat_wifi_t;
typedef struct { int id; char ssid[33], ip[16]; } sugarat_wifi_event_t;
typedef struct { int unused; } sugarat_wifi_config_t;
static inline sugarat_wifi_config_t sugarat_wifi_default_config(void) { sugarat_wifi_config_t c = {0}; return c; }
static inline esp_err_t sugarat_wifi_create(const sugarat_wifi_config_t *c, sugarat_wifi_t **w) { *w = (sugarat_wifi_t *)1; return 0; }
