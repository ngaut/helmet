/* jv_port.h on the badge: FreeRTOS, NVS, esp_random, PSRAM. SPDX-License-Identifier: Apache-2.0 */
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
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
#include "app_data_store.h"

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

/* The script: a file in the app data partition when it is mounted (app_data_store), else NVS
   (small scripts only: the NVS partition is 24 KB). */
#define SCRIPT_NVS_MAX (8 * 1024)

static bool script_path(char *out, size_t size)
{
    const char *dir = app_data_store_dir();
    if (!dir || !dir[0]) return false;
    snprintf(out, size, "%s/script.lua", dir);
    return true;
}

bool jv_script_store_load(char **code)
{
    char path[160];
    *code = NULL;
    if (script_path(path, sizeof path)) {
        FILE *f = fopen(path, "rb");
        if (!f) return false;
        fseek(f, 0, SEEK_END);
        long n = ftell(f);
        fseek(f, 0, SEEK_SET);
        char *b = (n > 0 && n <= 64 * 1024) ? malloc((size_t)n + 1) : NULL;
        bool ok = b && fread(b, 1, (size_t)n, f) == (size_t)n;
        fclose(f);
        if (!ok) {
            free(b);
            return false;
        }
        b[n] = 0;
        *code = b;
        return true;
    }
    sdgoods_nvs_ensure();
    nvs_handle_t h;
    if (nvs_open(NS, NVS_READONLY, &h) != ESP_OK) return false;
    size_t n = 0;
    bool ok = nvs_get_str(h, "script", NULL, &n) == ESP_OK && n > 1;
    if (ok) {
        *code = malloc(n);
        ok = *code && nvs_get_str(h, "script", *code, &n) == ESP_OK;
        if (!ok) {
            free(*code);
            *code = NULL;
        }
    }
    nvs_close(h);
    return ok;
}

bool jv_script_store_save(const char *code)
{
    char path[160];
    if (script_path(path, sizeof path)) {
        if (!code || !*code) return remove(path) == 0 || true;
        FILE *f = fopen(path, "wb");
        if (!f) return false;
        bool ok = fwrite(code, 1, strlen(code), f) == strlen(code);
        return fclose(f) == 0 && ok;
    }
    sdgoods_nvs_ensure();
    nvs_handle_t h;
    if (nvs_open(NS, NVS_READWRITE, &h) != ESP_OK) return false;
    bool ok;
    if (!code || !*code) {
        nvs_erase_key(h, "script");
        ok = true;
    } else {
        ok = strlen(code) < SCRIPT_NVS_MAX && nvs_set_str(h, "script", code) == ESP_OK;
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
