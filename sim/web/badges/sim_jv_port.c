/*
 * jv_port.h for the left badge in the web simulator: the page's clock, a sleep that returns to
 * the page (Asyncify) instead of blocking it, and the device key in place of NVS: the
 * simulator's own key from /api/sim-key (a device "web-sim" on the admin page, revocable there;
 * after a revoke it hands out a new one), or one this badge was given by pairing with a code;
 * and the badge's Lua script (script.c) in the browser's storage, as it would be in its flash.
 * One thread, so no locking.
 * SPDX-License-Identifier: Apache-2.0
 */
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "jv_port.h"
#include "sim_port.h"

SIM_IMPORT(now_ms) uint32_t js_now_ms(void);
SIM_IMPORT(sleep_ms) void js_sleep_ms(uint32_t ms);              /* async */
SIM_IMPORT(key_load) int js_key_load(char *buf, size_t size);   /* async: /api/sim-key */
SIM_IMPORT(key_save) int js_key_save(const char *key);
SIM_IMPORT(key_erase) void js_key_erase(void);
SIM_IMPORT(net_up) int js_net_up(void);                          /* this node's Wi-Fi (faults panel) */
SIM_IMPORT(script_len) int js_script_len(void);                  /* the kept Lua script's bytes, -1: none */
SIM_IMPORT(script_get) int js_script_get(char *buf, size_t size);
SIM_IMPORT(script_save) int js_script_save(const char *code);    /* "" removes it */
SIM_IMPORT(file_len) int js_file_len(const char *name);          /* a kept file's bytes, -1: none */
SIM_IMPORT(file_get) int js_file_get(const char *name, char *buf, size_t size);
SIM_IMPORT(file_save) int js_file_save(const char *name, const char *data, size_t len);   /* 0 bytes: remove */
SIM_IMPORT(file_list) int js_file_list(char *buf, size_t size);  /* "a\nb\n" */

uint32_t sim_jv_latest;       /* the latest time the firmware's code has read (see left_badge.c) */

uint32_t jv_now_us(void) { return js_now_ms() * 1000u; }   /* (the page's clock: whole ms) */

uint32_t jv_now_ms(void)
{
    sim_jv_latest = js_now_ms();
    return sim_jv_latest;
}
void jv_sleep_ms(uint32_t ms) { js_sleep_ms(ms); }
uint32_t jv_random(void) { return sim_random(); }

void jv_log(const char *fmt, ...)
{
    va_list ap;
    va_start(ap, fmt);
    sim_vlog(fmt, ap);
    va_end(ap);
}

struct jv_event { int unused; };     /* one thread: nothing waits (script.c runs from the screen's step) */
static struct jv_event s_event;
jv_event_t *jv_event_new(void) { return &s_event; }
void jv_event_set(jv_event_t *e) { (void)e; }
void jv_event_wait(jv_event_t *e, uint32_t ms) { (void)e; jv_sleep_ms(ms); }

struct jv_mutex { int unused; };
static struct jv_mutex s_mutex;
jv_mutex_t *jv_mutex_new(void) { return &s_mutex; }
void jv_lock(jv_mutex_t *m) { (void)m; }
void jv_unlock(jv_mutex_t *m) { (void)m; }
bool jv_net_up(void) { return js_net_up() != 0; }
bool jv_key_load(char *buf, size_t size) { return js_key_load(buf, size) != 0; }
bool jv_key_save(const char *key) { return js_key_save(key) != 0; }
void jv_key_erase(void) { js_key_erase(); }
void *jv_alloc_big(size_t size) { return malloc(size); }
void *jv_realloc_slow(void *p, size_t size) { if (!size) { free(p); return NULL; } return realloc(p, size); }

bool jv_script_store_load(char **code)
{
    int n = js_script_len();
    if (n <= 0) return false;
    char *b = malloc((size_t)n + 1);
    if (!b) return false;
    if (!js_script_get(b, (size_t)n + 1)) {
        free(b);
        return false;
    }
    *code = b;
    return true;
}
bool jv_script_store_save(const char *code) { return js_script_save(code ? code : "") != 0; }

bool jv_file_load(const char *name, char **data, size_t *len)
{
    int n = js_file_len(name);
    *data = NULL;
    if (n <= 0) return false;
    char *b = malloc((size_t)n + 1);
    if (!b || !js_file_get(name, b, (size_t)n + 1)) {
        free(b);
        return false;
    }
    *data = b;
    *len = (size_t)n;
    return true;
}
bool jv_file_save(const char *name, const void *data, size_t len) { return js_file_save(name, data, len) != 0; }
int jv_file_list(char names[][JV_FILE_NAME_MAX + 1], int max)
{
    static char buf[2048];
    if (!js_file_list(buf, sizeof buf)) return 0;
    int n = 0;
    for (char *p = buf, *e; n < max && (e = strchr(p, '\n')); p = e + 1) {
        *e = 0;
        if (*p && strlen(p) <= JV_FILE_NAME_MAX) snprintf(names[n++], JV_FILE_NAME_MAX + 1, "%s", p);
    }
    return n;
}

/* One thread in the page: the screen's step runs the script (script_tick). */
bool jv_thread_start(const char *name, void (*fn)(void *arg), void *arg, size_t stack)
{
    (void)name, (void)fn, (void)arg, (void)stack;
    return false;
}
void jv_script_running(bool on) { (void)on; }
bool jv_script_crashed(void) { return false; }
