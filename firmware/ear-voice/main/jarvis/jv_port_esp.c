/* jv_port.h on the badge: FreeRTOS, NVS, esp_random, PSRAM. SPDX-License-Identifier: Apache-2.0 */
#include <dirent.h>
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
#include "sdgoods_input.h"   /* sdgoods_touch_flash_window: around flash writes */
#include "sdgoods_nvs.h"

#include "app_data_store.h"
#include "esp_memory_utils.h"
#include "jv_app_fs.h"

#include "jv_port.h"

#define NS "jarvis"

struct jv_mutex { SemaphoreHandle_t s; };
struct jv_event { SemaphoreHandle_t s; };

jv_event_t *jv_event_new(void)
{
    jv_event_t *e = calloc(1, sizeof *e);
    if (e && !(e->s = xSemaphoreCreateBinary())) {
        free(e);
        e = NULL;
    }
    return e;
}
void jv_event_set(jv_event_t *e) { xSemaphoreGive(e->s); }
void jv_event_wait(jv_event_t *e, uint32_t ms)
{
    TickType_t t = pdMS_TO_TICKS(ms);
    xSemaphoreTake(e->s, t ? t : 1);
}

uint32_t jv_now_ms(void) { return (uint32_t)(esp_timer_get_time() / 1000); }
uint32_t jv_now_us(void) { return (uint32_t)esp_timer_get_time(); }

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
    sdgoods_touch_flash_window(150);               /* a flash write: sdgoods_input.h */
    bool ok = nvs_set_str(h, "key", key) == ESP_OK && nvs_commit(h) == ESP_OK;
    sdgoods_touch_flash_window_end();
    nvs_close(h);
    return ok;
}

/* The script: a file in the app's appdata directory (app_data_store: atomic, CRC-checked, up to
   32 KB), else an NVS blob (the 24 KB NVS partition: at most 8 KB; a larger script runs but is not
   kept, and Jarvis sends it again after a restart). One kept in NVS by an earlier firmware moves
   to the file. Flash writes happen inside the touch layer's flash window (sdgoods_input.h). */
#define SCRIPT_FILE "script.lua"
#define SCRIPT_NVS_MAX (8 * 1024)

static bool nvs_script_load(char **code)
{
    sdgoods_nvs_ensure();
    nvs_handle_t h;
    if (nvs_open(NS, NVS_READONLY, &h) != ESP_OK) return false;
    size_t n = 0;
    bool ok = nvs_get_blob(h, "script", NULL, &n) == ESP_OK && n > 0 && n <= SCRIPT_NVS_MAX;
    if (ok) {
        *code = jv_alloc_big(n + 1);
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

static bool nvs_script_save(const char *code)     /* "" removes it */
{
    sdgoods_nvs_ensure();
    nvs_handle_t h;
    if (nvs_open(NS, NVS_READWRITE, &h) != ESP_OK) return false;
    size_t n = code ? strlen(code) : 0, old = 0;
    bool had = nvs_get_blob(h, "script", NULL, &old) == ESP_OK;
    if (!n && !had) {                              /* nothing to remove: no flash write */
        nvs_close(h);
        return true;
    }
    sdgoods_touch_flash_window(n ? 400 : 150);
    bool ok;
    if (!n) {
        ok = nvs_erase_key(h, "script") == ESP_OK;
    } else {
        ok = n <= SCRIPT_NVS_MAX && nvs_set_blob(h, "script", code, n) == ESP_OK;
        if (!ok && had) nvs_erase_key(h, "script");     /* not an older script either */
    }
    ok = nvs_commit(h) == ESP_OK && ok;
    sdgoods_touch_flash_window_end();
    nvs_close(h);
    return ok;
}

bool jv_script_store_load(char **code)
{
    *code = NULL;
    size_t n;
    if (app_data_store_open()) {
        if (app_data_store_load(SCRIPT_FILE, code, &n)) return true;
        if (nvs_script_load(code)) {               /* kept by an earlier firmware: move it */
            if (app_data_store_save(SCRIPT_FILE, *code, strlen(*code))) nvs_script_save("");
            return true;
        }
        return false;
    }
    return nvs_script_load(code);
}

bool jv_script_store_save(const char *code)
{
    size_t n = code ? strlen(code) : 0;
    if (app_data_store_open()) {
        if (!app_data_store_save(SCRIPT_FILE, code, n)) return false;
        nvs_script_save("");                       /* no second copy (a no-op when there is none) */
        return true;
    }
    return nvs_script_save(code);
}

/* The files: "lib-<name>" in the app's appdata directory (app_data_store: header, CRC, atomic
   replace). Without appdata nothing is kept. */
static void file_path(const char *name, char out[40]) { snprintf(out, 40, "lib-%s", name); }

bool jv_file_load(const char *name, char **data, size_t *len)
{
    char p[40];
    file_path(name, p);
    *data = NULL;
    return app_data_store_open() && app_data_store_load(p, data, len);
}

bool jv_file_save(const char *name, const void *data, size_t len)
{
    char p[40];
    file_path(name, p);
    return app_data_store_open() && app_data_store_save(p, data, len);
}

int jv_file_list(char names[][JV_FILE_NAME_MAX + 1], int max)
{
    if (!app_data_store_open() || !app_data_store_dir()[0]) return 0;
    DIR *d = opendir(app_data_store_dir());
    if (!d) return 0;
    int n = 0;
    for (struct dirent *e; n < max && (e = readdir(d));) {
        const char *s = e->d_name;
        size_t k = strlen(s);
        if (strncmp(s, "lib-", 4) || k <= 4 || k - 4 > JV_FILE_NAME_MAX || strchr(s, '.')) continue;   /* (not "*.new") */
        snprintf(names[n++], JV_FILE_NAME_MAX + 1, "%s", s + 4);
    }
    closedir(d);
    return n;
}

/* The apps' storage (jv_app_fs.c): <app's appdata directory>/apps. Writes inside the touch layer's
   flash window; reads asked from a task whose stack is in PSRAM (the script's) run on a small
   task of their own with an internal-RAM stack, since reading flash turns off the cache that
   PSRAM is reached through. */
const char *jv_app_fs_root(void)
{
    static char root[64];
    if (!root[0] && app_data_store_open() && app_data_store_dir()[0])
        snprintf(root, sizeof root, "%s/apps", app_data_store_dir());
    return root;
}

void jv_app_fs_writing(bool on)
{
    if (on) sdgoods_touch_flash_window(SDGOODS_TOUCH_FLASH_WIN_MAX_MS);
    else sdgoods_touch_flash_window_end();
}

static struct {
    SemaphoreHandle_t lock, go, done;
    void (*fn)(void *);
    void *arg;
} s_reader;

static void reader_task(void *u)
{
    for (;;) {
        xSemaphoreTake(s_reader.go, portMAX_DELAY);
        s_reader.fn(s_reader.arg);
        xSemaphoreGive(s_reader.done);
    }
}

bool jv_app_fs_call(void (*fn)(void *arg), void *arg)
{
    int here = 0;                                  /* (a local: where this task's stack is) */
    if (!esp_ptr_external_ram(&here)) {            /* an internal-RAM stack: read here */
        fn(arg);
        return true;
    }
    static portMUX_TYPE mux = portMUX_INITIALIZER_UNLOCKED;
    taskENTER_CRITICAL(&mux);
    bool first = !s_reader.lock;
    if (first) s_reader.lock = xSemaphoreCreateMutex();
    taskEXIT_CRITICAL(&mux);
    if (!s_reader.lock) return false;
    xSemaphoreTake(s_reader.lock, portMAX_DELAY);
    if (!s_reader.go) {
        s_reader.go = xSemaphoreCreateBinary();
        s_reader.done = xSemaphoreCreateBinary();
        if (!s_reader.go || !s_reader.done ||
            xTaskCreatePinnedToCore(reader_task, "app_read", 4096, NULL, 5, NULL, tskNO_AFFINITY) != pdPASS) {
            xSemaphoreGive(s_reader.lock);
            return false;                          /* (a later call tries again with the same semaphores) */
        }
    }
    s_reader.fn = fn;
    s_reader.arg = arg;
    xSemaphoreGive(s_reader.go);
    xSemaphoreTake(s_reader.done, portMAX_DELAY);
    xSemaphoreGive(s_reader.lock);
    return true;
}

long long jv_app_free(void)
{
    if (!jv_app_fs_root()[0]) return -1;
    float mb = app_data_store_free_mb();
    return mb > 0 ? (long long)(mb * 1024 * 1024) : -1;
}

void jv_key_erase(void)
{
    nvs_handle_t h;
    if (nvs_open(NS, NVS_READWRITE, &h) == ESP_OK) {
        sdgoods_touch_flash_window(150);
        nvs_erase_key(h, "key");
        nvs_commit(h);
        sdgoods_touch_flash_window_end();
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
