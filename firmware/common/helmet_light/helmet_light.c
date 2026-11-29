/* See helmet_light.h. SPDX-License-Identifier: Apache-2.0 */
#include "helmet_light.h"

#include <string.h>

#include "reactor_transition.h"

#ifndef SUGARAT_LIGHTING_GROUP
#define SUGARAT_LIGHTING_GROUP 1
#endif

enum { JOIN_FADE_MS = 140, LEAVE_FADE_MS = 300 };

/* The glow shown, interpolated between frames like the reactor's side display. */
static uint8_t glow_at(const helmet_light_t *h, uint32_t now)
{
    uint32_t elapsed = now - h->level_since;
    if (elapsed >= h->level_ms) return h->level_to;
    unsigned w = elapsed * 256 / h->level_ms;
    return (uint8_t)((h->level_from * (256 - w) + h->level_to * w + 128) / 256);
}

static void glow_to(helmet_light_t *h, uint32_t now, uint8_t glow, uint16_t ms)
{
    if (glow == h->level_to) return;
    h->level_from = glow_at(h, now);
    h->level_to = glow;
    h->level_since = now;
    h->level_ms = ms ? ms : 1;
}

void helmet_light_init(helmet_light_t *h, bool can_lead, const uint8_t self[LIGHTING_MAC_BYTES], uint32_t boot,
                       uint32_t now)
{
    memset(h, 0, sizeof *h);
    h->can_lead = can_lead;
    memcpy(h->self, self, LIGHTING_MAC_BYTES);
    h->tx.boot = boot;
    h->tx.style = (lighting_style_t)LIGHTING_DEFAULT_STYLE;
    h->style = (lighting_style_t)LIGHTING_DEFAULT_STYLE;
    h->level_since = now;
    h->level_ms = 1;
}

void helmet_light_frame(helmet_light_t *h, const uint8_t src[LIGHTING_MAC_BYTES], const uint8_t *data, size_t len,
                        uint32_t now)
{
    lighting_frame_t f;
    if (memcmp(src, h->self, LIGHTING_MAC_BYTES) == 0 || !lighting_decode(&f, data, len, SUGARAT_LIGHTING_GROUP)) {
        return;
    }
    h->heard_other = true;
    h->heard_other_ms = now;
    if (h->first_channel && !h->following) {
        h->dwell_until = now + LIGHTING_LINK_TIMEOUT_MS;      /* stay for the second frame */
    }
    if (h->leading) {
        h->leading = false;                                  /* a reactor is here: it leads */
        h->link = (lighting_link_t){0};
    }
    if (!lighting_receive(&h->link, src, &f, now)) return;
    h->style = f.style;
    glow_to(h, now, (uint8_t)(UINT8_MAX - f.level), h->following ? LIGHTING_ANIMATION_MS : JOIN_FADE_MS);
    h->following = true;
}

/* The reactor's brightness rule (sugarat-reactor main.c render_frame), without its gesture cue.
   With the visor receiver silent the sides stay dark (the reactor would light them). */
static uint8_t wanted(const helmet_light_visor_t *v)
{
    if (!v->online) return UINT8_MAX;
    if (v->open) return v->moving ? 210 : UINT8_MAX;
    return v->moving ? 45 : 0;
}

bool helmet_light_tick(helmet_light_t *h, uint32_t now, const helmet_light_visor_t *visor,
                       uint8_t out[LIGHTING_PACKET_BYTES])
{
    if (h->following && !lighting_online(&h->link, now)) {
        h->following = false;
        if (!h->leading) glow_to(h, now, 0, LEAVE_FADE_MS);
        /* Searching: stay a little longer first; the sender may only be restarting. */
        if (h->first_channel) h->dwell_until = now + LIGHTING_LINK_TIMEOUT_MS;
    }
    bool other = h->heard_other && now - h->heard_other_ms < LIGHTING_LINK_TIMEOUT_MS;
    /* Lead even while the visor is unknown (dark frames): the heartbeat lets the right badge and a
       reactor controller find this badge's channel. */
    bool lead = h->can_lead && visor && !other;
    if (lead && !h->leading) {
        h->leading = true;
        h->brightness = wanted(visor);
        h->step_ms = now;
        h->tx_sent = false;
        h->style = h->tx.style;
        glow_to(h, now, (uint8_t)(UINT8_MAX - h->brightness), JOIN_FADE_MS);
    } else if (!lead && h->leading) {
        h->leading = false;
        if (!h->following) glow_to(h, now, 0, LEAVE_FADE_MS);
    }
    if (!h->leading) return false;

    uint8_t target = h->held ? (uint8_t)(UINT8_MAX - h->hold_glow) : wanted(visor);
    lighting_style_t style = h->held ? h->hold_style : (lighting_style_t)LIGHTING_DEFAULT_STYLE;
    if (style != h->tx.style) {
        h->tx.style = h->style = style;
        h->tx_sent = false;                                  /* tell the followers now */
    }
    for (int i = 0; i < 16 && now - h->step_ms >= HELMET_LIGHT_STEP_MS; i++) {
        h->brightness = reactor_light_step(h->brightness, target);
        h->step_ms += HELMET_LIGHT_STEP_MS;
    }
    if (now - h->step_ms >= HELMET_LIGHT_STEP_MS) h->step_ms = now;     /* after a long stall */
    glow_to(h, now, (uint8_t)(UINT8_MAX - h->brightness), LIGHTING_ANIMATION_MS);

    bool animating = visor->moving || h->brightness != target || h->tx.level != h->brightness;
    unsigned interval = animating ? LIGHTING_ANIMATION_MS : LIGHTING_HEARTBEAT_MS;
    if (h->tx_sent && now - h->tx_ms < interval) return false;
    h->tx_ms = now;
    h->tx_sent = true;
    h->tx.level = h->brightness;
    h->tx.sequence++;
    lighting_encode(out, &h->tx, SUGARAT_LIGHTING_GROUP);
    return true;
}

void helmet_light_hold(helmet_light_t *h, int style, int glow)
{
    h->held = glow >= 0 && style >= 0 && style < LIGHTING_STYLE_COUNT;
    if (!h->held) return;
    h->hold_style = (lighting_style_t)style;
    h->hold_glow = (uint8_t)(glow > UINT8_MAX ? UINT8_MAX : glow);
}

void helmet_light_search(helmet_light_t *h, uint8_t first, uint8_t last, uint8_t start)
{
    h->first_channel = first;
    h->last_channel = last;
    h->channel = start >= first && start <= last ? start : first;
    h->dwell_until = 0;
}

uint8_t helmet_light_channel(helmet_light_t *h, uint32_t now)
{
    if (!h->first_channel) return 0;
    if (!h->following && h->dwell_until && (int32_t)(now - h->dwell_until) >= 0) {
        h->channel = h->channel < h->last_channel ? h->channel + 1 : h->first_channel;
        h->dwell_until = 0;
    }
    if (!h->dwell_until && !h->following) h->dwell_until = now + HELMET_LIGHT_DWELL_MS;
    return h->channel;
}

uint8_t helmet_light_glow(const helmet_light_t *h, uint32_t now)
{
    return glow_at(h, now);
}

lighting_style_t helmet_light_style(const helmet_light_t *h)
{
    return h->style;
}

bool helmet_light_active(const helmet_light_t *h, uint32_t now)
{
    return h->leading || (h->following && lighting_online(&h->link, now));
}
