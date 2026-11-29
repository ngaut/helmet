/*
 * The right ear badge for the web simulator, compiled to WebAssembly from the firmware sources:
 * the ear-motion ui_helloapp.c + ui_face.c on LVGL 8.3, and the side lighting follower
 * (helmet_light.c) with its channel search, as in light_radio.c. The page plays the radio: it
 * delivers the left badge's lighting frames only while this badge listens on their channel.
 * The IMU is simulated from the head pose the page sets: 100 Hz gyro and accelerometer samples in
 * the head frame go through the firmware's own fusion (motion_fusion.c) and nod / shake detector
 * (motion_gesture.c), as in motion_service.c; the screen shows what the fusion says.
 * SPDX-License-Identifier: Apache-2.0
 */
#include <math.h>
#include <string.h>

#include "helmet_light.h"
#include "helmet_light_draw.h"
#include "light_radio.h"
#include "lvgl.h"
#include "motion_fusion.h"
#include "motion_gesture.h"
#include "motion_service.h"
#include "sim_port.h"
#include "ui_helloapp.h"

#define W 360

static motion_snapshot_t snap = {.imu_ok = true, .gyro_bias_learned = true, .ble = MOTION_BLE_ADVERTISING,
                                 .imu_hz = 200, .send_hz = 0};
static uint16_t fb[W * W];
static bool dirty;
static int ptr_x, ptr_y, ptr_down;
static uint32_t last_tick, last_radio;
static helmet_light_t light;
static uint8_t listening;
static const uint8_t SELF[6] = {0x24, 0x58, 0x7c, 0x44, 0x55, 0x66};

/* ---- the simulated IMU ---- */
#define D2R 0.017453292519943295f
#define R2D 57.29577951308232f
static motion_fusion_t fusion;
static motion_gesture_detector_t gestures;
static float q0[4] = {1, 0, 0, 0};          /* recenter reference */
static float pose_from[3], pose_to[3];      /* yaw, pitch, roll (deg): at the last step and now */
static uint32_t pose_from_ms;
static float q_last[4] = {1, 0, 0, 0};
static bool recenter;

static void qmul(const float a[4], const float b[4], float o[4])
{
    o[0] = a[0] * b[0] - a[1] * b[1] - a[2] * b[2] - a[3] * b[3];
    o[1] = a[0] * b[1] + a[1] * b[0] + a[2] * b[3] - a[3] * b[2];
    o[2] = a[0] * b[2] - a[1] * b[3] + a[2] * b[0] + a[3] * b[1];
    o[3] = a[0] * b[3] + a[1] * b[2] - a[2] * b[1] + a[3] * b[0];
}

/* World-from-head quaternion for the extension's angles (yaw about z, then pitch about x, then
   roll about y; + turn right, + nod down, + right ear down). Inverse of head_angles() below. */
static void q_from_pose(const float pose[3], float q[4])
{
    float qz[4] = {cosf(-pose[0] * D2R / 2), 0, 0, sinf(-pose[0] * D2R / 2)};
    float qx[4] = {cosf(-pose[1] * D2R / 2), sinf(-pose[1] * D2R / 2), 0, 0};
    float qy[4] = {cosf(pose[2] * D2R / 2), 0, sinf(pose[2] * D2R / 2), 0};
    float t[4];
    qmul(qz, qx, t);
    qmul(t, qy, q);
}

/* Same as head_angles() in motion_service.c (and headAngles() in extension/inject.js). */
static void head_angles(const float q[4], float *pitch, float *roll, float *yaw)
{
    float w = q[0], x = q[1], y = q[2], z = q[3];
    float r01 = 2 * (x * y - w * z), r11 = 1 - 2 * (x * x + z * z);
    float r20 = 2 * (x * z - w * y), r21 = 2 * (y * z + w * x), r22 = 1 - 2 * (x * x + y * y);
    r21 = r21 > 1 ? 1 : (r21 < -1 ? -1 : r21);
    *pitch = -asinf(r21) * R2D;
    *roll = atan2f(-r20, r22) * R2D;
    *yaw = -atan2f(-r01, r11) * R2D;
}

/* The QMI8658 as sugarat_imu hands it over, unless the page asks for an ideal sensor: white noise
   (gyro 13 mdps/sqrt(Hz) and accel 150 ug/sqrt(Hz) over the 50 Hz band: 0.09 deg/s and 1 mg RMS),
   and what is left of the gyro bias after sugarat_imu has learned it, which drifts with
   temperature: up to 0.15 deg/s per axis, wandering slowly. */
static bool ideal;
static float bias[3];

static float gauss(void)
{
    float u = ((float)(sim_random() % 1000000) + 0.5f) / 1000000.0f;
    float v = ((float)(sim_random() % 1000000) + 0.5f) / 1000000.0f;
    return sqrtf(-2.0f * logf(u)) * cosf(6.2831853f * v);
}

static void sensor(float gyro[3], float accel[3])
{
    if (ideal) return;
    for (int i = 0; i < 3; i++) {
        if (bias[i] == 0) bias[i] = 0.15f * (2.0f * (float)(sim_random() % 1000) / 999.0f - 1.0f) + 1e-6f;
        bias[i] += 0.0005f * gauss();                          /* a slow random walk */
        if (bias[i] > 0.15f) bias[i] = 0.15f;
        if (bias[i] < -0.15f) bias[i] = -0.15f;
        gyro[i] += bias[i] + 0.09f * gauss();
        accel[i] += 0.001f * gauss();
    }
}

__attribute__((export_name("right_imu_ideal"))) void right_imu_ideal(int on) { ideal = on != 0; }

/* One 100 Hz sample: the true head orientation now -> gyro (head frame, deg/s) and accelerometer
   (head frame, g), as the sensor measures them, then the firmware's fusion and gesture detector. */
static void imu_sample(const float q[4], float dt, uint32_t now)
{
    float qc[4] = {q_last[0], -q_last[1], -q_last[2], -q_last[3]}, d[4];
    qmul(qc, q, d);                                  /* rotation over this sample, head frame */
    if (d[0] < 0) for (int i = 0; i < 4; i++) d[i] = -d[i];
    float gyro[3];
    for (int i = 0; i < 3; i++) gyro[i] = 2.0f * d[i + 1] / dt * R2D;
    float up[4] = {0, 0, 0, 1}, t[4], a[4], qi[4] = {q[0], -q[1], -q[2], -q[3]};
    qmul(qi, up, t);
    qmul(t, q, a);                                   /* world up in the head frame */
    float accel[3] = {a[1], a[2], a[3]};
    sensor(gyro, accel);
    memcpy(q_last, q, sizeof q_last);
    bool still = gyro[0] * gyro[0] + gyro[1] * gyro[1] + gyro[2] * gyro[2] < 9.0f;
    motion_fusion_update(&fusion, gyro, accel, dt, still);
    motion_gesture_t g = motion_gesture_update(&gestures, gyro, now);
    if (recenter) {
        recenter = false;
        g = MOTION_GESTURE_RECENTER;
        memcpy(q0, fusion.q, sizeof q0);
    }
    float c[4] = {q0[0], -q0[1], -q0[2], -q0[3]}, rel[4];
    qmul(c, fusion.q, rel);
    head_angles(rel, &snap.pitch, &snap.roll, &snap.yaw);
    snap.still = still;
    if (g != MOTION_GESTURE_NONE) {
        snap.last_gesture = g;
        snap.gesture_count++;
    }
}

void motion_service_snapshot(motion_snapshot_t *out) { *out = snap; }

void motion_service_recenter(void)
{
    recenter = true;            /* the next IMU sample takes the current pose as straight ahead */
}

uint8_t light_radio_glow(lighting_style_t *s)
{
    *s = helmet_light_style(&light);
    return helmet_light_glow(&light, sim_now);
}

static void flush(lv_disp_drv_t *d, const lv_area_t *a, lv_color_t *px)
{
    for (int y = a->y1; y <= a->y2; y++) {
        memcpy(&fb[y * W + a->x1], px, (a->x2 - a->x1 + 1) * 2);
        px += a->x2 - a->x1 + 1;
    }
    dirty = true;
    lv_disp_flush_ready(d);
}

static void read_pointer(lv_indev_drv_t *d, lv_indev_data_t *data)
{
    (void)d;
    data->point.x = ptr_x;
    data->point.y = ptr_y;
    data->state = ptr_down ? LV_INDEV_STATE_PRESSED : LV_INDEV_STATE_RELEASED;
}

__attribute__((export_name("right_init"))) uint16_t *right_init(uint32_t now)
{
    sim_set_now(now);
    lv_init();
    static lv_color_t buf[W * 60];
    static lv_disp_draw_buf_t db;
    lv_disp_draw_buf_init(&db, buf, NULL, W * 60);
    static lv_disp_drv_t dd;
    lv_disp_drv_init(&dd);
    dd.hor_res = W;
    dd.ver_res = W;
    dd.flush_cb = flush;
    dd.draw_buf = &db;
    lv_disp_drv_register(&dd);
    static lv_indev_drv_t id;
    lv_indev_drv_init(&id);
    id.type = LV_INDEV_TYPE_POINTER;
    id.read_cb = read_pointer;
    lv_indev_drv_register(&id);

    motion_fusion_init(&fusion);
    motion_gesture_init(&gestures);
    pose_from_ms = now;
    helmet_light_init(&light, false, SELF, sim_random(), now);
    helmet_light_search(&light, 1, 13, 6);          /* the reactor's channel first */
    listening = 6;
    ui_helloapp_start();
    last_tick = last_radio = now;
    return fb;
}

/* The channel the radio listens on now (the page delivers frames sent on this channel only). */
__attribute__((export_name("right_channel"))) int right_channel(void) { return listening; }

/* A lighting frame (16 bytes in scratch 0, sender MAC in scratch 1). */
__attribute__((export_name("right_light_rx"))) void right_light_rx(int len)
{
    helmet_light_frame(&light, (const uint8_t *)sim_scratch(1), (const uint8_t *)sim_scratch(0), (size_t)len, sim_now);
}

__attribute__((export_name("right_step"))) int right_step(uint32_t now)
{
    if (now - last_radio > 2000) last_radio = now - 2000;
    while ((int32_t)(now - last_radio) >= 10) {
        last_radio += 10;
        sim_set_now(last_radio);
        uint8_t unused[LIGHTING_PACKET_BYTES];
        helmet_light_tick(&light, last_radio, NULL, unused);      /* a follower: never sends */
        uint8_t ch = helmet_light_channel(&light, last_radio);
        if (ch) listening = ch;
        /* the IMU, at the same 100 Hz: the head pose moves linearly from the last step to now */
        float span = (float)(now - pose_from_ms), f = span > 0 ? (float)(last_radio - pose_from_ms) / span : 1;
        if (f > 1) f = 1;
        float p[3], q[4];
        for (int i = 0; i < 3; i++) p[i] = pose_from[i] + (pose_to[i] - pose_from[i]) * f;
        q_from_pose(p, q);
        imu_sample(q, 0.01f, last_radio);
    }
    memcpy(pose_from, pose_to, sizeof pose_from);
    pose_from_ms = now;
    sim_set_now(now);
    lv_tick_inc(now - last_tick);
    last_tick = now;
    ui_helloapp_poll();
    lv_timer_handler();
    int changed = dirty;
    dirty = false;
    return changed;
}

__attribute__((export_name("right_pointer"))) void right_pointer(int x, int y, int down)
{
    ptr_x = x;
    ptr_y = y;
    ptr_down = down;
}

/* The wearer's true head pose (deg, extension convention), which the simulated IMU measures;
   streaming = a browser is connected over BLE. */
__attribute__((export_name("right_pose"))) void right_pose(float yaw, float pitch, float roll, int streaming)
{
    pose_to[0] = yaw;
    pose_to[1] = pitch;
    pose_to[2] = roll;
    snap.ble = streaming ? MOTION_BLE_STREAMING : MOTION_BLE_ADVERTISING;
    snap.send_hz = streaming ? 60 : 0;
}

/* What the badge's fusion says (deg, relative to its recenter) and its gestures, for the page. */
static float fused[5];
__attribute__((export_name("right_fused"))) float *right_fused(void)
{
    fused[0] = snap.yaw;
    fused[1] = snap.pitch;
    fused[2] = snap.roll;
    fused[3] = (float)snap.last_gesture;
    fused[4] = (float)snap.gesture_count;
    return fused;
}

__attribute__((export_name("right_glow"))) int right_glow(void)
{
    lighting_style_t st;
    return light_radio_glow(&st);
}

/* style << 8 | glow, as this badge shows it. */
__attribute__((export_name("right_light"))) int right_light(void)
{
    lighting_style_t st;
    int g = light_radio_glow(&st);
    return (int)st << 8 | g;
}
