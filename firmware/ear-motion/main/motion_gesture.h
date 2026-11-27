/*
 * Nod and head-shake detection from head-frame angular rate.
 * Plain C, no ESP-IDF dependency (tested on a PC by tests/host_test.c).
 *
 * nod:   pitch rate (about head x) swings past +threshold and -threshold within the window
 *        while yaw stays calm: a quick down-up (or up-down) dip.
 * shake: yaw rate (about head z) changes sign at least three times above threshold within the
 *        window: left-right-left or right-left-right.
 * SPDX-License-Identifier: Apache-2.0
 */
#pragma once

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef enum {
    MOTION_GESTURE_NONE = 0,
    MOTION_GESTURE_NOD = 1,
    MOTION_GESTURE_SHAKE = 2,
    MOTION_GESTURE_RECENTER = 3,   /* from the touch screen (long press), not from motion */
} motion_gesture_t;

typedef struct {
    float nod_dps;          /* pitch-rate threshold */
    float shake_dps;        /* yaw-rate threshold */
    uint32_t window_ms;     /* the whole gesture must fit in this window */
    uint32_t cooldown_ms;   /* quiet time after a gesture */
    /* state */
    int8_t pitch_sign, yaw_sign;
    uint8_t pitch_swings, yaw_swings;
    uint32_t pitch_t0, yaw_t0, last_ms;
    float pitch_peak, yaw_peak;
    int has_last;
} motion_gesture_detector_t;

void motion_gesture_init(motion_gesture_detector_t *d);

/* Feed one sample (head-frame rates in deg/s, monotonic time in ms). Returns a gesture or NONE. */
motion_gesture_t motion_gesture_update(motion_gesture_detector_t *d, const float gyro_dps[3], uint32_t now_ms);

#ifdef __cplusplus
}
#endif
