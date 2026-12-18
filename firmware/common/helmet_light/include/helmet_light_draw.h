/*
 * Drawing the side lighting on a badge screen (LVGL thread). Wraps lighting_art with the reactor
 * side display's exposure rule: a dim glow also dims the dark art, so a glow of 0 is black.
 * SPDX-License-Identifier: Apache-2.0
 */
#pragma once

#include <stdbool.h>
#include <stdint.h>

#include "lighting_sync.h"
#include "lvgl.h"

#ifdef __cplusplus
extern "C" {
#endif

/* Create the (hidden) full-screen lighting image on `screen`, above what is already there. */
bool helmet_light_draw_create(lv_obj_t *screen);

/* Show the art at this glow (0..255), or hide it so the screen below shows. */
void helmet_light_draw(lighting_style_t style, uint8_t glow, bool show);

#ifdef __cplusplus
}
#endif
