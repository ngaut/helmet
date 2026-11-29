/* See motion_gesture.h. SPDX-License-Identifier: Apache-2.0 */
#include "motion_gesture.h"

#include <math.h>

void motion_gesture_init(motion_gesture_detector_t *d)
{
    d->nod_dps = 80.0f;
    d->shake_dps = 110.0f;
    d->window_ms = 900;
    d->cooldown_ms = 900;
    d->pitch_sign = d->yaw_sign = 0;
    d->pitch_swings = d->yaw_swings = 0;
    d->pitch_t0 = d->yaw_t0 = 0;
    d->pitch_peak = d->yaw_peak = 0.0f;
    d->last_ms = 0;
    d->has_last = 0;
}

/* Counts threshold crossings of alternating sign on one axis. Returns the swing count. */
static uint8_t track(float rate, float thr, uint32_t now, uint32_t window, int8_t *sign, uint8_t *swings,
                     uint32_t *t0, float *peak)
{
    if (*swings && now - *t0 > window) {      /* too slow: start over */
        *swings = 0;
        *sign = 0;
        *peak = 0.0f;
    }
    float a = fabsf(rate);
    *peak *= 0.98f;                           /* about 0.35 s half-life at 100 Hz */
    if (a > *peak) {
        *peak = a;
    }
    if (a < thr) {
        return *swings;
    }
    int8_t s = rate > 0 ? 1 : -1;
    if (s != *sign) {
        if (*swings == 0) {
            *t0 = now;
        }
        *sign = s;
        (*swings)++;
    }
    return *swings;
}

motion_gesture_t motion_gesture_update(motion_gesture_detector_t *d, const float g[3], uint32_t now)
{
    if (d->has_last && now - d->last_ms < d->cooldown_ms) {
        d->pitch_swings = d->yaw_swings = 0;
        d->pitch_sign = d->yaw_sign = 0;
        d->pitch_peak = d->yaw_peak = 0.0f;
        return MOTION_GESTURE_NONE;
    }
    uint8_t ys = track(g[2], d->shake_dps, now, d->window_ms, &d->yaw_sign, &d->yaw_swings, &d->yaw_t0,
                       &d->yaw_peak);
    uint8_t ps = track(g[0], d->nod_dps, now, d->window_ms, &d->pitch_sign, &d->pitch_swings, &d->pitch_t0,
                       &d->pitch_peak);
    motion_gesture_t out = MOTION_GESTURE_NONE;
    if (ys >= 3) {
        out = MOTION_GESTURE_SHAKE;
    } else if (ps >= 2 && d->yaw_peak < 0.6f * d->pitch_peak) {
        out = MOTION_GESTURE_NOD;
    }
    if (out != MOTION_GESTURE_NONE) {
        d->last_ms = now;
        d->has_last = 1;
        d->pitch_swings = d->yaw_swings = 0;
        d->pitch_sign = d->yaw_sign = 0;
        d->pitch_peak = d->yaw_peak = 0.0f;
    }
    return out;
}
