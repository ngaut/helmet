/* jv_port.h on the badge: FreeRTOS, NVS, esp_random, PSRAM. SPDX-License-Identifier: Apache-2.0 */
#include <stdarg.h>
#include <stdio.h>
#include <string.h>

#include "esp_heap_caps.h"
#include "esp_log.h"
#include "esp_random.h"
#include "esp_timer.h"
#include "esp_wifi.h"
#include "freertos/FreeRTOS.h"
#include "freertos/semphr.h"
#include "freertos/task.h"
#include "nvs.h"
#include "sdgoods_nvs.h"

#include "jv_port.h"

#define NS "jarvis"

struct jv_mutex { SemaphoreHandle_t s; };

uint32_t jv_now_ms(void) { return (uint32_t)(esp_timer_get_time() / 1000); }

void jv_sleep_ms(uint32_t ms) { vTaskDelay(pdMS_TO_TICKS(ms) ? pdMS_TO_TICKS(ms) : 1); }

uint32_t jv_random(void) { return esp_random(); }

bool jv_net_up(void)
{
    wifi_ap_record_t ap;
    return esp_wifi_sta_get_ap_info(&ap) == ESP_OK;         /* joined an access point */
}

void jv_log(const char *fmt, ...)
{
    char buf[160];
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(buf, sizeof buf, fmt, ap);
    va_end(ap);
    ESP_LOGI("jarvis", "%s", buf);
}

jv_mutex_t *jv_mutex_new(void)
{
    jv_mutex_t *m = malloc(sizeof *m);
    if (m) m->s = xSemaphoreCreateMutex();
    return m && m->s ? m : NULL;
}
void jv_lock(jv_mutex_t *m) { xSemaphoreTake(m->s, portMAX_DELAY); }
void jv_unlock(jv_mutex_t *m) { xSemaphoreGive(m->s); }

bool jv_key_load(char *buf, size_t size)
{
    sdgoods_nvs_ensure();
    nvs_handle_t h;
    if (nvs_open(NS, NVS_READONLY, &h) != ESP_OK) return false;
    size_t n = size;
    bool ok = nvs_get_str(h, "key", buf, &n) == ESP_OK && buf[0];
    nvs_close(h);
    return ok;
}

bool jv_key_save(const char *key)
{
    sdgoods_nvs_ensure();
    nvs_handle_t h;
    if (nvs_open(NS, NVS_READWRITE, &h) != ESP_OK) return false;
    bool ok = nvs_set_str(h, "key", key) == ESP_OK && nvs_commit(h) == ESP_OK;
    nvs_close(h);
    return ok;
}

void jv_key_erase(void)
{
    nvs_handle_t h;
    if (nvs_open(NS, NVS_READWRITE, &h) == ESP_OK) {
        nvs_erase_key(h, "key");
        nvs_commit(h);
        nvs_close(h);
    }
}

void *jv_alloc_big(size_t size)
{
    void *p = heap_caps_malloc(size, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    return p ? p : malloc(size);
}
