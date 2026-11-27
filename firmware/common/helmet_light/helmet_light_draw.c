/* See helmet_light_draw.h. SPDX-License-Identifier: Apache-2.0 */
#include "helmet_light_draw.h"

#include "light_pixels.h"
#include "lighting_art.h"

enum { FULL_EXPOSURE_LEVEL = 64 };     /* as in sugarat-reactor-side main.c */

static bool s_ready;

bool helmet_light_draw_create(lv_obj_t *screen)
{
    s_ready = lighting_art_create(screen);
    return s_ready;
}

void helmet_light_draw(lighting_style_t style, uint8_t glow, bool show)
{
    if (!s_ready) return;
    if (show) {
        unsigned exposure = glow < FULL_EXPOSURE_LEVEL ? glow : FULL_EXPOSURE_LEVEL;
        lighting_art_draw(style, glow, (uint8_t)(LIGHT_FULL_GAIN * exposure / FULL_EXPOSURE_LEVEL));
    }
    lighting_art_show(show);
}
