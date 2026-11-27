#pragma once
#include <stdbool.h>
#include <stdint.h>
#include "esp_err.h"
typedef struct { bool available; uint8_t percent; } sugarat_battery_state_t;
static inline esp_err_t sugarat_battery_start(const void *c) { return 0; }
static inline bool sugarat_battery_get_state(sugarat_battery_state_t *s) { s->available = true; s->percent = 64; return true; }
