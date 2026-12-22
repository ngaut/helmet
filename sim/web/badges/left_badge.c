/*
 * The left ear badge for the web simulator, compiled to WebAssembly from the firmware sources:
 *   - the screen: ear-voice ui_helloapp.c + ui_face.c on LVGL 8.3 with the device's settings, and
 *     the side lighting art (helmet_light_draw, lighting_art, light_pixels);
 *   - the touch pad, as an LVGL pointer (hold to talk, hold the link dot 3 s to forget);
 *   - Jarvis: the firmware's voice.c and jarvis/jv_client.c (discovery, the challenge-response
 *     handshake, turns with pre-roll, acks, reconnects, forgetting the key), on the page's
 *     WebSocket (sim_ws.c) and a discovery answer (sim_net.c). Its network task runs under
 *     Asyncify: a wait returns to the page, which resumes the task when the time is up or a
 *     message has come, so the firmware's blocking code runs unchanged in one browser thread;
 *   - the visor link: jv_visor_link.c + jv_visor.c drive the helmet controller (sim_controller.c:
 *     the ESP32-C5's own core with simulated servos) over a simulated ESP-NOW channel, ack
 *     visor_set and report the "visor" cap and state through the client, exactly as on the badge
 *     (this file plays visor.c's radio);
 *   - the side lighting leader (helmet_light.c), whose frames the page carries to the right badge;
 *   - the visor status broadcast (jv_visor_status.c), which the page carries to the turret;
 *   - the badge's Lua script (script.c, badge_script.c, Lua 5.4 built with wasm exception
 *     handling for its error unwinding), pushed and signed by Jarvis like on the badge.
 * The page plays the codec (sugarat_audio: microphone in, speaker out) and the radio.
 * SPDX-License-Identifier: Apache-2.0
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "helmet_light.h"
#include "helmet_light_draw.h"
#include "jv_head_pose.h"
#include "jv_visor_link.h"
#include "lvgl.h"
#include "sim_port.h"
#include "script.h"
#include "sim_controller.h"
#include "ui_helloapp.h"
#include "freertos/task.h"
#include "sugarat_audio.h"
#include "visor.h"
#include "voice.h"
#include "head.h"
#include "sim_imu.h"

static sim_imu_t imu;

#define W 360
#define CHANNEL 6                               /* the home Wi-Fi channel the badge is on */

SIM_IMPORT(audio_out) void js_audio_out(const int16_t *pcm, size_t n);
SIM_IMPORT(audio_flush) void js_audio_flush(void);
SIM_IMPORT(audio_queued) int js_audio_queued(void);                 /* samples the page has ahead */
SIM_IMPORT(speaker_level) int js_speaker_level(void);           /* -1: nothing playing */
SIM_IMPORT(light_tx) void js_light_tx(const uint8_t *frame, int len, int channel);
SIM_IMPORT(status_tx) void js_status_tx(const uint8_t *frame, int len, int channel);   /* visor status, head pose broadcasts */
SIM_IMPORT(backlight) void js_backlight(int percent);

void sdgoods_lcd_set_backlight(uint8_t light) { js_backlight(light); }

int sim_battery = 87;
static uint16_t fb[W * W];
static bool dirty;
static int ptr_x, ptr_y, ptr_down;
static uint32_t last_tick, last_radio;

static jv_visor_link_t link;
static jv_head_pose_tx_t head_tx;
static helmet_light_t light;
static const uint8_t SELF[6] = {0x24, 0x58, 0x7c, 0x11, 0x22, 0x33};
static bool visor_on;
static TaskFunction_t task_fn;
static void *task_arg;
static void (*mic_cb)(const int16_t *samples, size_t count, void *user);
static void *mic_user;
static int16_t mic_buf[1024];
static voice_snapshot_t shown;

/* ---- visor.h: visor.c's job, with the simulated radio below ---- */

esp_err_t visor_start(jv_client_t *client, const char *base_caps)
{
    if (visor_on) return ESP_OK;
    jv_visor_link_init(&link, client, base_caps, sim_random());
    jv_head_pose_tx_init(&head_tx, sim_now);
    visor_on = true;
    return ESP_OK;
}

bool visor_active(void) { return visor_on; }

bool visor_command(uint32_t id, const char *name, const char *args_json)
{
    return visor_on && jv_visor_link_command(&link, id, name, args_json);
}

jv_visor_view_t visor_view(void) { return visor_on ? jv_visor_link_view(&link) : (jv_visor_view_t){0}; }

uint8_t visor_light(lighting_style_t *s)
{
    *s = helmet_light_style(&light);
    return helmet_light_glow(&light, sim_now);
}

/* ---- FreeRTOS: voice.c's network task, run by the page (left_net_start) ---- */

int sim_task_create(TaskFunction_t fn, void *arg)
{
    task_fn = fn;
    task_arg = arg;
    return pdPASS;
}

/* ---- sugarat_audio: the page's microphone and speaker ---- */

esp_err_t sugarat_audio_stream_start(const sugarat_audio_stream_config_t *config)
{
    mic_cb = config->on_mic;
    mic_user = config->user;
    return ESP_OK;
}

/* The page queues everything (Web Audio schedules ahead), so voice.c never waits for room. */
size_t sugarat_audio_stream_write(const int16_t *samples, size_t count)
{
    js_audio_out(samples, count);
    return count;
}

void sugarat_audio_stream_flush(void) { js_audio_flush(); }
size_t sugarat_audio_stream_queued(void) { int n = js_audio_queued(); return n > 0 ? (size_t)n : 0; }

bool sugarat_audio_get_status(sugarat_audio_status_t *st)
{
    int level = js_speaker_level();
    st->out_active = level >= 0;
    st->out_level_percent = (uint8_t)(level < 0 ? 0 : level > 100 ? 100 : level);
    return true;
}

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

static int radio_loss;                          /* a fault: % of ESP-NOW packets lost, each way */

static bool lost(void) { return radio_loss > 0 && (int)(sim_random_loss() % 100) < radio_loss; }

static void send_servo(const jv_servo_msg_t *m, void *user)
{
    (void)user;
    if (lost()) return;
    jv_servo_msg_t out = *m;
    out.channel = CHANNEL;                     /* the controller drops packets from another channel */
    uint8_t pkt[JV_SERVO_BYTES], reply[JV_SERVO_BYTES];
    jv_servo_encode(pkt, &out);
    if (sim_controller_handle(pkt, sizeof pkt, CHANNEL, sim_now, reply) && !lost()) {
        jv_visor_link_packet(&link, reply, sizeof reply, sim_now);
    }
}

static void radio_tick(uint32_t now)
{
    sim_set_now(now);
    sim_controller_tick(now);
    if (!visor_on) return;
    jv_visor_link_tick(&link, now, send_servo, NULL);
    uint8_t status[JV_VISOR_STATUS_BYTES];          /* for the turret's interlock, as visor.c sends it */
    if (jv_visor_link_status(&link, now, status) && !lost()) js_status_tx(status, sizeof status, CHANNEL);
    head_state_t h;                                 /* the head pose for the turret, as visor.c sends it */
    uint8_t pose[JV_HEAD_POSE_BYTES];
    if (head_get(&h) && jv_head_pose_tx(&head_tx, now, h.yaw, h.pitch, h.gyro, h.at_ms, pose) && !lost()) {
        js_status_tx(pose, sizeof pose, CHANNEL);
    }
    jv_visor_view_t v = jv_visor_link_view(&link);
    helmet_light_visor_t lv = {.online = v.online, .open = v.position == JV_SERVO_OPEN, .moving = v.moving};
    script_visor(lv.online, lv.open, lv.moving);
    int hs, hg;                   /* a Lua script may hold the lighting (script.c) */
    if (script_light(&hs, &hg)) helmet_light_hold(&light, hs, hg);
    else helmet_light_hold(&light, -1, -1);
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

    helmet_light_init(&light, true, SELF, sim_random(), now);
    sim_imu_init(&imu);
    imu.from_ms = now;
    head_init();
    ui_helloapp_start();                     /* Wi-Fi is up at once: it calls voice_start() */
    last_tick = last_radio = now;
    return fb;
}

/* Advance to `now` (ms): radio every 10 ms, the screen once. Returns 1 if the screen changed. */
__attribute__((export_name("left_step"))) int left_step(uint32_t now)
{
    if (now - last_radio > 2000) last_radio = now - 2000;        /* a backgrounded tab */
    /* One clock, as on the badge: the radio never ticks at a time before one the network task has
       already read (a visor command it took is stamped with jv_now_ms()). */
    extern uint32_t sim_jv_latest;
    while ((int32_t)(now - last_radio) >= 10) {
        last_radio += 10;
        radio_tick((int32_t)(sim_jv_latest - last_radio) > 0 ? sim_jv_latest : last_radio);
        float gyro[3], accel[3];                          /* the IMU at the same 100 Hz (head.c) */
        sim_imu_sample(&imu, last_radio, now, gyro, accel);
        head_sample(gyro, accel, 0.01f, gyro[0] * gyro[0] + gyro[1] * gyro[1] + gyro[2] * gyro[2] < 9.0f, last_radio);
    }
    sim_imu_step_done(&imu, now);
    sim_set_now(now);
    lv_tick_inc(now - last_tick);
    last_tick = now;
    ui_helloapp_poll();
    lv_timer_handler();
    int changed = dirty;
    dirty = false;
    return changed;
}

/* The head pose (deg) for the left badge's IMU, as right_pose for the right one. */
__attribute__((export_name("left_pose"))) void left_pose(float yaw, float pitch, float roll)
{
    sim_imu_pose(&imu, yaw, pitch, roll);
}

__attribute__((export_name("left_pointer"))) void left_pointer(int x, int y, int down)
{
    ptr_x = x;
    ptr_y = y;
    ptr_down = down;
}

/* The network task (voice.c's network_task: the audio stream, then jv_client_run). Called once;
   with Asyncify it returns to the page at every wait and the page calls it again to resume. */
__attribute__((export_name("left_net_start"))) void left_net_start(void)
{
    if (task_fn) task_fn(task_arg);
}

/* Typed text for Jarvis (the page's text box), in scratch 0: voice_text(), as if said. */
__attribute__((export_name("left_text"))) void left_text(void) { voice_text(sim_scratch(0)); }

/* The microphone: up to 1024 samples (16 kHz mono) the page put in left_mic_buf(). The codec
   streams all the time; jv_client keeps the last 3 s and sends from 300 ms before a press. */
__attribute__((export_name("left_mic_buf"))) int16_t *left_mic_buf(void) { return mic_buf; }

__attribute__((export_name("left_mic"))) void left_mic(int count)
{
    if (mic_cb && count > 0) mic_cb(mic_buf, (size_t)(count > 1024 ? 1024 : count), mic_user);
}

/* What the face screen shows (voice_snapshot), for the page's panel. */
__attribute__((export_name("left_snapshot"))) int left_snapshot(void)
{
    voice_snapshot(&shown);
    return shown.link | shown.phase << 4 | shown.speaker_level << 8;
}
__attribute__((export_name("left_detail"))) const char *left_detail(void) { return shown.detail; }
__attribute__((export_name("left_heard"))) const char *left_heard(void) { return shown.heard; }
__attribute__((export_name("left_mood"))) const char *left_mood(void) { return shown.mood; }

/* Asyncify's save area for the network task's stack while it waits (see badges.js). */
static uint32_t async_area[2 + 16384];
__attribute__((export_name("left_async_area"))) uint32_t *left_async_area(void)
{
    async_area[0] = (uint32_t)(uintptr_t)&async_area[2];
    async_area[1] = (uint32_t)(uintptr_t)&async_area[2 + 16384];
    return async_area;
}

__attribute__((export_name("left_battery"))) void left_battery(int percent)
{
    sim_battery = percent < 0 ? 0 : percent > 100 ? 100 : percent;
}

__attribute__((export_name("radio_loss"))) void radio_loss_w(int percent) { radio_loss = percent; }
__attribute__((export_name("receiver_block"))) void receiver_block(int on) { sim_controller_block(on != 0); }

__attribute__((export_name("receiver_power"))) void receiver_power(int on)
{
    sim_controller_power(on, sim_now);
}

__attribute__((export_name("receiver_turret"))) void receiver_turret(int on_mount) { sim_controller_turret(on_mount != 0); }
__attribute__((export_name("receiver_turret_state"))) int receiver_turret_state(void)
{
    sim_controller_tick(sim_now);
    return sim_controller_turret_state();
}
__attribute__((export_name("receiver_travel"))) float receiver_travel(void) { return sim_controller_travel(); }
__attribute__((export_name("receiver_channel"))) int receiver_channel(void) { return sim_controller_powered() ? sim_controller_channel() : 0; }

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

/* The side lighting as the screen draws it: style << 8 | glow. */
__attribute__((export_name("left_light"))) int left_light(void)
{
    lighting_style_t st;
    int g = visor_light(&st);
    return (int)st << 8 | g;
}

/* What the Lua script holds (script.c): its face ("" = none) and its light (-1 = none). */
__attribute__((export_name("left_script_face"))) const char *left_script_face(void)
{
    static char f[16];
    if (!script_face(f)) f[0] = 0;
    return f;
}
__attribute__((export_name("left_script_light"))) int left_script_light(void)
{
    int st, g;
    return script_light(&st, &g) ? st << 8 | g : -1;
}
