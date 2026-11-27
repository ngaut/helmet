/*
 * Host preview of the ear-voice face: the real ui_helloapp.c + ui_face.c on LVGL 8.3 with the
 * device's LVGL settings, a scripted Jarvis session (voice_snapshot) and a fake clock.
 * SPDX-License-Identifier: Apache-2.0
 */
#include <math.h>
#include <stdio.h>
#include <string.h>

#include "lvgl.h"
#include "helmet_light_draw.h"
#include "ui_helloapp.h"
#include "visor.h"
#include "voice.h"

int64_t preview_now_us;
static voice_snapshot_t snap;
static uint16_t fb[360 * 360];
static bool started;

esp_err_t voice_start(void) { started = true; return 0; }
bool voice_started(void) { return started; }
void voice_talk(bool down) {}
void voice_battery(int p) {}
void voice_forget(void) {}
void voice_snapshot(voice_snapshot_t *o) { *o = snap; }
/* The side lighting is not part of this preview: always dark, so the face shows. */
uint8_t visor_light(lighting_style_t *s) { *s = LIGHTING_RING; return 0; }
bool helmet_light_draw_create(lv_obj_t *screen) { return true; }
void helmet_light_draw(lighting_style_t style, uint8_t glow, bool show) {}

static void flush(lv_disp_drv_t *d, const lv_area_t *a, lv_color_t *px)
{
    for (int y = a->y1; y <= a->y2; y++) {
        memcpy(&fb[y * 360 + a->x1], px, (a->x2 - a->x1 + 1) * 2);
        px += a->x2 - a->x1 + 1;
    }
    lv_disp_flush_ready(d);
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
    FILE *out = fopen(argv[1], "wb"), *marks = fopen(argv[2], "w");
    snap.link = JV_FINDING;
    ui_helloapp_start();
    const int fps = 30, total = 20 * fps;
    for (int f = 0; f < total; f++) {
        double t = (double)f / fps;
        preview_now_us = (int64_t)(t * 1e6) + 1000;
        if (f == 3 * fps) { snap.link = JV_PAIRING; strcpy(snap.detail, "482913"); }
        if (f == 6 * fps) { snap.link = JV_ONLINE; strcpy(snap.detail, "192.168.1.20"); snap.phase = VOICE_IDLE; }
        if (f == 9 * fps) snap.phase = VOICE_LISTENING;
        if (f == 11 * fps) { snap.phase = VOICE_THINKING; strcpy(snap.heard, "What's the weather like?"); }
        if (f == 12 * fps) snap.phase = VOICE_SPEAKING;
        snap.speaker_level = snap.phase == VOICE_SPEAKING ? (uint8_t)(50 + 45 * sin(t * 17) * sin(t * 3.1)) : 0;
        if (f == 15 * fps) snap.phase = VOICE_IDLE;
        if (f == 16 * fps) { strcpy(snap.mood, "love"); snap.mood_seq++; }
        if (f == 18 * fps) { snap.link = JV_OFFLINE; strcpy(snap.detail, "cannot reach Jarvis"); }
        lv_tick_inc(1000 / fps);
        ui_helloapp_poll();
        lv_timer_handler();
        lv_refr_now(NULL);
        fwrite(fb, 2, 360 * 360, out);
    }
    fprintf(marks, "finding_jarvis %d\npairing_code %d\nonline_hello %d\nlistening %d\nthinking %d\n"
                   "speaking %d\nidle %d\nmood_love %d\noffline %d\n",
            (int)(1.5 * fps), (int)(4.5 * fps), (int)(6.3 * fps), (int)(10 * fps), (int)(11.6 * fps),
            (int)(13.2 * fps), (int)(15.6 * fps), (int)(17 * fps), (int)(19.5 * fps));
    lv_mem_monitor_t mon;
    lv_mem_monitor(&mon);
    fprintf(stderr, "LVGL heap peak %u of %u bytes\n", (unsigned)mon.max_used, (unsigned)mon.total_size);
    fclose(out);
    fclose(marks);
    return 0;
}
