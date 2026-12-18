/* See visor_ctl.h. SPDX-License-Identifier: Apache-2.0 */
#include "visor_ctl.h"

#include <math.h>
#include <stdlib.h>
#include <string.h>

#define SAVE_MS 750                     /* the receiver saves its speed this long after a change */
#define VISOR_DEG 46                    /* the visor's travel, reported as the angle limit */

static float clamp01(float x) { return x < 0 ? 0 : x > 1 ? 1 : x; }

static uint16_t pos_at(const visor_ctl_t *v, int side, float t)
{
    float c = v->cfg.closed[side], o = v->cfg.open[side];
    return (uint16_t)lroundf(c + (o - c) * clamp01(t));
}

/* Send both servos toward `goal` (0..1) so a full travel takes 10000 / speed ms. */
static void drive(visor_ctl_t *v, float goal, uint8_t speed)
{
    v->goal = goal;
    v->moving = true;
    v->loaded = false;
    for (int s = 0; s < 2; s++) {
        float span = fabsf((float)v->cfg.open[s] - (float)v->cfg.closed[s]);
        float sps = span * (float)speed / 10.0f;
        if (sps > VISOR_CTL_MAX_STEPS_S) sps = VISOR_CTL_MAX_STEPS_S;
        if (sps < 1) sps = 1;
        if (v->cfg.servo_goal) v->cfg.servo_goal(s, pos_at(v, s, goal), (uint16_t)lroundf(sps), v->cfg.user);
    }
}

void visor_ctl_init(visor_ctl_t *v, const visor_ctl_config_t *cfg, uint32_t now)
{
    memset(v, 0, sizeof *v);
    v->cfg = *cfg;
    v->speed = cfg->speed >= VISOR_CTL_SPEED_MIN && cfg->speed <= VISOR_CTL_SPEED_MAX ? cfg->speed
                                                                                       : VISOR_CTL_SPEED_DEFAULT;
    v->channel = 1;
    v->hop_at = now;
    v->last_tick = now;
}

uint8_t visor_ctl_channel(visor_ctl_t *v, uint32_t now)
{
    if (v->heard && (int32_t)(now - v->heard_at) > VISOR_CTL_HOLD_MS) v->heard = false;
    if (!v->heard && (int32_t)(now - v->hop_at) >= VISOR_CTL_HOLD_MS) {
        v->hop_at = now;
        v->channel = (uint8_t)(v->channel % 13 + 1);
    }
    return v->channel;
}

bool visor_ctl_packet(visor_ctl_t *v, const uint8_t *in, size_t len, uint8_t channel, uint32_t now,
                      uint8_t out[JV_SERVO_BYTES])
{
    jv_servo_msg_t m;
    if (channel != v->channel || !jv_servo_decode(&m, in, len) || m.channel != v->channel) return false;
    if (m.type < JV_SERVO_QUERY || (m.type > JV_SERVO_SET_ANGLE && m.type != JV_SERVO_SET_LIGHT)) return false;
    v->heard = true;
    v->heard_at = now;
    v->hop_at = now;
    bool fresh = m.session != v->last_session || m.sequence > v->last_sequence;
    if (fresh && m.type == JV_SERVO_SET_POSITION && m.position <= 1) {
        bool low = v->battery_mv && v->battery_mv < VISOR_CTL_LOW_MV;
        if (!low) {                                 /* low: not run, so a retry later can be */
            v->target = m.position;
            v->last_session = m.session;
            v->last_sequence = m.sequence;
            v->executed++;
            drive(v, (float)m.position, v->speed);
        }
    } else if (fresh && m.type == JV_SERVO_SET_SPEED && m.speed >= VISOR_CTL_SPEED_MIN && m.speed <= VISOR_CTL_SPEED_MAX) {
        if (m.speed != v->speed) {
            v->speed = m.speed;
            v->speed_dirty = true;
            v->speed_changed = now;
        }
        v->last_session = m.session;
        v->last_sequence = m.sequence;
    }
    jv_servo_msg_t r = {.session = m.session, .sequence = m.sequence, .type = JV_SERVO_STATE,
                        .position = v->target, .speed = v->speed, .moving = v->moving,
                        .angle_deg = (uint8_t)lroundf(v->travel * VISOR_DEG), .angle_limit_deg = VISOR_DEG,
                        .channel = v->channel,
                        .light = !v->moving && v->target == JV_SERVO_CLOSED ? JV_LIGHT_ON : JV_LIGHT_OFF};
    jv_servo_encode(out, &r);
    return true;
}

void visor_ctl_tick(visor_ctl_t *v, uint32_t now, const visor_servo_reading_t r[2], uint16_t battery_mv)
{
    uint32_t dt = now - v->last_tick;
    v->last_tick = now;
    if (dt > 100) dt = 100;
    v->battery_mv = battery_mv;
    (void)visor_ctl_channel(v, now);

    float sum = 0;
    int n = 0;
    bool arrived = true, loaded = false;
    for (int s = 0; r && s < 2; s++) {
        if (!r[s].ok) continue;
        float c = v->cfg.closed[s], o = v->cfg.open[s];
        sum += clamp01(((float)r[s].pos - c) / (o - c));
        n++;
        int goal = pos_at(v, s, v->goal);
        if (abs((int)r[s].pos - goal) > VISOR_CTL_ARRIVE_STEPS || r[s].moving) arrived = false;
        if (r[s].load > VISOR_CTL_BLOCK_LOAD || r[s].load < -VISOR_CTL_BLOCK_LOAD) loaded = true;
    }
    if (n) {
        v->travel = sum / (float)n;
        if (!v->known) {                            /* the first read-back: start from where it is */
            v->known = true;
            v->goal = v->travel;
            v->target = v->travel > 0.5f ? JV_SERVO_OPEN : JV_SERVO_CLOSED;
            arrived = true;
        }
    } else {                                        /* no read-back: by the travel time */
        float step = (float)dt * (float)v->speed / 10000.0f;
        if (v->travel < v->goal) v->travel = v->travel + step > v->goal ? v->goal : v->travel + step;
        if (v->travel > v->goal) v->travel = v->travel - step < v->goal ? v->goal : v->travel - step;
        arrived = v->travel == v->goal;
    }
    if (!v->moving) {
        v->loaded = false;
        return;
    }
    if (n && loaded) {
        if (!v->loaded) {
            v->loaded = true;
            v->loaded_since = now;
        } else if ((int32_t)(now - v->loaded_since) >= VISOR_CTL_BLOCK_MS) {
            v->blocked++;
            if (v->goal < 0.5f) {                   /* closing onto something: back off, open */
                v->target = JV_SERVO_OPEN;
                drive(v, 1.0f, VISOR_CTL_REOPEN_SPEED);
            } else {                                /* opening: stop where it is */
                for (int s = 0; s < 2; s++) {
                    if (v->cfg.servo_goal) v->cfg.servo_goal(s, pos_at(v, s, v->travel), 200, v->cfg.user);
                }
                v->goal = v->travel;
                v->moving = false;
            }
            return;
        }
    } else {
        v->loaded = false;
    }
    if (arrived) v->moving = false;
}

bool visor_ctl_speed_dirty(visor_ctl_t *v, uint32_t now)
{
    if (!v->speed_dirty || (int32_t)(now - v->speed_changed) < SAVE_MS) return false;
    v->speed_dirty = false;
    return true;
}

float visor_ctl_travel(const visor_ctl_t *v) { return v->travel; }

bool visor_ctl_moving(const visor_ctl_t *v) { return v->moving; }
