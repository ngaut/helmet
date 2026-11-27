/*
 * The badge's ESP-NOW radio: the visor receiver (the ESP32-C3 that drives the visor servos) for
 * jarvis/jv_visor_link, and the reactor side lighting (common/helmet_light), which this badge
 * leads while no reactor controller is around. ESP-NOW uses the home Wi-Fi's channel; the
 * receiver and the right badge find that channel by themselves.
 * SPDX-License-Identifier: Apache-2.0
 */
#pragma once

#include <stdbool.h>
#include <stdint.h>

#include "esp_err.h"
#include "jv_client.h"
#include "jv_visor.h"
#include "lighting_sync.h"

#ifdef __cplusplus
extern "C" {
#endif

/* Start after Wi-Fi is up. base_caps: the caps without the visor, as JSON array items. */
esp_err_t visor_start(jv_client_t *client, const char *base_caps);

/* Started: the badge drives the visor and the lighting (Wi-Fi power save stays off). */
bool visor_active(void);

/* For jv_config_t.on_command. */
bool visor_command(uint32_t id, const char *name, const char *args_json);

/* What the receiver last reported; online = false before the first answer or without one. */
jv_visor_view_t visor_view(void);

/* The side lighting to show now (any thread): glow 0 (dark, visor open or unknown) .. 255. This
   badge leads it from the visor state, or follows a reactor controller when one is heard. */
uint8_t visor_light(lighting_style_t *style);

#ifdef __cplusplus
}
#endif
