/* A simulated QMI8658 for a badge in the web simulator: from the head pose the page sets (yaw,
   pitch, roll in degrees), 100 Hz head-frame gyro (deg/s) and accelerometer (g) samples with the
   sensor's noise and its leftover gyro bias, as right_badge.c does for the right ear.
   SPDX-License-Identifier: Apache-2.0 */
#pragma once
#include <stdbool.h>
#include <stdint.h>

typedef struct {
    float pose_from[3], pose_to[3];
    uint32_t from_ms;
    float q_last[4];
    float bias[3];
} sim_imu_t;

void sim_imu_init(sim_imu_t *s);
void sim_imu_pose(sim_imu_t *s, float yaw, float pitch, float roll);
/* The sample at time t (ms) between the last step (from_ms) and now: the pose moves linearly. */
void sim_imu_sample(sim_imu_t *s, uint32_t t, uint32_t now, float gyro[3], float accel[3]);
/* At the end of a step: the pose now is where the next one starts. */
void sim_imu_step_done(sim_imu_t *s, uint32_t now);
