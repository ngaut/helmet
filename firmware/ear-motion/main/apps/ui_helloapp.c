/* Modified by Sugarat and for the helmet ear-motion firmware: see SUGARAT_TEMPLATE.md and README.md. */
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
 * Helmet ear motion: the badge face.
 *
 * The screen shows a pair of robot eyes (ui_face.c) that tell the state at a glance:
 *   sleepy, slow breathing      waiting for the browser to connect
 *   awake, eyes follow the head streaming to the browser
 *   happy ^ ^                   nod, and when the browser connects
 *   angry                       head shake
 *   surprised + double blink    recenter (long press anywhere)
 *   sad, red caption            the IMU does not answer
 * A one-line caption appears for a few seconds when the state changes, and a small dot at the
 * bottom keeps the link state visible (cyan streaming, amber waiting, grey connected).
 *
 * While the visor is closed the reactor side lighting glows instead of the eyes (light_radio.c).
 *
 * Everything here runs on the LVGL thread; the motion task never touches LVGL. The face is
 * animated at about 30 fps from ui_helloapp_poll(). All elements stay in the 240x240 safe square.
 */

#include "ui_helloapp.h"

#include <stdio.h>

#include "esp_log.h"
#include "esp_random.h"
#include "esp_timer.h"
#include "lvgl.h"
#include "sdgoods_board.h"

#include "helmet_light_draw.h"
#include "light_radio.h"
#include "motion_service.h"
#include "ui_face.h"

LV_FONT_DECLARE(si_yuan_black_icon_16);

static const char *TAG = "ui_motion";

#define CAPTION_MS 3500
#define FRAME_US 33000

static lv_obj_t *s_scr, *s_caption, *s_dot;
static int64_t s_next_frame_us, s_caption_until_us;
static uint32_t s_seen_gestures;
static int s_last_ble = -1;
static bool s_last_imu_ok = true, s_last_calibrated = true;

static void on_menu_exit(void)
{
    s_scr = NULL;
    ESP_LOGI(TAG, "exit");
}

static void caption(const char *text, lv_color_t color)
{
    lv_label_set_text(s_caption, text);
    lv_obj_set_style_text_color(s_caption, color, 0);
    lv_obj_clear_flag(s_caption, LV_OBJ_FLAG_HIDDEN);
    s_caption_until_us = esp_timer_get_time() + CAPTION_MS * 1000LL;
}

static void on_long_press(lv_event_t *e)
{
    motion_service_recenter();      /* the gesture comes back through the snapshot and animates there */
}

void ui_helloapp_start(void)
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
    ui_face_seed(esp_random());     /* two badges should not blink in sync */
    if (!helmet_light_draw_create(s_scr)) {       /* above the eyes, below the caption */
        ESP_LOGW(TAG, "no memory for the side lighting");
    }

    s_caption = lv_label_create(s_scr);
    lv_obj_set_style_text_font(s_caption, &si_yuan_black_icon_16, 0);
    lv_obj_set_style_text_align(s_caption, LV_TEXT_ALIGN_CENTER, 0);
    lv_obj_set_width(s_caption, SDG_UI_SAFE_W);
    lv_obj_set_pos(s_caption, SDG_UI_SAFE_X, 252);
    lv_label_set_text(s_caption, "");
    lv_obj_add_flag(s_caption, LV_OBJ_FLAG_HIDDEN);

    s_dot = lv_obj_create(s_scr);
    lv_obj_remove_style_all(s_dot);
    lv_obj_set_size(s_dot, 8, 8);
    lv_obj_set_pos(s_dot, 176, 284);
    lv_obj_set_style_radius(s_dot, LV_RADIUS_CIRCLE, 0);
    lv_obj_set_style_bg_opa(s_dot, LV_OPA_COVER, 0);
    lv_obj_set_style_bg_color(s_dot, lv_color_hex(0x5a5f66), 0);
    lv_obj_clear_flag(s_dot, LV_OBJ_FLAG_CLICKABLE);

    /* A transparent pad over the middle takes the long press, away from the top edge where the
       app shell's swipe-down lives. */
    lv_obj_t *pad = lv_obj_create(s_scr);
    lv_obj_remove_style_all(pad);
    lv_obj_set_size(pad, SDG_UI_SAFE_W, 190);
    lv_obj_set_pos(pad, SDG_UI_SAFE_X, 110);
    lv_obj_add_flag(pad, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_add_event_cb(pad, on_long_press, LV_EVENT_LONG_PRESSED, NULL);

    lv_scr_load(s_scr);
    sdgoods_app_shell_bind(s_scr);
    sdgoods_app_shell_set_exit_cb(on_menu_exit);
    ESP_LOGI(TAG, "start");
}

static void on_state(const motion_snapshot_t *m)
{
    const lv_color_t dim = lv_color_hex(0x8a8f98), red = lv_color_hex(0xff5a4e);

    if (m->imu_ok != s_last_imu_ok) {
        s_last_imu_ok = m->imu_ok;
        if (!m->imu_ok) {
            caption("IMU not responding", red);
            s_caption_until_us = INT64_MAX;          /* stays until it recovers */
        } else {
            s_caption_until_us = 0;
        }
    }
    if (!m->imu_ok) {
        ui_face_set_mood(FACE_SAD);
        lv_obj_set_style_bg_color(s_dot, red, 0);
        return;
    }

    if ((int)m->ble != s_last_ble) {
        bool first = s_last_ble < 0;
        s_last_ble = m->ble;
        switch (m->ble) {
        case MOTION_BLE_STREAMING:
            caption("Connected. Hold to recenter", dim);
            ui_face_flash(FACE_HAPPY, 1200);
            break;
        case MOTION_BLE_CONNECTED:
            caption("Connected", dim);
            break;
        case MOTION_BLE_ADVERTISING:
            if (!first) {
                ui_face_flash(FACE_SAD, 1200);      /* the browser left */
            }
            caption("Waiting for browser", dim);
            break;
        default:
            caption("Bluetooth off", dim);
            break;
        }
    }
    switch (m->ble) {
    case MOTION_BLE_STREAMING:
        ui_face_set_mood(FACE_NEUTRAL);
        lv_obj_set_style_bg_color(s_dot, lv_color_hex(0x35c7e8), 0);
        break;
    case MOTION_BLE_CONNECTED:
        ui_face_set_mood(FACE_NEUTRAL);
        lv_obj_set_style_bg_color(s_dot, lv_color_hex(0x5a5f66), 0);
        break;
    default:
        ui_face_set_mood(FACE_SLEEPY);
        lv_obj_set_style_bg_color(s_dot, lv_color_hex(0xe0a13a), 0);
        break;
    }

    if (m->gyro_bias_learned != s_last_calibrated) {
        s_last_calibrated = m->gyro_bias_learned;
        if (!m->gyro_bias_learned) {
            caption("Keep still to calibrate", dim);
        }
    }
}

void ui_helloapp_poll(void)
{
    if (!s_scr) {
        return;
    }
    int64_t now = esp_timer_get_time();
    if (now < s_next_frame_us) {
        return;
    }
    s_next_frame_us = now + FRAME_US;

    motion_snapshot_t m;
    motion_service_snapshot(&m);
    on_state(&m);

    if (m.gesture_count != s_seen_gestures) {
        s_seen_gestures = m.gesture_count;
        switch (m.last_gesture) {
        case MOTION_GESTURE_NOD:
            ui_face_flash(FACE_HAPPY, 1400);
            break;
        case MOTION_GESTURE_SHAKE:
            ui_face_flash(FACE_ANGRY, 1200);
            break;
        case MOTION_GESTURE_RECENTER:
            ui_face_flash(FACE_SURPRISED, 700);
            ui_face_blink(true);
            caption("Recentered", lv_color_hex(0x8a8f98));
            break;
        default:
            break;
        }
    }

    /* While streaming the eyes follow the head; otherwise they wander on their own. */
    if (m.ble == MOTION_BLE_STREAMING && m.imu_ok) {
        ui_face_look(m.yaw / 35.0f, m.pitch / 25.0f);
    } else {
        ui_face_look(0, 0);
    }
    if (s_caption_until_us && now > s_caption_until_us) {
        s_caption_until_us = 0;
        lv_obj_add_flag(s_caption, LV_OBJ_FLAG_HIDDEN);
    }
    ui_face_tick((uint32_t)(now / 1000));

    lighting_style_t style;
    uint8_t glow = light_radio_glow(&style);
    helmet_light_draw(style, glow, glow > 0 && m.imu_ok);
}
