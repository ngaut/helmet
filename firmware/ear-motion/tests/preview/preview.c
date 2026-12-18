/*
 * Host preview of the badge screen: runs the real ui_helloapp.c + ui_face.c on LVGL 8.3 with
 * the device's LVGL settings (RGB565, 32 KiB LVGL heap), a scripted motion snapshot and a fake
 * clock, and dumps frames as raw RGB565 for make_preview.py.
 * SPDX-License-Identifier: Apache-2.0
 */
#include <stdio.h>
#include <string.h>

#include "lvgl.h"
#include "helmet_light_draw.h"
#include "light_radio.h"
#include "motion_service.h"
#include "ui_helloapp.h"

int64_t preview_now_us;
static motion_snapshot_t snap = {.imu_ok = true, .gyro_bias_learned = true, .ble = MOTION_BLE_ADVERTISING};
static uint16_t fb[360 * 360];

void motion_service_snapshot(motion_snapshot_t *out) { *out = snap; }
/* The side lighting is not part of this preview: always dark, so the eyes show. */
uint8_t light_radio_glow(lighting_style_t *s) { *s = LIGHTING_RING; return 0; }
bool helmet_light_draw_create(lv_obj_t *screen) { return true; }
void helmet_light_draw(lighting_style_t style, uint8_t glow, bool show) {}
void motion_service_recenter(void)
{
    snap.last_gesture = MOTION_GESTURE_RECENTER;
    snap.gesture_count++;
}

static void flush(lv_disp_drv_t *d, const lv_area_t *a, lv_color_t *px)
{
    for (int y = a->y1; y <= a->y2; y++) {
        memcpy(&fb[y * 360 + a->x1], px, (a->x2 - a->x1 + 1) * 2);
        px += a->x2 - a->x1 + 1;
    }
    lv_disp_flush_ready(d);
}

static void gesture(motion_gesture_t g)
{
    snap.last_gesture = g;
    snap.gesture_count++;
}

int main(int argc, char **argv)
{
    lv_init();
    static lv_color_t buf[360 * 60];
    static lv_disp_draw_buf_t db;
    lv_disp_draw_buf_init(&db, buf, NULL, 360 * 60);
    static lv_disp_drv_t dd;
    lv_disp_drv_init(&dd);
    dd.hor_res = 360;
    dd.ver_res = 360;
    dd.flush_cb = flush;
    dd.draw_buf = &db;
    lv_disp_drv_register(&dd);

    FILE *out = fopen(argc > 1 ? argv[1] : "frames.raw", "wb");
    FILE *marks = fopen(argc > 2 ? argv[2] : "marks.txt", "w");
    ui_helloapp_start();
    const int fps = 30, total = 17 * fps;
    for (int f = 0; f < total; f++) {
        double t = (double)f / fps;
        preview_now_us = (int64_t)(t * 1e6) + 1000;
        /* the script */
        if (f == 3 * fps) snap.ble = MOTION_BLE_STREAMING, snap.send_hz = 50;
        if (t >= 6.0 && t < 7.0) snap.yaw = 30 * (t - 6.0) / 0.5 > 30 ? 30 : 30 * (t - 6.0) / 0.5;
        if (t >= 7.0 && t < 8.0) snap.yaw = 0, snap.pitch = 20;
        if (f == 8 * fps) snap.pitch = 0, gesture(MOTION_GESTURE_NOD);
        if (f == 10 * fps) gesture(MOTION_GESTURE_SHAKE);
        if (f == 12 * fps) motion_service_recenter();
        if (f == 14 * fps) snap.ble = MOTION_BLE_ADVERTISING;
        if (f == (int)(15.5 * fps)) snap.imu_ok = false;
        lv_tick_inc(1000 / fps);
        ui_helloapp_poll();
        lv_timer_handler();
        lv_refr_now(NULL);
        fwrite(fb, 2, 360 * 360, out);
    }
    /* frames worth a still: label at the frame index */
    fprintf(marks, "waiting %d\nhello %d\nawake %d\nlook_right %d\nlook_down %d\nnod_happy %d\n"
                   "shake_angry %d\nrecenter %d\nimu_error %d\n",
            (int)(1.5 * fps), (int)(3.4 * fps), (int)(5.0 * fps), (int)(6.9 * fps), (int)(7.8 * fps),
            (int)(8.6 * fps), (int)(10.5 * fps), (int)(12.5 * fps), (int)(16.5 * fps));
    lv_mem_monitor_t mon;
    lv_mem_monitor(&mon);
    fprintf(stderr, "LVGL heap: %u of %u bytes used at peak (%u%%), frag %u%%\n",
            (unsigned)mon.max_used, (unsigned)mon.total_size, (unsigned)(mon.max_used * 100 / mon.total_size),
            (unsigned)mon.frag_pct);
    fclose(out);
    fclose(marks);
    return 0;
}
