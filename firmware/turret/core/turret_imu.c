/* See turret_imu.h. SPDX-License-Identifier: Apache-2.0 */
#include "turret_imu.h"

#include <math.h>
#include <string.h>

#define STILL_GYRO_STD 0.25f      /* deg/s: a still sensor's noise is ~0.1 */
#define STILL_ACCEL_STD 0.01f     /* g */
#define FIRST_GYRO_MAX 8.0f       /* deg/s: no bias is this large; above it something turns */
#define NEXT_GYRO_MAX 3.0f        /* deg/s off the bias: something turns */
#define FOLLOW_MAX 0.5f           /* deg/s: a later still second this far off is not believed */
#define FOLLOW_GAIN 0.1f
#define SPIN_RATE_MIN 30.0f       /* deg/s of the yaw servo for a sample to count */
#define SPIN_MATCH 0.08f          /* gyro and encoder rates agree within 8% */
#define MAX_TILT_DEG 15.0f        /* a board further off than this is mounted wrong, not tilted */

static void set_axis(turret_imu_t *m, const float a[3])
{
    /* The smallest rotation taking a (board frame) to +z (stage frame): Rodrigues. */
    float v[3] = {a[1], -a[0], 0};          /* a x z */
    float c = a[2];
    float k = 1.0f / (1.0f + c);
    float vx[9] = {0, -v[2], v[1], v[2], 0, -v[0], -v[1], v[0], 0}, vx2[9];
    for (int i = 0; i < 3; i++)
        for (int j = 0; j < 3; j++) {
            float s = 0;
            for (int l = 0; l < 3; l++) s += vx[i * 3 + l] * vx[l * 3 + j];
            vx2[i * 3 + j] = s;
        }
    for (int i = 0; i < 9; i++) m->R[i] = (i % 4 == 0 ? 1.0f : 0.0f) + vx[i] + k * vx2[i];
}

void turret_imu_init(turret_imu_t *m, const turret_imu_cal_t *saved)
{
    memset(m, 0, sizeof *m);
    m->R[0] = m->R[4] = m->R[8] = 1;
    if (saved) {
        m->cal = *saved;
        float n = sqrtf(saved->axis[0] * saved->axis[0] + saved->axis[1] * saved->axis[1] +
                        saved->axis[2] * saved->axis[2]);
        if (saved->has_axis && n > 0.9f && n < 1.1f && saved->axis[2] / n > cosf(MAX_TILT_DEG * 0.0174533f)) {
            float a[3] = {saved->axis[0] / n, saved->axis[1] / n, saved->axis[2] / n};
            set_axis(m, a);
        } else {
            m->cal.has_axis = 0;
        }
        for (int i = 0; i < 3; i++) {
            if (!isfinite(m->cal.bias[i]) || fabsf(m->cal.bias[i]) > FIRST_GYRO_MAX) m->cal.has_bias = 0;
        }
        if (!m->cal.has_bias) memset(m->cal.bias, 0, sizeof m->cal.bias);
    }
}

static void window_reset(turret_imu_t *m)
{
    m->n = 0;
    memset(m->gs, 0, sizeof m->gs);
    memset(m->gq, 0, sizeof m->gq);
    memset(m->as, 0, sizeof m->as);
    memset(m->aq, 0, sizeof m->aq);
}

/* A full still second: its mean gyro is the bias. */
static void window_done(turret_imu_t *m)
{
    float mean[3];
    for (int i = 0; i < 3; i++) {
        mean[i] = (float)(m->gs[i] / m->n);
        float gv = (float)(m->gq[i] / m->n) - mean[i] * mean[i];
        float am = (float)(m->as[i] / m->n), av = (float)(m->aq[i] / m->n) - am * am;
        if (gv > STILL_GYRO_STD * STILL_GYRO_STD || av > STILL_ACCEL_STD * STILL_ACCEL_STD) return;
    }
    m->windows++;
    if (!m->learned) {
        memcpy(m->cal.bias, mean, sizeof mean);
        m->cal.has_bias = 1;
        m->learned = true;
        m->dirty = true;
        return;
    }
    for (int i = 0; i < 3; i++) {
        if (fabsf(mean[i] - m->cal.bias[i]) > FOLLOW_MAX) return;   /* a slow turn, not a bias */
    }
    for (int i = 0; i < 3; i++) m->cal.bias[i] += FOLLOW_GAIN * (mean[i] - m->cal.bias[i]);
}

bool turret_imu_sample(turret_imu_t *m, const float raw_g[3], const float raw_a[3], float servo_yaw,
                       bool servos_still, float dt, float out_g[3], float out_a[3])
{
    float g[3], an = 0;
    for (int i = 0; i < 3; i++) {
        g[i] = raw_g[i] - m->cal.bias[i];
        an += raw_a[i] * raw_a[i];
    }
    an = sqrtf(an);
    float gm = sqrtf(g[0] * g[0] + g[1] * g[1] + g[2] * g[2]);

    /* the still window, on raw readings (the bias is their mean) */
    bool calm = servos_still && !m->spinning && an > 0.97f && an < 1.03f &&
                gm < (m->learned ? NEXT_GYRO_MAX : FIRST_GYRO_MAX);
    if (!calm) {
        window_reset(m);
    } else {
        for (int i = 0; i < 3; i++) {
            m->gs[i] += raw_g[i];
            m->gq[i] += (double)raw_g[i] * raw_g[i];
            m->as[i] += raw_a[i];
            m->aq[i] += (double)raw_a[i] * raw_a[i];
        }
        if (++m->n >= TURRET_IMU_WINDOW) {
            window_done(m);
            window_reset(m);
        }
    }

    /* the alignment turn: the gyro's direction while it agrees with the yaw encoder */
    if (m->spinning && m->have_last && dt > 0) {
        float d = servo_yaw - m->last_yaw;
        while (d > 180) d -= 360;
        while (d < -180) d += 360;
        float rate = d / dt;
        if (fabsf(rate) >= SPIN_RATE_MIN) {
            if (fabsf(gm - fabsf(rate)) <= SPIN_MATCH * fabsf(rate)) {
                for (int i = 0; i < 3; i++) m->spin_sum[i] += -g[i] / rate;   /* + yaw (right) = - z */
                m->spin_ok++;
            } else {
                m->spin_bad++;
            }
        }
    }
    m->last_yaw = servo_yaw;
    m->have_last = true;

    for (int i = 0; i < 3; i++) {
        out_g[i] = m->R[i * 3] * g[0] + m->R[i * 3 + 1] * g[1] + m->R[i * 3 + 2] * g[2];
        out_a[i] = m->R[i * 3] * raw_a[0] + m->R[i * 3 + 1] * raw_a[1] + m->R[i * 3 + 2] * raw_a[2];
    }
    return servos_still && out_g[0] * out_g[0] + out_g[1] * out_g[1] + out_g[2] * out_g[2] < 9.0f;
}

void turret_imu_spin_begin(turret_imu_t *m)
{
    m->spinning = true;
    m->spin_ok = m->spin_bad = 0;
    memset(m->spin_sum, 0, sizeof m->spin_sum);
    window_reset(m);
}

void turret_imu_spin_abort(turret_imu_t *m) { m->spinning = false; }

bool turret_imu_spin_end(turret_imu_t *m)
{
    m->spinning = false;
    if (m->spin_ok < TURRET_IMU_SPIN_MIN || m->spin_bad > m->spin_ok / 2) return false;
    double n = sqrt(m->spin_sum[0] * m->spin_sum[0] + m->spin_sum[1] * m->spin_sum[1] +
                    m->spin_sum[2] * m->spin_sum[2]);
    if (n <= 0) return false;
    float a[3] = {(float)(m->spin_sum[0] / n), (float)(m->spin_sum[1] / n), (float)(m->spin_sum[2] / n)};
    if (a[2] < cosf(MAX_TILT_DEG * 0.0174533f)) return false;
    memcpy(m->cal.axis, a, sizeof a);
    m->cal.has_axis = 1;
    set_axis(m, a);
    m->dirty = true;
    return true;
}

turret_imu_state_t turret_imu_state(const turret_imu_t *m)
{
    if (m->cal.has_axis && m->learned) return TURRET_IMU_ALIGNED;
    return m->learned ? TURRET_IMU_BIAS : TURRET_IMU_RAW;
}
