/*
 * Robot-eye face for the round badge screen: two glowing eyes that blink, look around and
 * change expression with smooth transitions. Pure LVGL (no ESP-IDF calls), so the host
 * previews (the web simulator, ear-motion's tests/preview) render exactly the same code.
 *
 * Both ear badges show it (ear-voice also pulses the eyes with Jarvis's voice: ui_face_speak).
 * Expressions use the same names as Jarvis's badge_face tool.
 * SPDX-License-Identifier: Apache-2.0
 */
#pragma once

#include <stdbool.h>
#include <stdint.h>

#include "lvgl.h"

#ifdef __cplusplus
extern "C" {
#endif

typedef enum {
    FACE_NEUTRAL = 0,
    FACE_HAPPY,
    FACE_SAD,
    FACE_ANGRY,
    FACE_SURPRISED,
    FACE_SLEEPY,
    FACE_THINKING,
    FACE_LOVE,
    FACE_COUNT,
} face_mood_t;

/* Build the face on `parent` (a 360x360 screen). Everything stays inside the 240x240 safe square. */
void ui_face_create(lv_obj_t *parent);

/* Seed the random blink and glance timing. */
void ui_face_seed(uint32_t seed);

/* Hold this expression until changed. */
void ui_face_set_mood(face_mood_t mood);

/* Show `mood` for `ms`, then return to the held one. */
void ui_face_flash(face_mood_t mood, uint32_t ms);

/* Where the eyes look: -1..1 on each axis (x right, y down). */
void ui_face_look(float x, float y);

/* Blink now (twice when `twice`). */
void ui_face_blink(bool twice);

/* While Jarvis talks: 0..1 loudness of the speaker; the eyes pulse with it (0 = still). */
void ui_face_speak(float level);

/* Advance the animation; call about 30 times a second with a monotonic time in ms. */
void ui_face_tick(uint32_t now_ms);

#ifdef __cplusplus
}
#endif
