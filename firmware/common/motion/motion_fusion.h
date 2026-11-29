/*
 * Head-orientation fusion for the ear badge: 6-axis Mahony filter (gyro + accelerometer).
 * Plain C with no ESP-IDF dependency, so tests/host_test.c can run it on a PC.
 *
 * Frames
 *   device frame: the sugarat_imu frame (+X screen right edge, +Y screen top edge, +Z out of screen)
 *   head frame:   x right, y forward, z up (protocol/PROTOCOL.md)
 *   world frame:  z up; yaw is arbitrary and drifts slowly (there is no magnetometer)
 *
 * The quaternion q (w, x, y, z) rotates head-frame vectors into the world frame.
 * SPDX-License-Identifier: Apache-2.0
 */
#pragma once

#include <stdbool.h>

#ifdef __cplusplus
extern "C" {
#endif

/* Head axis i = sign(map[i]) * device axis |map[i]| (1 = X, 2 = Y, 3 = Z). */
typedef struct {
    signed char map[3];
} motion_mount_t;

/* Right ear, screen facing out, screen top edge up: head x = dev Z, head y = dev X, head z = dev Y. */
#define MOTION_MOUNT_RIGHT_EAR ((motion_mount_t){{3, 1, 2}})
/* Left ear, screen facing out, screen top edge up. */
#define MOTION_MOUNT_LEFT_EAR ((motion_mount_t){{-3, -1, 2}})

typedef struct {
    float q[4];        /* w, x, y, z */
    float kp, ki;      /* Mahony gains */
    float ib[3];       /* integral feedback (rad/s) */
    bool started;
} motion_fusion_t;

/* True when the map is a proper rotation (each axis used once, determinant +1). */
bool motion_mount_valid(motion_mount_t m);

/* out = M * in, with the axis map above. */
void motion_mount_apply(motion_mount_t m, const float in[3], float out[3]);

void motion_fusion_init(motion_fusion_t *f);

/*
 * One step. gyro_dps and accel_g are in the head frame; dt in seconds.
 * still: the sensor is at rest; the gyro is then not integrated (stops yaw creeping),
 * while the accelerometer keeps correcting pitch and roll.
 */
void motion_fusion_update(motion_fusion_t *f, const float gyro_dps[3], const float accel_g[3], float dt,
                          bool still);

#ifdef __cplusplus
}
#endif
