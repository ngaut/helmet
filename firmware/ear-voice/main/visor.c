/* See visor.h. SPDX-License-Identifier: Apache-2.0 */
#include "visor.h"
#include "script.h"

#include <stdio.h>
#include <string.h>

#include "esp_log.h"
#include "esp_mac.h"
#include "esp_now.h"
#include "esp_random.h"
#include "esp_wifi.h"
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "freertos/task.h"
#include "sdkconfig.h"

#include "head.h"
#include "helmet_light.h"
#include "jv_head_pose.h"
#include "jv_port.h"
#include "jv_visor_link.h"

static const char *TAG = "visor";

#ifdef CONFIG_JV_VISOR

typedef struct {
    uint8_t data[JV_SERVO_BYTES];        /* a servo packet, or a 16-byte lighting frame */
    uint8_t len;
    uint8_t src[ESP_NOW_ETH_ALEN];
    uint32_t at;
} packet_t;

static const uint8_t BROADCAST[ESP_NOW_ETH_ALEN] = {255, 255, 255, 255, 255, 255};
static jv_visor_link_t s_link;
static jv_head_pose_tx_t s_head_tx;     /* radio task only */
static helmet_light_t s_light;            /* radio task only */
static struct { uint8_t glow; lighting_style_t style; } s_shown;
static portMUX_TYPE s_shown_lock = portMUX_INITIALIZER_UNLOCKED;
static bool s_started;
static uint8_t s_receiver[ESP_NOW_ETH_ALEN];
static bool s_has_receiver;          /* false: the image's MAC is the placeholder 00:00:00:00:00:00 */
static QueueHandle_t s_inbox;

/* Wi-Fi task: servo replies from the receiver (the lighting leader follows no one's frames). */
static void on_receive(const esp_now_recv_info_t *info, const uint8_t *data, int len)
{
    bool servo = len == JV_SERVO_BYTES && memcmp(info->src_addr, s_receiver, sizeof s_receiver) == 0;
    bool light = len == LIGHTING_PACKET_BYTES && memcmp(info->des_addr, BROADCAST, sizeof BROADCAST) == 0;
    if (!servo && !light) return;
    packet_t p = {.len = (uint8_t)len, .at = jv_now_ms()};
    memcpy(p.data, data, (size_t)len);
    memcpy(p.src, info->src_addr, sizeof p.src);
    (void)xQueueSend(s_inbox, &p, 0);
}

static void send_packet(const jv_servo_msg_t *m, void *user)
{
    if (!s_has_receiver) return;          /* (never answers, so the visor cap never comes) */
    jv_servo_msg_t out = *m;
    uint8_t primary = 0;
    wifi_second_chan_t second;
    if (esp_wifi_get_channel(&primary, &second) != ESP_OK) return;
    out.channel = primary;                 /* the receiver drops packets from another channel */
    uint8_t bytes[JV_SERVO_BYTES];
    jv_servo_encode(bytes, &out);
    esp_err_t err = esp_now_send(s_receiver, bytes, sizeof bytes);
    if (err != ESP_OK && m->type != JV_SERVO_QUERY) {
        ESP_LOGW(TAG, "send: %s", esp_err_to_name(err));
    }
}

static void radio_task(void *arg)
{
    for (;;) {
        packet_t p;
        while (xQueueReceive(s_inbox, &p, 0) == pdTRUE) {
            if (p.len == JV_SERVO_BYTES) {
                jv_visor_link_packet(&s_link, p.data, p.len, p.at);
            } else {
                helmet_light_frame(&s_light, p.src, p.data, p.len, p.at);
            }
        }
        uint32_t now = jv_now_ms();
        jv_visor_link_tick(&s_link, now, send_packet, NULL);
        /* The turret listens to this for its interlock (jv_visor_status.h). */
        uint8_t status[JV_VISOR_STATUS_BYTES];
        if (jv_visor_link_status(&s_link, now, status)) (void)esp_now_send(BROADCAST, status, sizeof status);
        /* ...and to this for the head's angles (jv_head_pose.h): it has no IMU of its own. */
        head_state_t h;
        uint8_t pose[JV_HEAD_POSE_BYTES];
        if (head_get(&h) && jv_head_pose_tx(&s_head_tx, now, h.yaw, h.pitch, h.gyro, h.at_ms, pose)) {
            (void)esp_now_send(BROADCAST, pose, sizeof pose);
        }

        /* This badge leads the side lighting from the visor state. */
        jv_visor_view_t v = jv_visor_link_view(&s_link);
        helmet_light_visor_t lv = {.online = v.online, .open = v.position == JV_SERVO_OPEN, .moving = v.moving};
        script_visor(lv.online, lv.open, lv.moving);
        int hs, hg;                                   /* a Lua script may hold the lighting (script.c) */
        if (script_light(&hs, &hg)) helmet_light_hold(&s_light, hs, hg);
        else helmet_light_hold(&s_light, -1, -1);
        uint8_t frame[LIGHTING_PACKET_BYTES];
        if (helmet_light_tick(&s_light, now, &lv, frame)) {
            (void)esp_now_send(BROADCAST, frame, sizeof frame);
        }
        taskENTER_CRITICAL(&s_shown_lock);
        s_shown.glow = helmet_light_glow(&s_light, now);
        s_shown.style = helmet_light_style(&s_light);
        taskEXIT_CRITICAL(&s_shown_lock);
        vTaskDelay(pdMS_TO_TICKS(10));
    }
}

esp_err_t visor_start(jv_client_t *client, const char *base_caps)
{
    if (s_started) return ESP_OK;
    if (sscanf(CONFIG_JV_VISOR_RECEIVER_MAC, "%2hhx:%2hhx:%2hhx:%2hhx:%2hhx:%2hhx", &s_receiver[0], &s_receiver[1],
               &s_receiver[2], &s_receiver[3], &s_receiver[4], &s_receiver[5]) != 6) {
        ESP_LOGE(TAG, "bad receiver MAC \"%s\"", CONFIG_JV_VISOR_RECEIVER_MAC);
        return ESP_ERR_INVALID_ARG;
    }
    /* The published image holds 00:00:00:00:00:00: scripts/badge.py flash writes this helmet's
       receiver MAC (local/hardware.json) in its place. Without one, everything but the visor runs. */
    static const uint8_t none[ESP_NOW_ETH_ALEN] = {0};
    s_has_receiver = memcmp(s_receiver, none, sizeof none) != 0;
    uint8_t own[6];
    esp_wifi_get_mac(WIFI_IF_STA, own);
    /* The receiver must list this MAC as a controller (its SERVO_*_PEER_MAC build options). */
    ESP_LOGI(TAG, "this badge's STA MAC " MACSTR ", visor receiver " MACSTR, MAC2STR(own), MAC2STR(s_receiver));

    s_inbox = xQueueCreate(8, sizeof(packet_t));
    if (!s_inbox) return ESP_ERR_NO_MEM;
    esp_err_t err = esp_now_init();
    if (err != ESP_OK) return err;
    esp_now_peer_info_t peer = {.channel = 0, .ifidx = WIFI_IF_STA, .encrypt = false};   /* 0 = current channel */
    memcpy(peer.peer_addr, s_receiver, sizeof s_receiver);
    err = s_has_receiver ? esp_now_add_peer(&peer) : ESP_OK;
    if (!s_has_receiver) ESP_LOGW(TAG, "no visor receiver MAC in this image: the visor stays off");
    if (err == ESP_OK) {
        memcpy(peer.peer_addr, BROADCAST, sizeof BROADCAST);          /* lighting frames, visor status */
        err = esp_now_add_peer(&peer);
    }
    if (err == ESP_OK) err = esp_now_register_recv_cb(on_receive);
    if (err != ESP_OK) {
        esp_now_deinit();
        return err;
    }
    /* The receiver's replies arrive unannounced: no modem sleep while the
       badge drives the visor (voice.c leaves it off too). */
    esp_wifi_set_ps(WIFI_PS_NONE);
    jv_visor_link_init(&s_link, client, base_caps, esp_random());
    jv_head_pose_tx_init(&s_head_tx, jv_now_ms());
    jv_visor_set_speeds(&s_link.visor, CONFIG_JV_VISOR_OPEN_SPEED, CONFIG_JV_VISOR_CLOSE_SPEED);
    helmet_light_init(&s_light, true, own, esp_random(), jv_now_ms());
    if (xTaskCreatePinnedToCore(radio_task, "visor", 4096, NULL, 4, NULL, 0) != pdPASS) return ESP_ERR_NO_MEM;
    s_started = true;
    return ESP_OK;
}

bool visor_command(uint32_t id, const char *name, const char *args_json)
{
    return s_started && jv_visor_link_command(&s_link, id, name, args_json);
}

bool visor_active(void)
{
    return s_started;
}

jv_visor_view_t visor_view(void)
{
    return s_started ? jv_visor_link_view(&s_link) : (jv_visor_view_t){0};
}

uint8_t visor_light(lighting_style_t *style)
{
    taskENTER_CRITICAL(&s_shown_lock);
    uint8_t glow = s_shown.glow;
    *style = s_shown.style;
    taskEXIT_CRITICAL(&s_shown_lock);
    return glow;
}

#else

esp_err_t visor_start(jv_client_t *client, const char *base_caps)
{
    ESP_LOGI(TAG, "visor control is off in this build");
    return ESP_OK;
}

bool visor_command(uint32_t id, const char *name, const char *args_json) { return false; }

bool visor_active(void) { return false; }

jv_visor_view_t visor_view(void) { return (jv_visor_view_t){0}; }

uint8_t visor_light(lighting_style_t *style)
{
    *style = (lighting_style_t)LIGHTING_DEFAULT_STYLE;
    return 0;
}

#endif
