/* Modified by Sugarat and for the helmet ear-voice firmware: see SUGARAT_TEMPLATE.md and README.md. */
/*
 * 谷仓共创计划 · 谷仓 SDGOODS 开放平台基础工程
 * 应用层示例
 * https://github.com/SDGOODS/SDGOODS-ESP32S3
 *
 * Copyright (c) 2026 深圳希德创新网络有限公司 (SDGOODS)
 * SPDX-License-Identifier: Apache-2.0
 *
 * 本文件属于应用层，以 Apache-2.0 发布：可自由商用、可闭源分发，
 * 只需保留本声明并携带 NOTICE 文件。详见 LICENSING.md。
 */

/*
 * Helmet ear voice: Jarvis's face, mouth and ears on the left-ear badge.
 *
 *   Wi-Fi setup (sugarat_wifi_ui) on first start, then the face screen:
 *   - hold anywhere in the middle to talk, lift to send; Jarvis answers through the speaker
 *   - the eyes show the state: sleepy while looking for Jarvis, surprised while listening,
 *     thinking, talking (eyes pulse with the voice), sad when offline; badge_face sets a mood
 *   - while pairing, the screen shows the six-digit code to approve on the Mac's admin page
 *   - tap the small dot at the bottom for Wi-Fi settings
 *   - while the visor is closed and Jarvis is idle, the reactor side lighting glows instead of
 *     the face (it fades out as the visor opens, or when you hold to talk)
 *
 * Everything here runs on the LVGL thread; voice.c owns the network task and the audio.
 * All elements stay in the 240x240 safe square.
 */

#include "ui_helloapp.h"

#include <stdio.h>
#include <string.h>

#include "esp_log.h"
#include "esp_random.h"
#include "esp_timer.h"
#include "lvgl.h"
#include "sdgoods_board.h"
#include "sugarat_battery.h"
#include "sugarat_wifi.h"
#include "sugarat_wifi_ui.h"

#include "helmet_light_draw.h"
#include "ui_face.h"
#include "script.h"
#include "visor.h"
#include "voice.h"

LV_FONT_DECLARE(si_yuan_black_icon_16);

static const char *TAG = "ui_voice";

#define FRAME_US 33000
#define BATTERY_EVERY_US 30000000LL

static sugarat_wifi_t *s_wifi;
static lv_obj_t *s_scr, *s_caption, *s_code, *s_dot, *s_setup;
static int64_t s_next_frame_us, s_next_battery_us, s_caption_until_us;
static int s_last_link = -1, s_last_phase = -1;
static uint32_t s_seen_mood;
static bool s_pressed;
static face_mood_t s_held = FACE_NEUTRAL;

static void open_face(void);

/* ------------------------------------------------------------------ Wi-Fi */
static void on_wifi_connected(lv_obj_t *setup, const sugarat_wifi_event_t *event, void *user)
{
    ESP_LOGI(TAG, "Wi-Fi %s, ip %s", event->ssid, event->ip);
    open_face();
    if (setup) {
        lv_obj_del(setup);          /* allowed synchronously by sugarat_wifi_ui */
    }
    s_setup = NULL;
    esp_err_t err = voice_start();
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "voice: %s", esp_err_to_name(err));
    }
}

static void open_wifi_setup(bool replay_connection)
{
    sugarat_wifi_ui_config_t cfg = sugarat_wifi_ui_default_config();
    cfg.on_connected = on_wifi_connected;
    cfg.notify_current_connection = replay_connection;
    s_setup = sugarat_wifi_ui_create_with_config(s_wifi, &cfg);
    if (!s_setup) {
        ESP_LOGE(TAG, "Wi-Fi setup screen failed");
        return;
    }
    lv_scr_load(s_setup);
    sdgoods_app_shell_bind(s_setup);
}

/* ------------------------------------------------------------------ face screen */
static void caption(const char *text, lv_color_t color, int64_t ms)
{
    lv_label_set_text(s_caption, text);
    lv_obj_set_style_text_color(s_caption, color, 0);
    lv_obj_clear_flag(s_caption, LV_OBJ_FLAG_HIDDEN);
    s_caption_until_us = ms ? esp_timer_get_time() + ms * 1000 : INT64_MAX;
}

static void on_press(lv_event_t *e)
{
    lv_event_code_t code = lv_event_get_code(e);
    if (code == LV_EVENT_PRESSED) {
        s_pressed = true;
        voice_talk(true);
    } else if (s_pressed) {                 /* RELEASED or PRESS_LOST */
        s_pressed = false;
        voice_talk(false);
    }
}

static void on_dot(lv_event_t *e)
{
    if (!s_setup) {
        open_wifi_setup(false);             /* keep the settings open; "back" returns here */
    }
}

/* Holding the link dot for 3 s forgets the pairing: the only way a badge pairs again, so that
   nothing on the network can make it pair with another "Jarvis" by itself. */
static void on_dot_hold(lv_event_t *e)
{
    static int64_t since;
    static bool done;
    lv_event_code_t code = lv_event_get_code(e);
    if (code == LV_EVENT_PRESSED) {
        since = esp_timer_get_time();
        done = false;
    } else if (code == LV_EVENT_LONG_PRESSED_REPEAT && !done && esp_timer_get_time() - since > 3000000) {
        done = true;
        voice_forget();
        caption("Pairing again...", lv_color_hex(0xe0a13a), 3000);
    }
}

static void on_menu_exit(void)
{
    if (s_pressed) {
        s_pressed = false;
        voice_talk(false);
    }
    s_scr = NULL;
    ESP_LOGI(TAG, "exit");
}

static lv_obj_t *label(int y, const lv_font_t *font)
{
    lv_obj_t *l = lv_label_create(s_scr);
    lv_obj_set_style_text_font(l, font, 0);
    lv_obj_set_style_text_align(l, LV_TEXT_ALIGN_CENTER, 0);
    lv_obj_set_width(l, SDG_UI_SAFE_W);
    lv_obj_set_pos(l, SDG_UI_SAFE_X, y);
    lv_label_set_text(l, "");
    return l;
}

static void open_face(void)
{
    if (s_scr) {
        lv_scr_load(s_scr);
        return;
    }
    s_scr = lv_obj_create(NULL);
    lv_obj_set_style_bg_color(s_scr, lv_color_black(), 0);
    lv_obj_set_style_bg_opa(s_scr, LV_OPA_COVER, 0);
    lv_obj_clear_flag(s_scr, LV_OBJ_FLAG_SCROLLABLE);

    ui_face_create(s_scr);
    ui_face_seed(esp_random());
    if (!helmet_light_draw_create(s_scr)) {            /* above the face, below the texts */
        ESP_LOGW(TAG, "no memory for the side lighting");
    }

    s_code = label(66, &lv_font_montserrat_32);         /* the pairing code sits above the eyes */
    lv_obj_set_style_text_color(s_code, lv_color_white(), 0);
    s_caption = label(252, &si_yuan_black_icon_16);
    lv_obj_add_flag(s_caption, LV_OBJ_FLAG_HIDDEN);

    /* Hold-to-talk pad: the middle of the safe area, away from the top edge (control center). */
    lv_obj_t *pad = lv_obj_create(s_scr);
    lv_obj_remove_style_all(pad);
    lv_obj_set_size(pad, SDG_UI_SAFE_W, 170);
    lv_obj_set_pos(pad, SDG_UI_SAFE_X, 100);
    lv_obj_add_flag(pad, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_add_event_cb(pad, on_press, LV_EVENT_PRESSED, NULL);
    lv_obj_add_event_cb(pad, on_press, LV_EVENT_RELEASED, NULL);
    lv_obj_add_event_cb(pad, on_press, LV_EVENT_PRESS_LOST, NULL);

    /* Link dot; tapping it (48x30 target) opens Wi-Fi settings, holding it 3 s pairs again. */
    lv_obj_t *hit = lv_obj_create(s_scr);
    lv_obj_remove_style_all(hit);
    lv_obj_set_size(hit, 48, 30);
    lv_obj_set_pos(hit, 156, 272);
    lv_obj_add_flag(hit, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_add_event_cb(hit, on_dot, LV_EVENT_SHORT_CLICKED, NULL);
    lv_obj_add_event_cb(hit, on_dot_hold, LV_EVENT_PRESSED, NULL);
    lv_obj_add_event_cb(hit, on_dot_hold, LV_EVENT_LONG_PRESSED_REPEAT, NULL);
    s_dot = lv_obj_create(hit);
    lv_obj_remove_style_all(s_dot);
    lv_obj_set_size(s_dot, 8, 8);
    lv_obj_center(s_dot);
    lv_obj_set_style_radius(s_dot, LV_RADIUS_CIRCLE, 0);
    lv_obj_set_style_bg_opa(s_dot, LV_OPA_COVER, 0);
    lv_obj_set_style_bg_color(s_dot, lv_color_hex(0xe0a13a), 0);
    lv_obj_clear_flag(s_dot, LV_OBJ_FLAG_CLICKABLE);

    lv_scr_load(s_scr);
    sdgoods_app_shell_bind(s_scr);
    sdgoods_app_shell_set_exit_cb(on_menu_exit);
}

static bool font_has(const lv_font_t *font, const char *text)
{
    uint32_t i = 0;
    while (text[i]) {
        uint32_t letter = _lv_txt_encoded_next(text, &i);
        lv_font_glyph_dsc_t g;
        if (letter >= 0x20 && !lv_font_get_glyph_dsc(font, &g, letter, 0)) return false;
    }
    return true;
}

static face_mood_t mood_named(const char *m)
{
    static const char *N[FACE_COUNT] = {"neutral", "happy", "sad", "angry", "surprised", "sleepy", "thinking", "love"};
    for (int i = 0; i < FACE_COUNT; i++) {
        if (strcmp(m, N[i]) == 0) return (face_mood_t)i;
    }
    return FACE_NEUTRAL;
}

static void show_state(const voice_snapshot_t *v)
{
    const lv_color_t dim = lv_color_hex(0x8a8f98);
    if ((int)v->link != s_last_link) {
        s_last_link = v->link;
        lv_label_set_text(s_code, "");
        switch (v->link) {
        case JV_FINDING:
        case JV_CONNECTING:
            caption("Finding Jarvis", dim, 0);
            break;
        case JV_PAIRING: {
            char code[16];
            snprintf(code, sizeof code, "%.3s %.3s", v->detail, v->detail + 3);
            lv_label_set_text(s_code, code);
            caption("Approve this code on the Mac", dim, 0);
            break;
        }
        case JV_ONLINE:
            caption("Hold to talk", dim, 4000);
            ui_face_flash(FACE_HAPPY, 1200);
            break;
        default:
            caption(v->detail[0] ? v->detail : "Offline", lv_color_hex(0xff5a4e), 0);
            break;
        }
    }
    lv_color_t dot = v->link == JV_ONLINE ? lv_color_hex(0x35c7e8)
                     : v->link == JV_OFFLINE ? lv_color_hex(0xff5a4e) : lv_color_hex(0xe0a13a);
    lv_obj_set_style_bg_color(s_dot, dot, 0);

    if (v->mood_seq != s_seen_mood) {                 /* badge_face from Jarvis: hold that mood */
        s_seen_mood = v->mood_seq;
        s_held = mood_named(v->mood);
        ui_face_blink(false);
    }

    face_mood_t mood;
    if (v->link == JV_PAIRING) {
        mood = FACE_NEUTRAL;
    } else if (v->link != JV_ONLINE) {
        mood = v->link == JV_OFFLINE ? FACE_SAD : FACE_SLEEPY;
    } else if (s_pressed || v->phase == VOICE_LISTENING) {
        mood = FACE_SURPRISED;                        /* all ears */
    } else if (v->phase == VOICE_THINKING) {
        mood = FACE_THINKING;
    } else {
        char sm[16];
        mood = script_face(sm) ? mood_named(sm) : s_held;     /* a script's face, else Jarvis's */
    }
    ui_face_set_mood(mood);
    ui_face_speak(v->phase == VOICE_SPEAKING ? v->speaker_level / 100.0f : 0.0f);

    /* The side lighting while the visor is closed; the face whenever Jarvis is busy. */
    lighting_style_t style;
    uint8_t glow = visor_light(&style);
    int ss, sg;
    /* A script's side lighting: through the leader (visor.c, both ears, the reactor's fades) when
       the visor link runs; drawn here directly when it does not. */
    if (!visor_active() && script_light(&ss, &sg)) {
        style = (lighting_style_t)ss;
        glow = (uint8_t)sg;
    }
    bool busy = s_pressed || v->phase != VOICE_IDLE || v->link == JV_PAIRING;
    helmet_light_draw(style, glow, glow > 0 && !busy);
    if (v->link == JV_ONLINE && (int)v->phase != s_last_phase) {
        s_last_phase = v->phase;
        if (v->phase == VOICE_LISTENING) {
            caption("Listening", dim, 0);
        } else if (v->phase == VOICE_THINKING && v->heard[0]) {
            /* What Jarvis understood, if this font can draw it (it has ASCII and a few Chinese
               characters only); otherwise a plain "Thinking" instead of empty boxes. */
            caption(font_has(&si_yuan_black_icon_16, v->heard) ? v->heard : "Thinking", dim, 6000);
        } else if (v->phase == VOICE_IDLE) {
            s_caption_until_us = esp_timer_get_time() + 1500000;
        }
    }
}

/* ------------------------------------------------------------------ app entry points */
void ui_helloapp_start(void)
{
    if (!s_wifi) {
        sugarat_battery_start(NULL);
        sugarat_wifi_config_t wc = sugarat_wifi_default_config();
        esp_err_t err = sugarat_wifi_create(&wc, &s_wifi);
        if (err != ESP_OK) {
            ESP_LOGE(TAG, "Wi-Fi: %s", esp_err_to_name(err));
            s_wifi = NULL;
        }
    }
    if (voice_started() && s_scr) {
        open_face();
    } else if (s_wifi) {
        open_wifi_setup(true);                        /* jumps straight to the face once connected */
    }
    ESP_LOGI(TAG, "start");
}

void ui_helloapp_poll(void)
{
    if (!s_scr || lv_scr_act() != s_scr) {
        return;
    }
    int64_t now = esp_timer_get_time();
    if (now < s_next_frame_us) {
        return;
    }
    s_next_frame_us = now + FRAME_US;
    script_tick();                    /* the script's events and timers (only where it has no task) */
    voice_snapshot_t v;
    voice_snapshot(&v);
    show_state(&v);
    if (s_caption_until_us && now > s_caption_until_us) {
        s_caption_until_us = 0;
        lv_obj_add_flag(s_caption, LV_OBJ_FLAG_HIDDEN);
    }
    if (now > s_next_battery_us) {
        s_next_battery_us = now + BATTERY_EVERY_US;
        sugarat_battery_state_t b;
        if (sugarat_battery_get_state(&b) && b.available) {
            voice_battery(b.percent);
        }
    }
    ui_face_tick((uint32_t)(now / 1000));
}
