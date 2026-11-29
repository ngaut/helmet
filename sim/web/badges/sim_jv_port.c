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
#include <stdlib.h>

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

uint32_t sim_jv_latest;       /* the latest time the firmware's code has read (see left_badge.c) */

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

/* One thread in the page: the screen's step runs the script (script_tick). */
bool jv_thread_start(const char *name, void (*fn)(void *arg), void *arg, size_t stack)
{
    (void)name, (void)fn, (void)arg, (void)stack;
    return false;
}
void jv_script_running(bool on) { (void)on; }
bool jv_script_crashed(void) { return false; }
