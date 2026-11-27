/*
 * The badge as Jarvis's mouth and ears: streams the microphone to Jarvis while the wearer holds
 * the screen, plays Jarvis's voice, and keeps the state the face screen shows. Glue between
 * sugarat_audio, Wi-Fi and the portable jv_client.
 * SPDX-License-Identifier: Apache-2.0
 */
#pragma once

#include <stdbool.h>
#include <stdint.h>

#include "esp_err.h"
#include "jv_client.h"

#ifdef __cplusplus
extern "C" {
#endif

typedef enum { VOICE_IDLE = 0, VOICE_LISTENING, VOICE_THINKING, VOICE_SPEAKING } voice_phase_t;

typedef struct {
    jv_link_t link;
    char detail[64];         /* pairing code, error text or Jarvis's address */
    voice_phase_t phase;
    char mood[16];           /* last badge_face command, "" if none */
    uint32_t mood_seq;       /* changes with every badge_face command */
    char heard[96];          /* last transcript */
    uint8_t speaker_level;   /* 0..100 while Jarvis speaks */
} voice_snapshot_t;

/* Start audio streaming and the Jarvis connection. Call once, after Wi-Fi is connected. */
esp_err_t voice_start(void);

bool voice_started(void);

/* Hold-to-talk from the touch screen (LVGL thread is fine). */
void voice_talk(bool down);

void voice_snapshot(voice_snapshot_t *out);

/* Battery percentage for Jarvis's status note. */
void voice_battery(int percent);

/* Text for Jarvis as if the wearer had said it (a debug console; the web simulator's text box). */
void voice_text(const char *text);

/* Forget the pairing and pair again (the wearer held the link dot). */
void voice_forget(void);

#ifdef __cplusplus
}
#endif
