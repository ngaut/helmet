#pragma once
#include <stdint.h>
uint32_t sim_random(void);
static inline uint32_t esp_random(void) { return sim_random(); }
