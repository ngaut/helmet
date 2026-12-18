/*
 * The reactor side lighting on the right badge (see light_radio.c and common/helmet_light).
 * SPDX-License-Identifier: Apache-2.0
 */
#pragma once

#include <stdint.h>

#include "esp_err.h"
#include "lighting_sync.h"

#ifdef __cplusplus
extern "C" {
#endif

/* Start Wi-Fi (no network) and ESP-NOW listening. Call after the display and Bluetooth. */
esp_err_t light_radio_start(void);

/* What to show now (any thread): glow 0 (dark: visor open, or nobody sending) .. 255. */
uint8_t light_radio_glow(lighting_style_t *style);

#ifdef __cplusplus
}
#endif
