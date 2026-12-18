/* See sim_imu.h. SPDX-License-Identifier: Apache-2.0 */
#include "sim_imu.h"

#include <math.h>
#include <string.h>

#include "sim_port.h"

#define D2R 0.017453292519943295f
#define R2D 57.29577951308232f

static void qmul(const float a[4], const float b[4], float o[4])
{
    o[0] = a[0] * b[0] - a[1] * b[1] - a[2] * b[2] - a[3] * b[3];
    o[1] = a[0] * b[1] + a[1] * b[0] + a[2] * b[3] - a[3] * b[2];
    o[2] = a[0] * b[2] - a[1] * b[3] + a[2] * b[0] + a[3] * b[1];
    o[3] = a[0] * b[3] + a[1] * b[2] - a[2] * b[1] + a[3] * b[0];
}

/* World-from-head for the extension's angles (+ turn right, + nod down, + right ear down). */
static void q_from_pose(const float pose[3], float q[4])
{
    float qz[4] = {cosf(-pose[0] * D2R / 2), 0, 0, sinf(-pose[0] * D2R / 2)};
    float qx[4] = {cosf(-pose[1] * D2R / 2), sinf(-pose[1] * D2R / 2), 0, 0};
    float qy[4] = {cosf(pose[2] * D2R / 2), 0, sinf(pose[2] * D2R / 2), 0};
    float t[4];
    qmul(qz, qx, t);
    qmul(t, qy, q);
}

static float gauss(void)
{
    float u = ((float)(sim_random() % 1000000) + 0.5f) / 1000000.0f;
    float v = ((float)(sim_random() % 1000000) + 0.5f) / 1000000.0f;
    return sqrtf(-2.0f * logf(u)) * cosf(6.2831853f * v);
}

void sim_imu_init(sim_imu_t *s)
{
    memset(s, 0, sizeof *s);
    s->q_last[0] = 1;
}

void sim_imu_pose(sim_imu_t *s, float yaw, float pitch, float roll)
{
    s->pose_to[0] = yaw, s->pose_to[1] = pitch, s->pose_to[2] = roll;
}

void sim_imu_sample(sim_imu_t *s, uint32_t t, uint32_t now, float gyro[3], float accel[3])
{
    float span = (float)(now - s->from_ms), f = span > 0 ? (float)(t - s->from_ms) / span : 1;
    if (f > 1) f = 1;
    float p[3], q[4];
    for (int i = 0; i < 3; i++) p[i] = s->pose_from[i] + (s->pose_to[i] - s->pose_from[i]) * f;
    q_from_pose(p, q);
    float qc[4] = {s->q_last[0], -s->q_last[1], -s->q_last[2], -s->q_last[3]}, d[4];
    qmul(qc, q, d);                                  /* the rotation over this 10 ms, head frame */
    if (d[0] < 0) for (int i = 0; i < 4; i++) d[i] = -d[i];
    for (int i = 0; i < 3; i++) gyro[i] = 2.0f * d[i + 1] / 0.01f * R2D;
    float up[4] = {0, 0, 0, 1}, tq[4], a[4], qi[4] = {q[0], -q[1], -q[2], -q[3]};
    qmul(qi, up, tq);
    qmul(tq, q, a);                                  /* world up in the head frame */
    accel[0] = a[1], accel[1] = a[2], accel[2] = a[3];
    for (int i = 0; i < 3; i++) {                    /* the QMI8658's noise and leftover bias */
        if (s->bias[i] == 0) s->bias[i] = 0.15f * (2.0f * (float)(sim_random() % 1000) / 999.0f - 1.0f) + 1e-6f;
        s->bias[i] += 0.0005f * gauss();
        if (s->bias[i] > 0.15f) s->bias[i] = 0.15f;
        if (s->bias[i] < -0.15f) s->bias[i] = -0.15f;
        gyro[i] += s->bias[i] + 0.09f * gauss();
        accel[i] += 0.001f * gauss();
    }
    memcpy(s->q_last, q, sizeof s->q_last);
}

void sim_imu_step_done(sim_imu_t *s, uint32_t now)
{
    memcpy(s->pose_from, s->pose_to, sizeof s->pose_from);
    s->from_ms = now;
}
