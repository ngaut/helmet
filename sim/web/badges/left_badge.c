/*
 * The left ear badge for the web simulator, compiled to WebAssembly from the firmware sources:
 *   - the screen: ear-voice ui_helloapp.c + ui_face.c on LVGL 8.3 with the device's settings, and
 *     the side lighting art (helmet_light_draw, lighting_art, light_pixels);
 *   - the touch pad, as an LVGL pointer (hold to talk, hold the link dot 3 s to forget);
 *   - the visor link: jv_visor_link.c + jv_visor.c drive a simulated ESP32-C3 receiver
 *     (sim_receiver.c) over a simulated ESP-NOW channel, ack visor_set and report the "visor" cap
 *     and state, exactly as on the badge;
 *   - the side lighting leader (helmet_light.c), whose frames the page carries to the right badge.
 * The Jarvis WebSocket client is the page's JavaScript (same protocol as jv_client.c); it hands
 * commands in with left_command() and gets acks, caps and state back through imports.
 * SPDX-License-Identifier: Apache-2.0
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "helmet_light.h"
#include "helmet_light_draw.h"
#include "jv_visor_link.h"
#include "lvgl.h"
#include "sim_port.h"
#include "sim_receiver.h"
#include "ui_helloapp.h"
#include "visor.h"
#include "voice.h"

#define W 360
#define CHANNEL 6                               /* the home Wi-Fi channel the badge is on */

SIM_IMPORT(talk) void js_talk(int down);
SIM_IMPORT(forget) void js_forget(void);
SIM_IMPORT(battery) void js_battery(int percent);
SIM_IMPORT(ack) void js_ack(uint32_t tag, int ok, const char *result_json, const char *error);
SIM_IMPORT(caps) void js_caps(const char *caps_json);
SIM_IMPORT(state) void js_state(const char *key, const char *value_json);
SIM_IMPORT(light_tx) void js_light_tx(const uint8_t *frame, int len, int channel);

int sim_battery = 87;
static voice_snapshot_t snap;
static uint16_t fb[W * W];
static bool dirty;
static int ptr_x, ptr_y, ptr_down;
static uint32_t last_tick, last_radio;

static jv_visor_link_t link;
static helmet_light_t light;
static const uint8_t SELF[6] = {0x24, 0x58, 0x7c, 0x11, 0x22, 0x33};
static const char BASE_CAPS[] = "\"face\",\"battery\"";

/* ---- what ui_helloapp.c and jv_visor_link.c call ---- */

esp_err_t voice_start(void) { return 0; }
bool voice_started(void) { return true; }
void voice_talk(bool down) { js_talk(down); }
void voice_battery(int p) { js_battery(p); }
void voice_forget(void) { js_forget(); }
void voice_snapshot(voice_snapshot_t *o) { *o = snap; }

uint8_t visor_light(lighting_style_t *s)
{
    *s = helmet_light_style(&light);
    return helmet_light_glow(&light, sim_now);
}

void jv_client_ack(jv_client_t *c, uint32_t tag, bool ok, const char *result_json, const char *error)
{
    (void)c;
    js_ack(tag, ok, result_json ? result_json : "", error ? error : "");
}

void jv_client_caps(jv_client_t *c, const char *caps_json) { (void)c; js_caps(caps_json); }
void jv_client_state(jv_client_t *c, const char *key, const char *value_json) { (void)c; js_state(key, value_json); }

/* ---- display and touch ---- */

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

/* ---- the radio: badge <-> visor receiver, and the lighting broadcast ---- */

static void send_servo(const jv_servo_msg_t *m, void *user)
{
    (void)user;
    jv_servo_msg_t out = *m;
    out.channel = CHANNEL;                     /* the receiver drops packets from another channel */
    uint8_t pkt[JV_SERVO_BYTES], reply[JV_SERVO_BYTES];
    jv_servo_encode(pkt, &out);
    if (sim_receiver_handle(pkt, sizeof pkt, CHANNEL, sim_now, reply)) {
        jv_visor_link_packet(&link, reply, sizeof reply, sim_now);
    }
}

static void radio_tick(uint32_t now)
{
    sim_set_now(now);
    sim_receiver_tick(now);
    jv_visor_link_tick(&link, now, send_servo, NULL);
    jv_visor_view_t v = jv_visor_link_view(&link);
    helmet_light_visor_t lv = {.online = v.online, .open = v.position == JV_SERVO_OPEN, .moving = v.moving};
    uint8_t frame[LIGHTING_PACKET_BYTES];
    if (helmet_light_tick(&light, now, &lv, frame)) js_light_tx(frame, sizeof frame, CHANNEL);
}

/* ---- exports ---- */

__attribute__((export_name("left_init"))) uint16_t *left_init(uint32_t now)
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

    snap.link = JV_CONNECTING;
    jv_visor_link_init(&link, NULL, BASE_CAPS, sim_random());
    helmet_light_init(&light, true, SELF, sim_random(), now);
    ui_helloapp_start();
    last_tick = last_radio = now;
    return fb;
}

/* Advance to `now` (ms): radio every 10 ms, the screen once. Returns 1 if the screen changed. */
__attribute__((export_name("left_step"))) int left_step(uint32_t now)
{
    if (now - last_radio > 2000) last_radio = now - 2000;        /* a backgrounded tab */
    while ((int32_t)(now - last_radio) >= 10) {
        last_radio += 10;
        radio_tick(last_radio);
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

__attribute__((export_name("left_pointer"))) void left_pointer(int x, int y, int down)
{
    ptr_x = x;
    ptr_y = y;
    ptr_down = down;
}

/* What the Jarvis client knows: link (jv_link_t), phase (voice_phase_t), speaker level 0-100;
   detail and heard text come in scratch 0 and 1. */
__attribute__((export_name("left_voice"))) void left_voice(int link_state, int phase, int speaker)
{
    snap.link = (jv_link_t)link_state;
    snap.phase = (voice_phase_t)phase;
    snap.speaker_level = (uint8_t)speaker;
    snprintf(snap.detail, sizeof snap.detail, "%s", sim_scratch(0));
    snprintf(snap.heard, sizeof snap.heard, "%s", sim_scratch(1));
}

/* badge_face: the mood in scratch 0. */
__attribute__((export_name("left_mood"))) void left_mood(void)
{
    snap.mood_seq++;
    snprintf(snap.mood, sizeof snap.mood, "%s", sim_scratch(0));
}

__attribute__((export_name("left_battery"))) void left_battery(int percent)
{
    sim_battery = percent < 0 ? 0 : percent > 100 ? 100 : percent;
}

/* A Jarvis command (name in scratch 0, args JSON in scratch 1). Returns 1 if the visor link took it. */
__attribute__((export_name("left_command"))) int left_command(uint32_t tag)
{
    return jv_visor_link_command(&link, tag, sim_scratch(0), sim_scratch(1));
}

/* The client (re)connected: the next tick reports caps and state again. */
__attribute__((export_name("left_reconnected"))) void left_reconnected(void)
{
    link.caps_visor = false;
    link.reported = "";
    jv_client_caps(NULL, "[\"face\",\"battery\"]");
}

__attribute__((export_name("receiver_power"))) void receiver_power(int on)
{
    sim_receiver_power(on, sim_now);
}

__attribute__((export_name("receiver_travel"))) float receiver_travel(void) { return sim_receiver_travel(); }
__attribute__((export_name("receiver_channel"))) int receiver_channel(void) { return sim_receiver_powered() ? sim_receiver_channel() : 0; }

/* 0 offline, 1 closed, 2 open, 3 closing, 4 opening (what the badge believes). */
__attribute__((export_name("left_visor_state"))) int left_visor_state(void)
{
    jv_visor_view_t v = jv_visor_link_view(&link);
    const char *s = jv_visor_state_name(&v);
    if (!s) return 0;
    return !strcmp(s, "closed") ? 1 : !strcmp(s, "open") ? 2 : !strcmp(s, "closing") ? 3 : 4;
}

__attribute__((export_name("left_glow"))) int left_glow(void)
{
    lighting_style_t st;
    return visor_light(&st);
}
