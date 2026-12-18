#pragma once
#include <stdbool.h>
#include <stdint.h>
#include "esp_err.h"
/* Web simulator: the page's battery slider (sim_battery, 0-100). */
extern int sim_battery;
typedef struct { bool available; uint8_t percent; } sugarat_battery_state_t;
static inline esp_err_t sugarat_battery_start(const void *c) { (void)c; return 0; }
static inline bool sugarat_battery_get_state(sugarat_battery_state_t *s) { s->available = true; s->percent = (uint8_t)sim_battery; return true; }
