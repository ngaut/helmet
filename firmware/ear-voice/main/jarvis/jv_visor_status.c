/* See jv_visor_status.h. SPDX-License-Identifier: Apache-2.0 */
#include "jv_visor_status.h"

#include <string.h>

static void put32(uint8_t *p, uint32_t v)
{
    p[0] = (uint8_t)v;
    p[1] = (uint8_t)(v >> 8);
    p[2] = (uint8_t)(v >> 16);
    p[3] = (uint8_t)(v >> 24);
}

static uint32_t get32(const uint8_t *p)
{
    return (uint32_t)p[0] | (uint32_t)p[1] << 8 | (uint32_t)p[2] << 16 | (uint32_t)p[3] << 24;
}

void jv_visor_status_encode(uint8_t out[JV_VISOR_STATUS_BYTES], const jv_visor_status_t *s)
{
    put32(out, JV_VISOR_STATUS_MAGIC);
    put32(out + 4, s->boot);
    put32(out + 8, s->sequence);
    out[12] = s->flags;
    uint32_t hold = (s->hold_ms + 9u) / 10u;
    out[13] = (uint8_t)(hold > 255 ? 255 : hold);
}

bool jv_visor_status_decode(jv_visor_status_t *s, const uint8_t *data, size_t len)
{
    if (!data || len != JV_VISOR_STATUS_BYTES || get32(data) != JV_VISOR_STATUS_MAGIC) return false;
    s->boot = get32(data + 4);
    s->sequence = get32(data + 8);
    s->flags = data[12];
    s->hold_ms = (uint16_t)(data[13] * 10u);
    return true;
}

void jv_visor_status_tx_init(jv_visor_status_tx_t *t, uint32_t boot)
{
    memset(t, 0, sizeof *t);
    t->boot = boot;
}

bool jv_visor_status_tx_tick(jv_visor_status_tx_t *t, uint32_t now, bool online, bool open, bool moving,
                             uint32_t travel_ms, uint8_t out[JV_VISOR_STATUS_BYTES])
{
    uint8_t flags = (online ? JV_VISOR_STATUS_ONLINE : 0) | (open ? JV_VISOR_STATUS_OPEN : 0) |
                    (moving ? JV_VISOR_STATUS_MOVING : 0);
    if (moving && !(t->flags & JV_VISOR_STATUS_MOVING)) t->moving_since = now;
    uint32_t period = moving ? JV_VISOR_STATUS_MOVING_MS : JV_VISOR_STATUS_IDLE_MS;
    if (t->sent && flags == t->flags && now - t->sent_ms < period) return false;
    t->flags = flags;
    t->sent = true;
    t->sent_ms = now;
    uint32_t hold = 0;
    if (moving) {
        uint32_t elapsed = now - t->moving_since, bound = travel_ms + JV_VISOR_STATUS_MARGIN_MS;
        hold = elapsed < bound ? bound - elapsed : 0;
        if (hold < JV_VISOR_STATUS_MIN_HOLD_MS) hold = JV_VISOR_STATUS_MIN_HOLD_MS;
        if (hold > 2550) hold = 2550;
    }
    jv_visor_status_t s = {.boot = t->boot, .sequence = ++t->sequence, .flags = flags, .hold_ms = (uint16_t)hold};
    jv_visor_status_encode(out, &s);
    return true;
}

void jv_visor_status_rx_init(jv_visor_status_rx_t *r) { memset(r, 0, sizeof *r); }

bool jv_visor_status_rx_packet(jv_visor_status_rx_t *r, const uint8_t *data, size_t len, uint32_t now)
{
    jv_visor_status_t s;
    if (!jv_visor_status_decode(&s, data, len)) return false;
    /* The same start: only newer packets (they can come out of order). A new start: take it. */
    if (r->heard && s.boot == r->boot && (int32_t)(s.sequence - r->sequence) <= 0) return false;
    r->heard = true;
    r->boot = s.boot;
    r->sequence = s.sequence;
    r->flags = s.flags;
    r->heard_ms = now;
    r->until = now + s.hold_ms;
    return true;
}

bool jv_visor_status_rx_moving(const jv_visor_status_rx_t *r, uint32_t now)
{
    return r->heard && (r->flags & JV_VISOR_STATUS_MOVING) && (int32_t)(r->until - now) > 0;
}
