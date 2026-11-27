/*
 * The left ear badge's screen for the film: the firmware's own ui_helloapp.c + ui_face.c and the
 * side lighting (helmet_light_draw, lighting_art, light_pixels with the real art), on LVGL 8.3
 * with the device's settings. One state line per frame on stdin, one raw 360x360 RGB565 frame
 * (big-endian, as on the panel) per line on stdout:
 *   <phase 0 idle|1 listening|2 thinking|3 speaking> <speaker 0-100> <glow 0-255> <style 0-2>
 *   <mood_seq> <mood or -> <heard text or ->
 * SPDX-License-Identifier: Apache-2.0
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "helmet_light_draw.h"
#include "lvgl.h"
#include "ui_helloapp.h"
#include "visor.h"
#include "voice.h"

int64_t preview_now_us;
static voice_snapshot_t snap;
static uint16_t fb[360 * 360];
static uint8_t glow;
static lighting_style_t style;

esp_err_t voice_start(void) { return 0; }
bool voice_started(void) { return true; }
void voice_talk(bool down) { (void)down; }
void voice_battery(int p) { (void)p; }
void voice_forget(void) {}
void voice_snapshot(voice_snapshot_t *o) { *o = snap; }
uint8_t visor_light(lighting_style_t *s) { *s = style; return glow; }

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
    snap.link = JV_ONLINE;
    strcpy(snap.detail, "192.168.1.20");
    ui_helloapp_start();
    char line[512];
    for (int f = 0; fgets(line, sizeof line, stdin); f++) {
        int phase, speaker, g, st;
        unsigned seq;
        char mood[32], heard[400] = "";
        int used = 0;
        if (sscanf(line, "%d %d %d %d %u %31s %n", &phase, &speaker, &g, &st, &seq, mood, &used) < 6) break;
        snprintf(heard, sizeof heard, "%s", line + used);
        heard[strcspn(heard, "\n")] = 0;
        snap.phase = (voice_phase_t)phase;
        snap.speaker_level = (uint8_t)speaker;
        glow = (uint8_t)g;
        style = (lighting_style_t)st;
        if (seq != snap.mood_seq) {
            snap.mood_seq = seq;
            snprintf(snap.mood, sizeof snap.mood, "%s", strcmp(mood, "-") ? mood : "");
        }
        if (strcmp(heard, "-") != 0) snprintf(snap.heard, sizeof snap.heard, "%s", heard);
        preview_now_us = (int64_t)f * 1000000 / 30 + 1000;
        lv_tick_inc(33);
        ui_helloapp_poll();
        lv_timer_handler();
        lv_refr_now(NULL);
        fwrite(fb, 2, 360 * 360, stdout);
    }
    return 0;
}
