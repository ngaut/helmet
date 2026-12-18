/* Copyright (c) 2026 Deotaland. SPDX-License-Identifier: Apache-2.0
 * From sugarat-reactor-side/main/lighting_art.h; show/hide added for the helmet ear badges. */
#pragma once

#include "lighting_sync.h"
#include "lvgl.h"

/** Create a single PSRAM-backed full-screen image on `screen` (hidden at first). Return false if
    its buffer cannot be allocated. */
bool lighting_art_create(lv_obj_t *screen);
/** Show or hide the image (hidden: what is below it, e.g. the face, shows). */
void lighting_art_show(bool show);
bool lighting_art_shown(void);
/** Repaint only when the selected artwork, illumination, or crossfade has changed. */
void lighting_art_draw(lighting_style_t style, uint8_t level, uint8_t gain);
