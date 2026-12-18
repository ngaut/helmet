/* Copyright (c) 2026 Deotaland. SPDX-License-Identifier: Apache-2.0
 * From sugarat-hardware-kit codex/reactor-standalone fc1ac17, sugarat-reactor-side/main/lighting_art.c.
 * Changed for the helmet ear badges: the image is created on any parent, not clickable, and
 * can be shown or hidden (the badge shows its face while the lighting is dark). */
#include "lighting_art.h"

#include "esp_heap_caps.h"
#include "light_pixels.h"
#include "sdgoods_lcd.h"

_Static_assert(LCD_WIDTH == 360 && LCD_HEIGHT == 360, "Lighting art uses a 360px panel");
_Static_assert(LV_COLOR_DEPTH == 16 && LV_COLOR_16_SWAP, "Lighting art uses big-endian RGB565");
enum { PIXELS = LCD_WIDTH * LCD_HEIGHT };

#define ART(name) \
    extern const uint16_t name##_dark[] asm("_binary_" #name "_dark_rgb565_start"); \
    extern const uint16_t name##_bright[] asm("_binary_" #name "_bright_rgb565_start"); \
    extern const uint8_t name##_phase[] asm("_binary_" #name "_phase_bin_start")
ART(core);
ART(ring);
ART(arcs);

static const struct {
    const uint16_t *dark;
    const uint16_t *bright;
    const uint8_t *phase;
} styles[LIGHTING_STYLE_COUNT] = {
    [LIGHTING_CORE] = {core_dark, core_bright, core_phase},
    [LIGHTING_RING] = {ring_dark, ring_bright, ring_phase},
    [LIGHTING_ARCS] = {arcs_dark, arcs_bright, arcs_phase},
};

static struct {
    lv_obj_t *object;
    lv_img_dsc_t image;
    uint16_t *pixels;
    lighting_style_t style;
    uint8_t level;
    uint8_t gain;
} art = {.style = LIGHTING_STYLE_COUNT};

bool lighting_art_create(lv_obj_t *screen)
{
    art.pixels = heap_caps_malloc(PIXELS * sizeof(*art.pixels), MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    if (!art.pixels) return false;
    art.image = (lv_img_dsc_t){
        .header = {.cf = LV_IMG_CF_TRUE_COLOR, .w = LCD_WIDTH, .h = LCD_HEIGHT},
        .data = (const uint8_t *)art.pixels,
        .data_size = PIXELS * sizeof(*art.pixels),
    };
    art.object = lv_img_create(screen);
    lv_obj_clear_flag(art.object, LV_OBJ_FLAG_CLICKABLE);       /* touches reach what is below */
    lv_obj_add_flag(art.object, LV_OBJ_FLAG_HIDDEN);
    lighting_art_draw((lighting_style_t)LIGHTING_DEFAULT_STYLE, 0, 0);
    lv_img_set_src(art.object, &art.image);
    return true;
}

void lighting_art_draw(lighting_style_t style, uint8_t level, uint8_t gain)
{
    if (style == art.style && level == art.level && gain == art.gain) return;
    light_pixels(art.pixels, styles[style].dark, styles[style].bright, styles[style].phase, PIXELS, level, gain);
    art.style = style;
    art.level = level;
    art.gain = gain;
    lv_obj_invalidate(art.object);
}

void lighting_art_show(bool show)
{
    if (!art.object || show == !lv_obj_has_flag(art.object, LV_OBJ_FLAG_HIDDEN)) return;
    if (show) {
        lv_obj_clear_flag(art.object, LV_OBJ_FLAG_HIDDEN);
    } else {
        lv_obj_add_flag(art.object, LV_OBJ_FLAG_HIDDEN);
    }
}

bool lighting_art_shown(void)
{
    return art.object && !lv_obj_has_flag(art.object, LV_OBJ_FLAG_HIDDEN);
}
