/* See jv_head_pose.h. SPDX-License-Identifier: Apache-2.0 */
#include "jv_head_pose.h"

#include <math.h>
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

static void put16(uint8_t *p, float v, float scale)
{
    float s = roundf(v * scale);
    int16_t i = s > 32767.0f ? 32767 : s < -32768.0f ? -32768 : (int16_t)s;
    p[0] = (uint8_t)(uint16_t)i;
    p[1] = (uint8_t)((uint16_t)i >> 8);
}

static float get16(const uint8_t *p, float scale)
{
    return (float)(int16_t)(uint16_t)(p[0] | p[1] << 8) / scale;
}

static float wrap180(float a)
{
    a = fmodf(a + 180.0f, 360.0f);
    if (a < 0) a += 360.0f;
    return a - 180.0f;
}

void jv_head_pose_encode(uint8_t out[JV_HEAD_POSE_BYTES], const jv_head_pose_t *p)
{
    put32(out, JV_HEAD_POSE_MAGIC);
    put32(out + 4, p->sequence);
    put16(out + 8, wrap180(p->yaw), 100.0f);
    put16(out + 10, p->pitch, 100.0f);
    put16(out + 12, p->yaw_rate, 10.0f);
    put16(out + 14, p->pitch_rate, 10.0f);
}

bool jv_head_pose_decode(jv_head_pose_t *p, const uint8_t *data, size_t len)
{
    if (len != JV_HEAD_POSE_BYTES || get32(data) != JV_HEAD_POSE_MAGIC) return false;
    p->sequence = get32(data + 4);
    p->yaw = get16(data + 8, 100.0f);
    p->pitch = get16(data + 10, 100.0f);
    p->yaw_rate = get16(data + 12, 10.0f);
    p->pitch_rate = get16(data + 14, 10.0f);
    return true;
}

/* A right turn is a negative turn about z (up); a nod down a negative turn about x (right). */
void jv_head_pose_rates(const float gyro[3], float *yaw_rate, float *pitch_rate)
{
    *yaw_rate = -gyro[2];
    *pitch_rate = -gyro[0];
}

void jv_head_pose_tx_init(jv_head_pose_tx_t *t, uint32_t now)
{
    t->sequence = 0;
    t->next = now;
}

bool jv_head_pose_tx(jv_head_pose_tx_t *t, uint32_t now, float yaw, float pitch, const float gyro[3], uint32_t at,
                     uint8_t out[JV_HEAD_POSE_BYTES])
{
    if ((int32_t)(now - t->next) < 0) return false;
    if ((uint32_t)(now - at) > 100) return false;               /* no fresh sample: say nothing */
    t->next = now + JV_HEAD_POSE_PERIOD_MS;
    jv_head_pose_t p = {.sequence = ++t->sequence, .yaw = yaw, .pitch = pitch};
    jv_head_pose_rates(gyro, &p.yaw_rate, &p.pitch_rate);
    jv_head_pose_encode(out, &p);
    return true;
}

void jv_head_pose_rx_init(jv_head_pose_rx_t *r) { memset(r, 0, sizeof *r); }

bool jv_head_pose_rx_packet(jv_head_pose_rx_t *r, const uint8_t *data, size_t len, uint32_t now)
{
    jv_head_pose_t p;
    if (!jv_head_pose_decode(&p, data, len)) return false;
    /* Newer only; a restarted badge counts from 1 again, so a big step back is a new sender. */
    if (r->have && (int32_t)(p.sequence - r->last.sequence) <= 0 && r->last.sequence - p.sequence < 50 &&
        (int32_t)(now - r->at) < JV_HEAD_POSE_STALE_MS) {
        return true;
    }
    r->have = true;
    r->last = p;
    r->at = now;
    return true;
}

bool jv_head_pose_rx_get(const jv_head_pose_rx_t *r, uint32_t now, float *yaw, float *pitch)
{
    if (!r->have) {
        *yaw = *pitch = 0;
        return false;
    }
    int32_t age = (int32_t)(now - r->at);       /* a packet may be stamped a moment after this tick */
    if (age < 0) age = 0;
    if (age >= JV_HEAD_POSE_STALE_MS) {
        *yaw = r->last.yaw;
        *pitch = r->last.pitch;
        return false;
    }
    float ahead = (float)(age > JV_HEAD_POSE_AHEAD_MS ? JV_HEAD_POSE_AHEAD_MS : age) / 1000.0f;
    *yaw = wrap180(r->last.yaw + r->last.yaw_rate * ahead);
    *pitch = r->last.pitch + r->last.pitch_rate * ahead;
    return true;
}
