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

#include "cJSON.h"
#include "esp_heap_caps.h"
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
LV_FONT_DECLARE(sugarat_wifi_font_16);

/* The 16 px font for text that may be Chinese: the platform's UI font (ASCII and ~180 characters)
   with the Wi-Fi setup font's 1052 common Chinese characters behind it (an LVGL fallback). The
   fonts are const, so these are copies with the chain set. server/jarvis/data/badge_builtin16.txt
   lists what they draw. */
static lv_font_t s_zh16, s_wifi16;
static const lv_font_t *zh16(void)
{
    if (!s_zh16.get_glyph_dsc) {
        s_wifi16 = sugarat_wifi_font_16;
        s_wifi16.fallback = NULL;
        s_zh16 = si_yuan_black_icon_16;
        s_zh16.fallback = &s_wifi16;
    }
    return &s_zh16;
}

static const char *TAG = "ui_voice";

#define FRAME_US 33000
#define BATTERY_EVERY_US 30000000LL

static sugarat_wifi_t *s_wifi;
static lv_obj_t *s_scr, *s_caption, *s_code, *s_dot, *s_setup;
static int64_t s_next_frame_us, s_next_battery_us, s_caption_until_us;
static int s_last_link = -1, s_last_phase = -1;
static uint32_t s_seen_mood;
static bool s_pressed, s_talking;
static int64_t s_pressed_at_us, s_last_tap_us;
static face_mood_t s_held = FACE_NEUTRAL;
/* What a Lua script puts on the screen (script.c): a line of text, and its own drawing on a canvas
   (240x240 RGB565 in PSRAM, made when first needed) shown instead of the face while Jarvis is idle. */
static lv_obj_t *s_script_text, *s_canvas, *s_pad;
static lv_color_t *s_canvas_buf;
static uint32_t s_text_seq = UINT32_MAX, s_draw_seq;
static bool s_drawn;

#define TALK_AFTER_US 250000            /* a press this long is talking; shorter is a tap (the
                                           microphone's 300 ms pre-roll keeps the first words) */
#define DOUBLE_TAP_US 400000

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
        s_talking = false;
        s_pressed_at_us = esp_timer_get_time();    /* talking starts in ui_helloapp_poll */
    } else if (s_pressed) {                 /* RELEASED or PRESS_LOST */
        s_pressed = false;
        if (s_talking) {
            s_talking = false;
            voice_talk(false);
        } else if (code == LV_EVENT_RELEASED) {         /* a tap, for the script */
            int64_t now = esp_timer_get_time();
            bool second = now - s_last_tap_us < DOUBLE_TAP_US;
            script_touch(second ? "double_tap" : "tap");
            s_last_tap_us = second ? 0 : now;
        }
    }
}

/* ------------------------------------------------------------------ the script's screen */
static bool font_has(const lv_font_t *font, const char *text);
static lv_color_t rgb_of(const cJSON *v)
{
    return lv_color_hex(cJSON_IsNumber(v) ? (uint32_t)v->valuedouble : 0xffffff);
}

static int num(const cJSON *sh, int i)
{
    const cJSON *v = cJSON_GetArrayItem(sh, i);
    return cJSON_IsNumber(v) ? (int)v->valuedouble : 0;
}

static bool make_canvas(void)
{
    if (!s_canvas) {
        s_canvas_buf = heap_caps_malloc(SDG_UI_SAFE_W * SDG_UI_SAFE_W * sizeof(lv_color_t), MALLOC_CAP_SPIRAM);
        if (!s_canvas_buf) {
            ESP_LOGW(TAG, "no memory for the script's drawing");
            return false;
        }
        s_canvas = lv_canvas_create(s_scr);
        lv_canvas_set_buffer(s_canvas, s_canvas_buf, SDG_UI_SAFE_W, SDG_UI_SAFE_W, LV_IMG_CF_TRUE_COLOR);
        lv_obj_set_pos(s_canvas, SDG_UI_SAFE_X, SDG_UI_SAFE_Y);
        lv_obj_clear_flag(s_canvas, LV_OBJ_FLAG_CLICKABLE);
        lv_obj_move_foreground(s_canvas);              /* over the face and the lighting, */
        lv_obj_move_foreground(s_code);                /* under the texts and the controls */
        lv_obj_move_foreground(s_caption);
        lv_obj_move_foreground(s_script_text);
        lv_obj_move_foreground(s_pad);
        lv_obj_move_foreground(lv_obj_get_parent(s_dot));
    }
    return true;
}

/* A picture (script picture()): w x h RGB565, scaled to fill the canvas (nearest pixel). */
static void render_picture(const uint16_t *px, int w, int h)
{
    if (!make_canvas()) return;
    const int S = SDG_UI_SAFE_W;
    for (int y = 0; y < S; y++) {
        const uint16_t *row = px + (y * h / S) * w;
        for (int x = 0; x < S; x++) {
            uint16_t v = row[x * w / S];                /* RGB565 */
            s_canvas_buf[y * S + x] = lv_color_make((v >> 8) & 0xf8, (v >> 3) & 0xfc, (v << 3) & 0xf8);
        }
    }
    lv_obj_invalidate(s_canvas);
}

/* shapes: badge_script's checked list ([kind, numbers..., text?, rgb, extra?]). */
static void render_drawing(const char *json)
{
    cJSON *list = cJSON_Parse(json);
    if (!cJSON_IsArray(list) || !make_canvas()) {
        cJSON_Delete(list);
        return;
    }
    lv_canvas_fill_bg(s_canvas, lv_color_black(), LV_OPA_COVER);
    for (const cJSON *sh = list->child; sh; sh = sh->next) {
        const char *kind = cJSON_GetArrayItem(sh, 0) ? cJSON_GetArrayItem(sh, 0)->valuestring : NULL;
        if (!kind) continue;
        int n = cJSON_GetArraySize(sh);
        if (!strcmp(kind, "fill")) {
            lv_canvas_fill_bg(s_canvas, rgb_of(cJSON_GetArrayItem(sh, 1)), LV_OPA_COVER);
        } else if (!strcmp(kind, "circle") || !strcmp(kind, "rect")) {
            bool circle = kind[0] == 'c';
            int at = circle ? 4 : 5;
            lv_draw_rect_dsc_t d;
            lv_draw_rect_dsc_init(&d);
            bool filled = n > at + 1 && num(sh, at + 1);
            d.bg_color = d.border_color = rgb_of(cJSON_GetArrayItem(sh, at));
            d.bg_opa = filled ? LV_OPA_COVER : LV_OPA_TRANSP;
            d.border_width = filled ? 0 : 2;
            if (circle) {
                int r = num(sh, 3);
                d.radius = LV_RADIUS_CIRCLE;
                lv_canvas_draw_rect(s_canvas, num(sh, 1) - r, num(sh, 2) - r, 2 * r, 2 * r, &d);
            } else {
                lv_canvas_draw_rect(s_canvas, num(sh, 1), num(sh, 2), num(sh, 3), num(sh, 4), &d);
            }
        } else if (!strcmp(kind, "line")) {
            lv_draw_line_dsc_t d;
            lv_draw_line_dsc_init(&d);
            d.color = rgb_of(cJSON_GetArrayItem(sh, 5));
            d.width = n > 6 ? (lv_coord_t)LV_CLAMP(1, num(sh, 6), 20) : 2;
            d.round_start = d.round_end = 1;
            lv_point_t pts[2] = {{(lv_coord_t)num(sh, 1), (lv_coord_t)num(sh, 2)}, {(lv_coord_t)num(sh, 3), (lv_coord_t)num(sh, 4)}};
            lv_canvas_draw_line(s_canvas, pts, 2, &d);
        } else if (!strcmp(kind, "arc")) {
            lv_draw_arc_dsc_t d;
            lv_draw_arc_dsc_init(&d);
            d.color = rgb_of(cJSON_GetArrayItem(sh, 6));
            d.width = n > 7 ? (lv_coord_t)LV_CLAMP(1, num(sh, 7), 40) : 4;
            int a0 = ((num(sh, 4) % 360) + 360) % 360, a1 = ((num(sh, 5) % 360) + 360) % 360;
            lv_canvas_draw_arc(s_canvas, num(sh, 1), num(sh, 2), num(sh, 3), a0, a1, &d);
        } else if (!strcmp(kind, "text")) {
            const cJSON *t = cJSON_GetArrayItem(sh, 3);
            lv_draw_label_dsc_t d;
            lv_draw_label_dsc_init(&d);
            d.color = rgb_of(cJSON_GetArrayItem(sh, 4));
            /* [5] size: 32 = the large font when it has every letter, else 16; [6] align */
            bool big = n > 5 && num(sh, 5) >= 24 && cJSON_IsString(t) && font_has(&lv_font_montserrat_32, t->valuestring);
            d.font = big ? &lv_font_montserrat_32 : zh16();
            const cJSON *al = cJSON_GetArrayItem(sh, 6);
            int x = num(sh, 1), w = SDG_UI_SAFE_W;
            if (cJSON_IsString(al) && !strcmp(al->valuestring, "center")) {
                d.align = LV_TEXT_ALIGN_CENTER;
                w = 2 * LV_MIN(x, SDG_UI_SAFE_W - x);           /* centred on x, inside the canvas */
                x -= w / 2;
            } else if (cJSON_IsString(al) && !strcmp(al->valuestring, "right")) {
                d.align = LV_TEXT_ALIGN_RIGHT;
                w = x;
                x = 0;
            }
            if (cJSON_IsString(t) && w > 0) lv_canvas_draw_text(s_canvas, x, num(sh, 2), w, &d, t->valuestring);
        }
    }
    cJSON_Delete(list);
}

/* Once a frame: the script's text line and drawing, from script.c. busy: Jarvis is not idle (the
   face shows then, as the side lighting does). */
static void script_screen(bool busy)
{
    char text[96];
    uint32_t rgb, seq;
    bool on = script_show(text, &rgb, &seq);
    if (seq != s_text_seq) {
        s_text_seq = seq;
        lv_label_set_text(s_script_text, on ? text : "");
        lv_obj_set_style_text_color(s_script_text, lv_color_hex(rgb), 0);
        const lv_font_t *f = font_has(&lv_font_montserrat_32, text) ? &lv_font_montserrat_32 : zh16();
        lv_obj_set_style_text_font(s_script_text, f, 0);
    }
    lv_obj_add_flag(s_script_text, on ? 0 : LV_OBJ_FLAG_HIDDEN);
    if (on) lv_obj_clear_flag(s_script_text, LV_OBJ_FLAG_HIDDEN);
    char *json;
    uint16_t *pic;
    int pw = 0, ph = 0;
    if (script_drawing(&s_draw_seq, &json, &pic, &pw, &ph)) {
        s_drawn = json || pic;
        if (json) render_drawing(json);
        if (pic) render_picture(pic, pw, ph);
        free(json);
        free(pic);
    }
    if (s_canvas) {
        if (s_drawn && !busy) lv_obj_clear_flag(s_canvas, LV_OBJ_FLAG_HIDDEN);
        else lv_obj_add_flag(s_canvas, LV_OBJ_FLAG_HIDDEN);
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
        if (s_talking) voice_talk(false);
        s_talking = false;
    }
    s_scr = NULL;
    s_script_text = s_canvas = NULL;                   /* (they went with the screen) */
    free(s_canvas_buf);
    s_canvas_buf = NULL;
    s_text_seq = UINT32_MAX;
    s_draw_seq = 0;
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
    s_caption = label(252, zh16());
    lv_obj_add_flag(s_caption, LV_OBJ_FLAG_HIDDEN);
    s_script_text = label(196, &lv_font_montserrat_32);    /* a Lua script's show() */
    lv_obj_add_flag(s_script_text, LV_OBJ_FLAG_HIDDEN);

    /* Hold-to-talk pad: the middle of the safe area, away from the top edge (control center). */
    lv_obj_t *pad = s_pad = lv_obj_create(s_scr);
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
    script_screen(busy);
    helmet_light_draw(style, glow, glow > 0 && !busy);
    if (v->link == JV_ONLINE && (int)v->phase != s_last_phase) {
        s_last_phase = v->phase;
        if (v->phase == VOICE_LISTENING) {
            caption("Listening", dim, 0);
        } else if (v->phase == VOICE_THINKING && v->heard[0]) {
            /* What Jarvis understood, if this font can draw it (it has ASCII and a few Chinese
               characters only); otherwise a plain "Thinking" instead of empty boxes. */
            caption(font_has(zh16(), v->heard) ? v->heard : "Thinking", dim, 6000);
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
    voice_audio_pump();               /* a script's melody */
    if (s_pressed && !s_talking && now - s_pressed_at_us >= TALK_AFTER_US) {
        s_talking = true;             /* held: talk (the pre-roll covers the wait) */
        voice_talk(true);
    }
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
