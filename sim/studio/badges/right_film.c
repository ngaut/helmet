/*
 * The right ear badge's screen for the film: the ear-motion firmware's ui_helloapp.c + ui_face.c
 * and the side lighting, on LVGL 8.3 with the device's settings. Per frame on stdin:
 *   <glow 0-255> <style 0-2> <yaw deg> <pitch deg>
 * and one raw 360x360 RGB565 frame (big-endian) per line on stdout. The badge is streaming to
 * the browser (eyes follow the head).
 * SPDX-License-Identifier: Apache-2.0
 */
#include <stdio.h>
#include <string.h>

#include "helmet_light_draw.h"
#include "light_radio.h"
#include "lvgl.h"
#include "motion_service.h"
#include "ui_helloapp.h"

int64_t preview_now_us;
static motion_snapshot_t snap = {.imu_ok = true, .gyro_bias_learned = true, .ble = MOTION_BLE_STREAMING};
static uint16_t fb[360 * 360];
static uint8_t glow;
static lighting_style_t style;

void motion_service_snapshot(motion_snapshot_t *out) { *out = snap; }
void motion_service_recenter(void) {}
uint8_t light_radio_glow(lighting_style_t *s) { *s = style; return glow; }

static void flush(lv_disp_drv_t *d, const lv_area_t *a, lv_color_t *px)
{
    for (int y = a->y1; y <= a->y2; y++) {
        memcpy(&fb[y * 360 + a->x1], px, (a->x2 - a->x1 + 1) * 2);
        px += a->x2 - a->x1 + 1;
    }
    lv_disp_flush_ready(d);
}

int main(void)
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
    ui_helloapp_start();
    char line[128];
    for (int f = 0; fgets(line, sizeof line, stdin); f++) {
        int g, st;
        float yaw, pitch;
        if (sscanf(line, "%d %d %f %f", &g, &st, &yaw, &pitch) < 4) break;
        glow = (uint8_t)g;
        style = (lighting_style_t)st;
        snap.yaw = yaw;
        snap.pitch = pitch;
        preview_now_us = (int64_t)f * 1000000 / 30 + 1000;
        lv_tick_inc(33);
        ui_helloapp_poll();
        lv_timer_handler();
        lv_refr_now(NULL);
        fwrite(fb, 2, 360 * 360, stdout);
    }
    return 0;
}
