/*
 * The reactor side lighting on the right badge: listens for lighting frames over ESP-NOW (from
 * the left badge, or from a reactor controller when there is one) and searches the Wi-Fi
 * channels until it hears one. This badge joins no network: Wi-Fi runs only for ESP-NOW,
 * next to the Bluetooth motion service.
 * SPDX-License-Identifier: Apache-2.0
 */
#include "light_radio.h"

#include <string.h>

#include "esp_check.h"
#include "esp_event.h"
#include "esp_log.h"
#include "esp_netif.h"
#include "esp_now.h"
#include "esp_random.h"
#include "esp_timer.h"
#include "esp_wifi.h"
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "freertos/task.h"
#include "sdkconfig.h"

#include "helmet_light.h"

static const char *TAG = "light";

#ifdef CONFIG_EAR_MOTION_SIDE_LIGHT

typedef struct {
    uint8_t data[LIGHTING_PACKET_BYTES];
    uint8_t src[6];
    uint32_t at;
} frame_t;

static const uint8_t BROADCAST[6] = {255, 255, 255, 255, 255, 255};
static QueueHandle_t s_inbox;
static helmet_light_t s_light;
static struct { uint8_t glow; lighting_style_t style; } s_shown;
static portMUX_TYPE s_lock = portMUX_INITIALIZER_UNLOCKED;
static bool s_started;

static uint32_t now_ms(void)
{
    return (uint32_t)(esp_timer_get_time() / 1000);
}

static void on_receive(const esp_now_recv_info_t *info, const uint8_t *data, int len)
{
    if (len != LIGHTING_PACKET_BYTES || memcmp(info->des_addr, BROADCAST, sizeof BROADCAST) != 0) return;
    frame_t f = {.at = now_ms()};
    memcpy(f.data, data, sizeof f.data);
    memcpy(f.src, info->src_addr, sizeof f.src);
    (void)xQueueSend(s_inbox, &f, 0);
}

static void light_task(void *arg)
{
    uint8_t tuned = 0;
    for (;;) {
        frame_t f;
        while (xQueueReceive(s_inbox, &f, 0) == pdTRUE) {
            helmet_light_frame(&s_light, f.src, f.data, sizeof f.data, f.at);
        }
        uint32_t now = now_ms();
        uint8_t unused[LIGHTING_PACKET_BYTES];
        helmet_light_tick(&s_light, now, NULL, unused);       /* a follower: never sends */
        uint8_t ch = helmet_light_channel(&s_light, now);
        if (ch && ch != tuned) {
            if (esp_wifi_set_channel(ch, WIFI_SECOND_CHAN_NONE) == ESP_OK) {
                tuned = ch;
            }
        }
        bool active = helmet_light_active(&s_light, now);
        static bool was_active;
        if (active != was_active) {
            was_active = active;
            if (active) {
                ESP_LOGI(TAG, "following the lighting on channel %u", tuned);
            } else {
                ESP_LOGI(TAG, "no lighting heard; searching from channel %u", tuned);
            }
        }
        taskENTER_CRITICAL(&s_lock);
        s_shown.glow = helmet_light_glow(&s_light, now);
        s_shown.style = helmet_light_style(&s_light);
        taskEXIT_CRITICAL(&s_lock);
        vTaskDelay(pdMS_TO_TICKS(10));
    }
}

esp_err_t light_radio_start(void)
{
    if (s_started) return ESP_OK;
    s_inbox = xQueueCreate(8, sizeof(frame_t));
    ESP_RETURN_ON_FALSE(s_inbox, ESP_ERR_NO_MEM, TAG, "queue");
    ESP_RETURN_ON_ERROR(esp_netif_init(), TAG, "netif");
    esp_err_t err = esp_event_loop_create_default();
    ESP_RETURN_ON_FALSE(err == ESP_OK || err == ESP_ERR_INVALID_STATE, err, TAG, "event loop");
    wifi_init_config_t cfg = WIFI_INIT_CONFIG_DEFAULT();
    cfg.nvs_enable = 0;
    ESP_RETURN_ON_ERROR(esp_wifi_init(&cfg), TAG, "Wi-Fi init");
    ESP_RETURN_ON_ERROR(esp_wifi_set_storage(WIFI_STORAGE_RAM), TAG, "Wi-Fi storage");
    ESP_RETURN_ON_ERROR(esp_wifi_set_mode(WIFI_MODE_STA), TAG, "STA mode");
    ESP_RETURN_ON_ERROR(esp_wifi_start(), TAG, "Wi-Fi start");
    /* Modem sleep would miss broadcasts; Bluetooth shares the radio through coexistence. */
    ESP_RETURN_ON_ERROR(esp_wifi_set_ps(WIFI_PS_NONE), TAG, "power save");
    ESP_RETURN_ON_ERROR(esp_now_init(), TAG, "ESP-NOW");
    ESP_RETURN_ON_ERROR(esp_now_register_recv_cb(on_receive), TAG, "receive callback");

    uint8_t self[6];
    esp_wifi_get_mac(WIFI_IF_STA, self);
    helmet_light_init(&s_light, false, self, esp_random(), now_ms());
    wifi_country_t country;
    uint8_t first = 1, last = 13;
    if (esp_wifi_get_country(&country) == ESP_OK && country.nchan) {
        first = country.schan;
        last = country.schan + country.nchan - 1;
    }
    helmet_light_search(&s_light, first, last, 6);       /* the reactor's channel first */
    ESP_LOGI(TAG, "listening for the side lighting on channels %u-%u", first, last);
    if (xTaskCreatePinnedToCore(light_task, "light", 4096, NULL, 3, NULL, 0) != pdPASS) return ESP_ERR_NO_MEM;
    s_started = true;
    return ESP_OK;
}

uint8_t light_radio_glow(lighting_style_t *style)
{
    taskENTER_CRITICAL(&s_lock);
    uint8_t glow = s_shown.glow;
    *style = s_shown.style;
    taskEXIT_CRITICAL(&s_lock);
    return glow;
}

#else

esp_err_t light_radio_start(void) { return ESP_OK; }

uint8_t light_radio_glow(lighting_style_t *style)
{
    *style = (lighting_style_t)LIGHTING_DEFAULT_STYLE;
    return 0;
}

#endif
