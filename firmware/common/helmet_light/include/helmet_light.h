/*
 * The reactor side lighting on the ear badges, without needing the reactor controller.
 *
 * Lighting frames are the Sugarat Reactor's 16-byte ESP-NOW broadcast (lighting_sync.h): style
 * and "level", the reactor's brightness (0 = visor closed, 255 = open). A side display glows at
 * 255 - level, so it lights up as the visor closes and goes dark as it opens.
 *
 *   - Leader: the left badge, which knows the visor state from the visor receiver, sends frames
 *     itself while no other controller (a reactor) is heard, with the reactor's own brightness
 *     rule (dark while the visor receiver is silent). The heartbeat also tells the right badge
 *     and a reactor which channel the helmet uses. When a reactor is heard the left badge stops
 *     and follows it, so the reactor's ignition and discharge cues show on both ears.
 *   - Follower: every badge binds to one sender (two increasing frames in a row) and follows it
 *     while its frames are fresh (1.5 s). A badge with no Wi-Fi association of its own (the right
 *     ear) also searches the channels for a sender.
 *
 * Portable (tested on a PC); not thread-safe: one task owns a helmet_light_t.
 * SPDX-License-Identifier: Apache-2.0
 */
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "lighting_sync.h"

#ifdef __cplusplus
extern "C" {
#endif

enum {
    HELMET_LIGHT_DWELL_MS = 620,    /* per channel while searching: longer than the 500 ms heartbeat */
    HELMET_LIGHT_STEP_MS = 32,      /* the reactor's frame time, for its brightness steps */
};

typedef struct {
    bool online;                    /* the visor receiver answers */
    bool open;                      /* target position */
    bool moving;
} helmet_light_visor_t;

typedef struct {
    bool can_lead;
    uint8_t self[LIGHTING_MAC_BYTES];
    lighting_link_t link;           /* the sender followed */
    bool following;
    uint32_t heard_other_ms;        /* last frame from a sender other than us */
    bool heard_other;
    /* leading */
    bool leading;
    lighting_frame_t tx;
    uint32_t tx_ms, step_ms;
    bool tx_sent;
    uint8_t brightness;             /* the reactor-style brightness we send as level */
    /* searching */
    uint8_t first_channel, last_channel, channel;
    uint32_t dwell_until;
    /* output */
    uint8_t level_from, level_to;
    uint32_t level_since;
    uint16_t level_ms;
    lighting_style_t style;
    /* held by a script (helmet_light_hold) */
    bool held;
    lighting_style_t hold_style;
    uint8_t hold_glow;
} helmet_light_t;

/* can_lead: this badge may send frames (the left badge). self: its own MAC (its frames are
   ignored when they come back). boot: random, identifies this start in the frames. */
void helmet_light_init(helmet_light_t *h, bool can_lead, const uint8_t self[LIGHTING_MAC_BYTES], uint32_t boot,
                       uint32_t now);

/* A broadcast frame from `src`. Frames of another group or format are ignored. */
void helmet_light_frame(helmet_light_t *h, const uint8_t src[LIGHTING_MAC_BYTES], const uint8_t *data, size_t len,
                        uint32_t now);

/* Every ~10 ms. visor: what the receiver reports (NULL on a badge that does not know). Returns
   true and fills `out` when a frame should be broadcast now. */
bool helmet_light_tick(helmet_light_t *h, uint32_t now, const helmet_light_visor_t *visor,
                       uint8_t out[LIGHTING_PACKET_BYTES]);

/* A script's side lighting (ear-voice script.c): while this badge leads, send `style` glowing at
   `glow` (0..255, with the reactor's brightness steps) instead of following the visor; glow < 0
   gives the lighting back to the visor. A reactor controller, when one is heard, still wins. */
void helmet_light_hold(helmet_light_t *h, int style, int glow);

/* Channel search for a badge without its own Wi-Fi channel: channels first..last. */
void helmet_light_search(helmet_light_t *h, uint8_t first, uint8_t last, uint8_t start);
/* The channel to listen on now (0 = do not change it). */
uint8_t helmet_light_channel(helmet_light_t *h, uint32_t now);

/* How brightly the side art glows now, 0 (dark: visor open, or no sender) .. 255 (visor closed). */
uint8_t helmet_light_glow(const helmet_light_t *h, uint32_t now);
lighting_style_t helmet_light_style(const helmet_light_t *h);
/* A sender is followed (or this badge leads). */
bool helmet_light_active(const helmet_light_t *h, uint32_t now);

#ifdef __cplusplus
}
#endif
