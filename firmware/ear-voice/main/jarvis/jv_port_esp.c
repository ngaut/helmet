/* jv_port.h on the badge: FreeRTOS, NVS, esp_random, PSRAM. SPDX-License-Identifier: Apache-2.0 */
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "esp_attr.h"
#include "esp_heap_caps.h"
#include "esp_log.h"
#include "esp_random.h"
#include "esp_system.h"
#include "esp_timer.h"
#include "esp_wifi.h"
#include "freertos/FreeRTOS.h"
#include "freertos/idf_additions.h"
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

/* The script: an NVS blob (the 24 KB NVS partition, so at most 8 KB). The app data partition is
   not mounted in this firmware (app_data_store.c: FAT costs ~30 KB of internal DMA RAM, which the
   display needs), so a larger script runs but is not kept: Jarvis sends it again after a restart. */
#define SCRIPT_NVS_MAX (8 * 1024)

bool jv_script_store_load(char **code)
{
    *code = NULL;
    sdgoods_nvs_ensure();
    nvs_handle_t h;
    if (nvs_open(NS, NVS_READONLY, &h) != ESP_OK) return false;
    size_t n = 0;
    bool ok = nvs_get_blob(h, "script", NULL, &n) == ESP_OK && n > 0 && n <= SCRIPT_NVS_MAX;
    if (ok) {
        *code = malloc(n + 1);
        ok = *code && nvs_get_blob(h, "script", *code, &n) == ESP_OK;
        if (ok) {
            (*code)[n] = 0;
        } else {
            free(*code);
            *code = NULL;
        }
    }
    nvs_close(h);
    return ok;
}

bool jv_script_store_save(const char *code)
{
    sdgoods_nvs_ensure();
    nvs_handle_t h;
    if (nvs_open(NS, NVS_READWRITE, &h) != ESP_OK) return false;
    bool ok;
    if (!code || !*code) {
        esp_err_t e = nvs_erase_key(h, "script");
        ok = e == ESP_OK || e == ESP_ERR_NVS_NOT_FOUND;
    } else {
        size_t n = strlen(code);
        ok = n <= SCRIPT_NVS_MAX && nvs_set_blob(h, "script", code, n) == ESP_OK;
        if (!ok) nvs_erase_key(h, "script");               /* not an older script either */
    }
    ok = nvs_commit(h) == ESP_OK && ok;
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

bool jv_thread_start(const char *name, void (*fn)(void *arg), void *arg, size_t stack)
{
    /* Priority 1, like the main task that runs the screen; the stack in PSRAM. */
    return xTaskCreatePinnedToCoreWithCaps(fn, name, stack, arg, 1, NULL, tskNO_AFFINITY,
                                           MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT) == pdPASS;
}

/* Survives a panic or watchdog reset (not a power cycle: then it holds garbage, rarely the mark). */
static RTC_NOINIT_ATTR uint32_t s_script_mark;
#define SCRIPT_MARK 0x5c217a11u

void jv_script_running(bool on) { s_script_mark = on ? SCRIPT_MARK : 0; }

bool jv_script_crashed(void)
{
    esp_reset_reason_t r = esp_reset_reason();
    bool crashed = s_script_mark == SCRIPT_MARK &&
                   (r == ESP_RST_PANIC || r == ESP_RST_INT_WDT || r == ESP_RST_TASK_WDT || r == ESP_RST_WDT);
    s_script_mark = 0;
    return crashed;
}

void *jv_alloc_big(size_t size)
{
    void *p = heap_caps_malloc(size, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    return p ? p : malloc(size);
}

void *jv_realloc_slow(void *p, size_t size)
{
    if (!size) {
        free(p);
        return NULL;
    }
    void *q = heap_caps_realloc(p, size, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    return q ? q : (p ? NULL : malloc(size));      /* no PSRAM block: internal RAM for a new one */
}
