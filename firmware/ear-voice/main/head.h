/*
 * The left badge's head tracking: IMU samples (head frame) -> the shared fusion and nod / shake
 * detector (firmware/common/motion), the latest pose for programs (imu()) and gestures for
 * programs (on("gesture")) and Jarvis (gesture messages: standing instructions on nod / shake).
 *
 * Fed by imu.c on the badge (sugarat_imu, 100 Hz) and by the web simulator from its head pose.
 * Portable: no ESP-IDF. SPDX-License-Identifier: Apache-2.0
 */
#pragma once

#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef struct {
    float pitch, roll, yaw;      /* degrees: + nod down, + right ear down, + turn right (yaw drifts slowly) */
    float gyro[3];               /* head frame, deg/s: x right, y forward, z up */
    float accel[3];              /* head frame, g */
    bool still;
    uint32_t at_ms;              /* the sample's time */
} head_state_t;

void head_init(void);
/* One sample (head frame), dt in seconds; still: the sensor is at rest (bias learned, rates small). */
void head_sample(const float gyro_dps[3], const float accel_g[3], float dt, bool still, uint32_t now_ms);
/* The latest, false before the first sample. Any task. */
bool head_get(head_state_t *out);
/* Called (on the sampling task) with "nod" or "shake". */
void head_on_gesture(void (*cb)(const char *name));

#ifdef __cplusplus
}
#endif
