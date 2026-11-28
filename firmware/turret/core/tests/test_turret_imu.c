/*
 * Host tests for turret_imu.c: a board tilted 2.5 deg on the stage with a gyro bias of a few
 * deg/s. The bias is learned from a still second and followed slowly; a slow turn is not taken
 * for a bias; the turn round the yaw axis finds the tilt, and is refused when the head moved
 * during it; a saved calibration comes back.   bash tests/run.sh
 * SPDX-License-Identifier: Apache-2.0
 */
#include <math.h>
#include <stdio.h>
#include <string.h>

#include "turret_imu.h"

static int fails, checks;
#define CHECK(c, ...)                                         \
    do {                                                      \
        checks++;                                             \
        if (!(c)) {                                           \
            fails++;                                          \
            printf("FAIL %s:%d  ", __FILE__, __LINE__);       \
            printf(__VA_ARGS__);                              \
            printf("\n");                                     \
        }                                                     \
    } while (0)

#define D2R 0.017453292519943295f
static float BIAS[3] = {1.7f, -2.2f, 0.9f};
static float Q[9];                 /* stage -> board */
static unsigned rnd = 12345;

static float gauss(void)
{
    float s = 0;
    for (int i = 0; i < 12; i++) {
        rnd = rnd * 1103515245u + 12345u;
        s += (float)((rnd >> 8) & 0xffff) / 65536.0f;
    }
    return s - 6.0f;
}

/* The board tilted `tilt` deg about an axis in the stage's plane at `dir` deg, twisted `twist`. */
static void make_board(float tilt, float dir, float twist)
{
    float ux = cosf(dir * D2R), uy = sinf(dir * D2R), c = cosf(tilt * D2R), s = sinf(tilt * D2R);
    float T[9] = {c + ux * ux * (1 - c), ux * uy * (1 - c), uy * s,
                  ux * uy * (1 - c), c + uy * uy * (1 - c), -ux * s,
                  -uy * s, ux * s, c};
    float ct = cosf(twist * D2R), st = sinf(twist * D2R);
    float Z[9] = {ct, -st, 0, st, ct, 0, 0, 0, 1};
    for (int i = 0; i < 3; i++)                                   /* Q = (T Z)^T: stage -> board */
        for (int j = 0; j < 3; j++) {
            float v = 0;
            for (int k = 0; k < 3; k++) v += T[j * 3 + k] * Z[k * 3 + i];
            Q[i * 3 + j] = v;
        }
}

static void to_board(const float v[3], float o[3])
{
    for (int i = 0; i < 3; i++) o[i] = Q[i * 3] * v[0] + Q[i * 3 + 1] * v[1] + Q[i * 3 + 2] * v[2];
}

static turret_imu_t imu;
static float yaw;                   /* the yaw servo, read back */

/* One sample: the stage turns at w (deg/s, stage frame), the head adds hw, gravity up. */
static bool sample(const float w[3], bool servos_still, float og[3], float oa[3])
{
    float g[3], a[3], up[3] = {0, 0, 1};
    to_board(w, g);
    to_board(up, a);
    for (int i = 0; i < 3; i++) {
        g[i] += BIAS[i] + 0.09f * gauss();
        a[i] += 0.001f * gauss();
    }
    return turret_imu_sample(&imu, g, a, yaw, servos_still, 0.01f, og, oa);
}

static void still(int n)
{
    float z[3] = {0, 0, 0}, og[3], oa[3];
    for (int i = 0; i < n; i++) sample(z, true, og, oa);
}

/* A turn of +360 deg at 200 deg/s (+ yaw = - z), with the head turning at head_rate about z too. */
static void turn(float head_rate)
{
    float og[3], oa[3];
    for (int i = 0; i < 180; i++) {
        yaw += 2.0f;
        if (yaw > 180) yaw -= 360;
        float w[3] = {0.3f * head_rate, 0, -200.0f + head_rate};
        sample(w, false, og, oa);
    }
}

int main(void)
{
    make_board(2.5f, 40.0f, 0.6f);
    turret_imu_init(&imu, NULL);
    CHECK(turret_imu_state(&imu) == TURRET_IMU_RAW, "raw at first");

    /* a steady 10 deg/s head turn first: over the first-bias limit, so not taken for a bias */
    float og[3], oa[3], w10[3] = {0, 0, 10};
    for (int i = 0; i < 150; i++) sample(w10, true, og, oa);
    CHECK(!imu.learned, "a 10 deg/s turn is not a bias");

    still(100);
    CHECK(imu.learned && imu.dirty, "one still second: bias learned, to be saved");
    float e = 0;
    for (int i = 0; i < 3; i++) e = fmaxf(e, fabsf(imu.cal.bias[i] - BIAS[i]));
    CHECK(e < 0.05f, "bias within 0.05 deg/s (%.3f)", e);

    /* the servos moving: no window */
    unsigned w0 = imu.windows;
    for (int i = 0; i < 150; i++) {
        float z[3] = {0, 0, 0};
        sample(z, false, og, oa);
    }
    CHECK(imu.windows == w0, "no still second while the servos move");

    /* the bias wanders with temperature: followed slowly; a slow turn of 1.5 deg/s is not followed */
    BIAS[0] += 0.3f;
    for (int k = 0; k < 30; k++) still(100);
    CHECK(fabsf(imu.cal.bias[0] - BIAS[0]) < 0.03f, "a wandering bias is followed (%.3f vs %.3f)",
          imu.cal.bias[0], BIAS[0]);
    float before = imu.cal.bias[2], w15[3] = {0, 0, 1.5f};
    for (int i = 0; i < 1000; i++) sample(w15, true, og, oa);
    CHECK(fabsf(imu.cal.bias[2] - before) < 0.01f, "a slow 1.5 deg/s turn is not taken for bias");

    /* the head moving during the turn: refused */
    turret_imu_spin_begin(&imu);
    turn(40.0f);
    CHECK(!turret_imu_spin_end(&imu) && !imu.cal.has_axis, "head moving: the turn is refused");

    /* a clean turn: the tilt is found */
    turret_imu_spin_begin(&imu);
    turn(0);
    CHECK(turret_imu_spin_end(&imu) && imu.cal.has_axis, "a clean turn is taken");
    float up[3] = {0, 0, 1}, truth[3];
    to_board(up, truth);
    float dot = truth[0] * imu.cal.axis[0] + truth[1] * imu.cal.axis[1] + truth[2] * imu.cal.axis[2];
    float off = acosf(fminf(1.0f, dot)) / D2R;
    CHECK(off < 0.2f, "the yaw axis within 0.2 deg of the truth (%.3f; the tilt is 2.5)", off);
    CHECK(turret_imu_state(&imu) == TURRET_IMU_ALIGNED, "aligned");

    /* corrected: a head nod (stage x) reads as x, not leaking into z */
    float nod[3] = {50, 0, 0};
    sample(nod, true, og, oa);
    CHECK(fabsf(og[0] - 50) < 0.6f && fabsf(og[2]) < 0.6f, "a nod after alignment: x %.2f, z %.2f", og[0], og[2]);
    turret_imu_t raw;
    turret_imu_init(&raw, NULL);
    raw.cal = imu.cal;
    raw.cal.has_axis = 0;
    raw.R[0] = raw.R[4] = raw.R[8] = 1;
    float g[3], a[3], up2[3] = {0, 0, 1};
    to_board(nod, g);
    to_board(up2, a);
    for (int i = 0; i < 3; i++) g[i] += BIAS[i];
    float rg[3], ra[3];
    turret_imu_sample(&raw, g, a, yaw, true, 0.01f, rg, ra);
    CHECK(fabsf(rg[2]) > 1.0f, "without it the nod leaks %.2f deg/s into yaw", rg[2]);

    /* saved and loaded */
    turret_imu_cal_t saved = imu.cal;
    turret_imu_t again;
    turret_imu_init(&again, &saved);
    CHECK(again.cal.has_axis && again.cal.has_bias && !again.learned &&
              turret_imu_state(&again) == TURRET_IMU_RAW && fabsf(again.R[8] - imu.R[8]) < 1e-6f,
          "a saved calibration comes back (the bias is measured again each boot)");
    saved.axis[2] = 0.5f;
    turret_imu_init(&again, &saved);
    CHECK(!again.cal.has_axis, "a nonsense saved axis is dropped");

    printf("%d/%d turret IMU checks ok\n", checks - fails, checks);
    return fails != 0;
}
