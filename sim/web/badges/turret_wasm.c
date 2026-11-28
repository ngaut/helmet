/*
 * The crown turret for the web simulator: its node firmware (firmware/turret/core: Jarvis node
 * "turret" with the firmware's jv_client.c, common/turret_ctl, the IMU fusion, the visor
 * interlock), compiled to WebAssembly with Asyncify like the left badge. This file plays the
 * hardware around the XIAO:
 *   - the 6-axis IMU board on the stage: the head's true orientation (from the page) turned by
 *     the yaw servo's real position gives the stage's; its gyro and accelerometer readings (with
 *     the yaw's lever arm: the IMU sits ~15 mm off the yaw axis) are given in the board's own
 *     frame, which sits tilted 2.5 deg (and twisted 0.6 deg) on the stage, with a raw gyro bias
 *     of up to 2.2 deg/s per axis that wanders with temperature, and noise like the QMI8658's.
 *     The firmware calibrates both itself (turret_imu.h). Ideal: no noise, no wandering, no lever
 *     arm (the board's tilt and fixed bias stay: they are the hardware, and calibrated away);
 *   - the servos on the bus: they follow the controller's goal with a lag (first order, ~35 ms
 *     at 10 ms steps), unless ideal, and are read back in their own steps (0.088 / 0.29 deg);
 *   - the camera (the page's JPEG of the 3D view from the lens) and the ESP-NOW broadcasts heard
 *     (the page carries the left badge's visor status here).
 * SPDX-License-Identifier: Apache-2.0
 */
#include <math.h>
#include <string.h>

#include "sim_port.h"
#include "turret_node.h"

SIM_IMPORT(camera_jpeg) int js_camera_jpeg(uint8_t *buf, size_t cap, int *w, int *h);
SIM_IMPORT(camera_ready) int js_camera_ready(void);
SIM_IMPORT(cal_load) int js_cal_load(void *buf, int size);      /* the board's NVS, kept by the page */
SIM_IMPORT(cal_save) void js_cal_save(const void *buf, int size);

#define D2R 0.017453292519943295f
#define R2D 57.29577951308232f
#define LEVER_M 0.015f                   /* the IMU's distance from the yaw axis, to the right */

static turret_node_t *tn;
static turret_t view;
static float out2[2], out3[3];
static uint32_t last;
static bool ideal;
static float real_yaw, real_pitch;       /* where the servos (and the camera) really point */
static float pose_from[3], pose_to[3];   /* the head's true yaw, pitch, roll: last step and now */
static float q_last[4] = {1, 0, 0, 0};
static float rate_last;                  /* the stage's yaw rate about z (rad/s), for the lever arm */
static bool started;
/* This board: its gyro bias (deg/s, board frame) and how it sits on the stage. */
static const float BOARD_BIAS[3] = {1.7f, -2.2f, 0.9f};
static const float BOARD_TILT = 2.5f, BOARD_TILT_DIR = 40.0f, BOARD_TWIST = 0.6f;
static float Q[9];                       /* stage frame -> board frame */
static float wander[3];                  /* the bias's temperature wander */

static void board_init(void)
{
    float ux = cosf(BOARD_TILT_DIR * D2R), uy = sinf(BOARD_TILT_DIR * D2R);
    float c = cosf(BOARD_TILT * D2R), s = sinf(BOARD_TILT * D2R);
    float T[9] = {c + ux * ux * (1 - c), ux * uy * (1 - c), uy * s,
                  ux * uy * (1 - c), c + uy * uy * (1 - c), -ux * s,
                  -uy * s, ux * s, c};
    float ct = cosf(BOARD_TWIST * D2R), st = sinf(BOARD_TWIST * D2R);
    float Z[9] = {ct, -st, 0, st, ct, 0, 0, 0, 1};
    for (int i = 0; i < 3; i++)
        for (int j = 0; j < 3; j++) {
            float v = 0;
            for (int k = 0; k < 3; k++) v += T[j * 3 + k] * Z[k * 3 + i];
            Q[i * 3 + j] = v;
        }
}

static void to_board(float v[3])
{
    float o[3];
    for (int i = 0; i < 3; i++) o[i] = Q[i * 3] * v[0] + Q[i * 3 + 1] * v[1] + Q[i * 3 + 2] * v[2];
    memcpy(v, o, sizeof o);
}

__attribute__((export_name("tn_ideal"))) void tn_ideal(int on) { ideal = on != 0; }

static size_t camera_jpeg(uint8_t *buf, size_t cap, int *w, int *h, void *user)
{
    (void)user;
    int n = js_camera_jpeg(buf, cap, w, h);
    return n > 0 ? (size_t)n : 0;
}

static bool camera_ready(void *user)
{
    (void)user;
    return js_camera_ready() != 0;
}

static void qmul(const float a[4], const float b[4], float o[4])
{
    o[0] = a[0] * b[0] - a[1] * b[1] - a[2] * b[2] - a[3] * b[3];
    o[1] = a[0] * b[1] + a[1] * b[0] + a[2] * b[3] - a[3] * b[2];
    o[2] = a[0] * b[2] - a[1] * b[3] + a[2] * b[0] + a[3] * b[1];
    o[3] = a[0] * b[3] + a[1] * b[2] - a[2] * b[1] + a[3] * b[0];
}

/* World-from-head for yaw (+ right), pitch (+ nod down), roll (+ right ear down): as right_badge.c. */
static void q_from_pose(const float p[3], float q[4])
{
    float qz[4] = {cosf(-p[0] * D2R / 2), 0, 0, sinf(-p[0] * D2R / 2)};
    float qx[4] = {cosf(-p[1] * D2R / 2), sinf(-p[1] * D2R / 2), 0, 0};
    float qy[4] = {cosf(p[2] * D2R / 2), 0, sinf(p[2] * D2R / 2), 0};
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

/* One 10 ms IMU sample of the stage, whose true attitude is q (world from stage). */
static void imu(const float q[4], float dt, float gyro[3], float accel[3])
{
    float qc[4] = {q_last[0], -q_last[1], -q_last[2], -q_last[3]}, d[4];
    qmul(qc, q, d);                                  /* rotation over this sample, stage frame */
    if (d[0] < 0) for (int i = 0; i < 4; i++) d[i] = -d[i];
    for (int i = 0; i < 3; i++) gyro[i] = 2.0f * d[i + 1] / dt * R2D;
    float up[4] = {0, 0, 0, 1}, t[4], a[4], qi[4] = {q[0], -q[1], -q[2], -q[3]};
    qmul(qi, up, t);
    qmul(t, q, a);                                   /* world up in the stage frame, in g */
    accel[0] = a[1];
    accel[1] = a[2];
    accel[2] = a[3];
    memcpy(q_last, q, sizeof q_last);
    if (!ideal) {
        /* The lever arm of the yaw: centripetal (toward the axis) and tangential acceleration. */
        float w = gyro[2] * D2R, alpha = (w - rate_last) / dt;
        rate_last = w;
        accel[0] += -w * w * LEVER_M / 9.81f;
        accel[1] += alpha * LEVER_M / 9.81f;
    }
    to_board(gyro);
    to_board(accel);
    for (int i = 0; i < 3; i++) {
        gyro[i] += BOARD_BIAS[i];
        if (ideal) continue;
        wander[i] += 0.0005f * gauss();                  /* slowly, a few 0.1 deg/s over minutes */
        if (wander[i] > 0.3f) wander[i] = 0.3f;
        if (wander[i] < -0.3f) wander[i] = -0.3f;
        gyro[i] += wander[i] + 0.09f * gauss();
        accel[i] += 0.001f * gauss();
    }
}

static bool cal_load(turret_imu_cal_t *cal, void *user)
{
    (void)user;
    return js_cal_load(cal, (int)sizeof *cal) == (int)sizeof *cal;
}

static void cal_save(const turret_imu_cal_t *cal, void *user)
{
    (void)user;
    js_cal_save(cal, (int)sizeof *cal);
}

__attribute__((export_name("tn_init"))) int tn_init(uint32_t now)
{
    sim_set_now(now);
    board_init();
    turret_node_config_t c = {.fw = "turret-0.1", .camera_jpeg = camera_jpeg, .camera_ready = camera_ready,
                              .cal_load = cal_load, .cal_save = cal_save};
    tn = turret_node_new(&c, now);
    last = now;
    return tn != NULL;
}

/* The network task: called once, and again by the page each time a wait is over (Asyncify). */
__attribute__((export_name("tn_net_start"))) void tn_net_start(void)
{
    if (tn) turret_node_run(tn);
}

/* Advance the control task to `now` in 10 ms steps, the head's true pose moving evenly from the
   last call's to this one's. Returns 1 if the turret moved or changed. */
__attribute__((export_name("tn_step"))) int tn_step(uint32_t now, float yaw, float pitch, float roll)
{
    extern uint32_t sim_jv_latest;          /* never tick before a time the network task has read */
    if (now - last > 2000) last = now - 2000;
    memcpy(pose_from, pose_to, sizeof pose_from);
    pose_to[0] = yaw;
    pose_to[1] = pitch;
    pose_to[2] = roll;
    if (!started) {
        memcpy(pose_from, pose_to, sizeof pose_from);
        float q[4], rz[4] = {1, 0, 0, 0};
        q_from_pose(pose_to, q);
        qmul(q, rz, q_last);
        started = true;
    }
    uint32_t from = last, span = now - last;
    turret_t before = view;
    while ((int32_t)(now - last) >= 10) {
        last += 10;
        uint32_t at = (int32_t)(sim_jv_latest - last) > 0 ? sim_jv_latest : last;
        sim_set_now(at);
        float k = span ? (float)(last - from) / (float)span : 1, p[3];
        for (int i = 0; i < 3; i++) {
            float d = pose_to[i] - pose_from[i];
            if (i == 0) {
                while (d > 180) d -= 360;
                while (d < -180) d += 360;
            }
            p[i] = pose_from[i] + k * d;
        }
        /* the stage = the head turned right by the yaw servo's real position */
        float qh[4], qs[4], rz[4] = {cosf(-real_yaw * D2R / 2), 0, 0, sinf(-real_yaw * D2R / 2)};
        q_from_pose(p, qh);
        qmul(qh, rz, qs);
        float gyro[3], accel[3];
        imu(qs, 0.01f, gyro, accel);
        float ry = roundf(real_yaw / TURRET_YAW_STEP) * TURRET_YAW_STEP;      /* read back in steps */
        float rp = roundf(real_pitch / TURRET_PITCH_STEP) * TURRET_PITCH_STEP;
        turret_node_tick(tn, at, gyro, accel, ry, rp);
        turret_node_turret(tn, &view);
        float sy, sp;
        turret_pose(&view, &sy, &sp);
        float dy = sy - real_yaw;
        while (dy > 180) dy -= 360;
        while (dy < -180) dy += 360;
        float g = ideal ? 1.0f : 10.0f / 40.0f;
        real_yaw += g * dy;
        if (real_yaw > 180) real_yaw -= 360;
        if (real_yaw < -180) real_yaw += 360;
        real_pitch += g * (sp - real_pitch);
    }
    turret_node_turret(tn, &view);
    return memcmp(&before.yaw, &view.yaw, sizeof view.yaw) || memcmp(&before.pitch, &view.pitch, sizeof view.pitch)
           || before.mode != view.mode;
}

/* An ESP-NOW broadcast (in scratch 2), as the XIAO hears it on its Wi-Fi channel. */
__attribute__((export_name("tn_espnow"))) void tn_espnow(int len, uint32_t now)
{
    turret_node_espnow(tn, (const uint8_t *)sim_scratch(2), (size_t)(len < 0 ? 0 : len > 512 ? 512 : len), now);
}

__attribute__((export_name("tn_detection"))) void tn_detection(float by, float bp, uint32_t taken)
{
    turret_node_detection(tn, by, bp, taken);
}

__attribute__((export_name("tn_forget"))) void tn_forget(void) { turret_node_forget(tn); }
__attribute__((export_name("tn_track"))) void tn_track(int on) { turret_node_track(tn, on != 0); }

/* Aim by hand. Returns NULL if accepted, else the reason. */
__attribute__((export_name("tn_aim"))) const char *tn_aim(float yaw, float pitch)
{
    const char *err = NULL;
    return turret_node_aim(tn, yaw, pitch, &err) ? NULL : err;
}

/* Where the sensor head really points (yaw, pitch in degrees). */
__attribute__((export_name("tn_pose"))) float *tn_pose(void)
{
    out2[0] = real_yaw;
    out2[1] = real_pitch;
    return out2;
}

/* The head's angles as the turret estimates them (yaw, pitch, roll). */
__attribute__((export_name("tn_head"))) float *tn_head(void)
{
    turret_node_head(tn, &out3[0], &out3[1], &out3[2]);
    return out3;
}

/* The IMU calibration: [state (0 raw, 1 bias, 2 aligned), turning, bias error (deg/s, worst
   axis), axis error (deg)], against this board's truth. */
static float imu_out[4];
__attribute__((export_name("tn_imu"))) float *tn_imu(void)
{
    turret_imu_cal_t cal;
    bool turning;
    imu_out[0] = (float)turret_node_imu(tn, &cal, &turning);
    imu_out[1] = turning;
    float e = 0, up[3] = {0, 0, 1};
    for (int i = 0; i < 3; i++) e = fmaxf(e, fabsf(cal.bias[i] - BOARD_BIAS[i] - wander[i]));
    imu_out[2] = cal.has_bias ? e : -1;
    to_board(up);
    float d = up[0] * cal.axis[0] + up[1] * cal.axis[1] + up[2] * cal.axis[2];
    imu_out[3] = cal.has_axis ? acosf(d > 1 ? 1 : d) * R2D : -1;
    return imu_out;
}

__attribute__((export_name("tn_visor_hold"))) int tn_visor_hold(void) { return turret_node_visor_hold(tn); }

__attribute__((export_name("tn_state"))) const char *tn_state(void)
{
    turret_state_json(&view, sim_scratch(1), 512);
    return sim_scratch(1);
}

__attribute__((export_name("tn_mode"))) int tn_mode(void) { return (int)view.mode; }
__attribute__((export_name("tn_light"))) int tn_light(void) { return turret_light(&view, sim_now); }
__attribute__((export_name("tn_held"))) int tn_held(void) { return view.held; }

static uint32_t async_area[2 + 16384];
__attribute__((export_name("tn_async_area"))) uint32_t *tn_async_area(void) { return async_area; }
