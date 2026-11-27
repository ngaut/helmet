/*
 * PC test for the fusion and gesture code (no ESP-IDF needed):
 *   cc -O2 -Imain tests/host_test.c main/motion_fusion.c main/motion_gesture.c main/motion_packet.c -lm
 *
 * It simulates a head moving through known poses, feeds the badge-frame IMU readings a
 * right-ear badge would see, and prints the pose packets as hex so tests/check_packets.py can
 * decode them exactly like the browser extension does.
 * SPDX-License-Identifier: Apache-2.0
 */
#include <math.h>
#include <stdio.h>
#include <string.h>

#include "motion_fusion.h"
#include "motion_gesture.h"
#include "motion_packet.h"

#define D2R 0.017453292519943295
#define DT 0.01

static int fails;
#define CHECK(name, cond)                                         \
    do {                                                          \
        if (cond) {                                               \
            printf("  ok  %s\n", name);                           \
        } else {                                                  \
            printf("  FAIL %s\n", name);                          \
            fails++;                                              \
        }                                                         \
    } while (0)

/* Head pose as yaw (turn right +), pitch (nod down +), roll (right ear down +), degrees. */
typedef struct { double yaw, pitch, roll; } pose_t;

static void qmul(const double a[4], const double b[4], double o[4])
{
    o[0] = a[0] * b[0] - a[1] * b[1] - a[2] * b[2] - a[3] * b[3];
    o[1] = a[0] * b[1] + a[1] * b[0] + a[2] * b[3] - a[3] * b[2];
    o[2] = a[0] * b[2] - a[1] * b[3] + a[2] * b[0] + a[3] * b[1];
    o[3] = a[0] * b[3] + a[1] * b[2] - a[2] * b[1] + a[3] * b[0];
}

/* head -> world, R = Rz(yawLeft) * Rx(pitchUp) * Ry(rollRight): the extension's convention. */
static void pose_q(pose_t p, double q[4])
{
    double z = -p.yaw * D2R / 2, x = -p.pitch * D2R / 2, y = p.roll * D2R / 2;
    double qz[4] = {cos(z), 0, 0, sin(z)}, qx[4] = {cos(x), sin(x), 0, 0}, qy[4] = {cos(y), 0, sin(y), 0};
    double t[4];
    qmul(qz, qx, t);
    qmul(t, qy, q);
}

/* Inverse of the right-ear mount: device = M^T * head (head x = dev Z, head y = dev X, head z = dev Y). */
static void head_to_dev(const double h[3], float d[3])
{
    d[0] = (float)h[1];
    d[1] = (float)h[2];
    d[2] = (float)h[0];
}

/* Angular rate (head frame, deg/s) between two orientations dt apart. */
static void body_rate(const double q0[4], const double q1[4], double dt, double w[3])
{
    double c[4] = {q0[0], -q0[1], -q0[2], -q0[3]}, d[4];
    qmul(c, q1, d);
    if (d[0] < 0) {
        for (int i = 0; i < 4; i++) d[i] = -d[i];
    }
    double s = sqrt(d[1] * d[1] + d[2] * d[2] + d[3] * d[3]);
    double ang = 2 * atan2(s, d[0]);
    for (int i = 0; i < 3; i++) {
        w[i] = s > 1e-12 ? d[i + 1] / s * ang / dt / D2R : 0;
    }
}

/* Gravity reaction (what an accelerometer at rest reads) in the head frame: R^T * (0,0,1). */
static void up_in_head(const double q[4], double u[3])
{
    double w = q[0], x = q[1], y = q[2], z = q[3];
    u[0] = 2 * (x * z - w * y);
    u[1] = 2 * (y * z + w * x);
    u[2] = w * w - x * x - y * y + z * z;
}

typedef struct {
    motion_fusion_t f;
    motion_gesture_detector_t g;
    motion_mount_t mount;
    uint16_t seq;
    double t;
    int gestures[4];
    double q[4];
    float gyro_head[3], accel_head[3];
} sim_t;

/* Run the badge pipeline for one 10 ms step while the head moves to pose p. */
static void step(sim_t *s, pose_t p, int still)
{
    double qn[4], w[3], u[3];
    pose_q(p, qn);
    body_rate(s->q, qn, DT, w);
    memcpy(s->q, qn, sizeof qn);
    up_in_head(qn, u);
    float gd[3], ad[3];
    head_to_dev(w, gd);
    head_to_dev(u, ad);
    /* the firmware path: device frame -> mount -> fusion / gestures */
    motion_mount_apply(s->mount, gd, s->gyro_head);
    motion_mount_apply(s->mount, ad, s->accel_head);
    motion_fusion_update(&s->f, s->gyro_head, s->accel_head, DT, still);
    motion_gesture_t gst = motion_gesture_update(&s->g, s->gyro_head, (uint32_t)(s->t * 1000));
    if (gst) s->gestures[gst]++;
    s->t += DT;
}

static void emit(sim_t *s, const char *label)
{
    uint8_t pkt[MOTION_POSE_PACKET_LEN];
    motion_pose_pack(pkt, s->seq++, s->f.q, s->gyro_head, s->accel_head);
    printf("PKT %s ", label);
    for (int i = 0; i < MOTION_POSE_PACKET_LEN; i++) printf("%02x", pkt[i]);
    printf("\n");
}

static void hold(sim_t *s, pose_t p, double secs, int still)
{
    for (int i = 0; i < (int)(secs / DT); i++) step(s, p, still);
}

/* Move smoothly (cosine ease) from a to b over secs. */
static void move(sim_t *s, pose_t a, pose_t b, double secs)
{
    int n = (int)(secs / DT);
    for (int i = 1; i <= n; i++) {
        double k = 0.5 - 0.5 * cos(M_PI * i / n);
        pose_t p = {a.yaw + (b.yaw - a.yaw) * k, a.pitch + (b.pitch - a.pitch) * k, a.roll + (b.roll - a.roll) * k};
        step(s, p, 0);
    }
}

static void sim_init(sim_t *s, pose_t start)
{
    memset(s, 0, sizeof *s);
    motion_fusion_init(&s->f);
    motion_gesture_init(&s->g);
    s->mount = MOTION_MOUNT_RIGHT_EAR;
    pose_q(start, s->q);
}

int main(void)
{
    printf("mount maps\n");
    CHECK("right-ear map is a rotation", motion_mount_valid(MOTION_MOUNT_RIGHT_EAR));
    CHECK("left-ear map is a rotation", motion_mount_valid(MOTION_MOUNT_LEFT_EAR));
    CHECK("a mirror map is rejected", !motion_mount_valid((motion_mount_t){{1, 2, -3}}));
    CHECK("a repeated axis is rejected", !motion_mount_valid((motion_mount_t){{1, 1, 3}}));

    sim_t s;
    pose_t level = {0, 0, 0};
    sim_init(&s, level);
    hold(&s, level, 1.0, 1);
    emit(&s, "level");
    pose_t down = {0, 30, 0}, right = {40, 0, 0}, tilt = {0, 0, 20}, mixed = {25, -15, 10};
    move(&s, level, down, 0.8);
    hold(&s, down, 0.3, 0);
    emit(&s, "pitch_down_30");
    move(&s, down, level, 0.8);
    move(&s, level, right, 0.8);
    hold(&s, right, 0.3, 0);
    emit(&s, "yaw_right_40");
    move(&s, right, level, 0.8);
    move(&s, level, tilt, 0.8);
    hold(&s, tilt, 0.3, 0);
    emit(&s, "roll_right_20");
    move(&s, tilt, mixed, 1.0);
    hold(&s, mixed, 0.3, 0);
    emit(&s, "mixed_25_m15_10");
    move(&s, mixed, level, 1.0);
    CHECK("smooth head movement triggers no gestures", s.gestures[1] == 0 && s.gestures[2] == 0);

    printf("gestures\n");
    sim_init(&s, level);
    hold(&s, level, 1.0, 1);
    move(&s, level, (pose_t){0, 20, 0}, 0.18);              /* a quick nod: down, then back up */
    move(&s, (pose_t){0, 20, 0}, level, 0.18);
    hold(&s, level, 1.0, 0);
    CHECK("a quick nod is a NOD", s.gestures[MOTION_GESTURE_NOD] == 1 && s.gestures[MOTION_GESTURE_SHAKE] == 0);

    sim_init(&s, level);
    hold(&s, level, 1.0, 1);
    pose_t l = {-20, 0, 0}, r = {20, 0, 0};
    move(&s, level, l, 0.15);
    move(&s, l, r, 0.25);
    move(&s, r, l, 0.25);
    move(&s, l, level, 0.15);
    hold(&s, level, 1.0, 0);
    CHECK("a head shake is a SHAKE", s.gestures[MOTION_GESTURE_SHAKE] == 1 && s.gestures[MOTION_GESTURE_NOD] == 0);

    sim_init(&s, level);
    hold(&s, level, 1.0, 1);
    move(&s, level, (pose_t){0, 20, 0}, 1.2);               /* a slow look down and back up */
    move(&s, (pose_t){0, 20, 0}, level, 1.2);
    CHECK("a slow look down and up is not a nod", s.gestures[MOTION_GESTURE_NOD] == 0);

    printf("drift\n");
    sim_init(&s, level);
    hold(&s, level, 0.5, 1);
    /* A residual gyro bias of 0.5 deg/s on every axis while the head is held still and not flagged still. */
    for (int i = 0; i < 3000; i++) {
        double u[3];
        up_in_head(s.q, u);
        float gd[3] = {0.5f, 0.5f, 0.5f}, ad[3];
        head_to_dev(u, ad);
        motion_mount_apply(s.mount, gd, s.gyro_head);
        motion_mount_apply(s.mount, ad, s.accel_head);
        motion_fusion_update(&s.f, s.gyro_head, s.accel_head, DT, 0);
    }
    emit(&s, "bias_30s");
    return fails ? 1 : 0;
}
