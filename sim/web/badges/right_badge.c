/*
 * The right ear badge for the web simulator, compiled to WebAssembly from the firmware sources:
 * the ear-motion ui_helloapp.c + ui_face.c on LVGL 8.3, and the side lighting follower
 * (helmet_light.c) with its channel search, as in light_radio.c. The page plays the radio: it
 * delivers the left badge's lighting frames only while this badge listens on their channel.
 * The head pose comes from the page (the 3D view), standing in for the IMU.
 * SPDX-License-Identifier: Apache-2.0
 */
#include <string.h>

#include "helmet_light.h"
#include "helmet_light_draw.h"
#include "light_radio.h"
#include "lvgl.h"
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

void motion_service_snapshot(motion_snapshot_t *out) { *out = snap; }

void motion_service_recenter(void)
{
    snap.last_gesture = MOTION_GESTURE_RECENTER;
    snap.gesture_count++;
    snap.yaw = snap.pitch = snap.roll = 0;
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
    }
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

/* Head pose from the page, degrees in the extension's convention; streaming = a browser is connected. */
__attribute__((export_name("right_pose"))) void right_pose(float yaw, float pitch, float roll, int streaming)
{
    snap.yaw = yaw;
    snap.pitch = pitch;
    snap.roll = roll;
    snap.still = false;
    snap.ble = streaming ? MOTION_BLE_STREAMING : MOTION_BLE_ADVERTISING;
    snap.send_hz = streaming ? 60 : 0;
}

__attribute__((export_name("right_glow"))) int right_glow(void)
{
    lighting_style_t st;
    return light_radio_glow(&st);
}
