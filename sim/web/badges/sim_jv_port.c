/*
 * jv_port.h for the left badge in the web simulator: the page's clock, a sleep that returns to
 * the page (Asyncify) instead of blocking it, and the device key in place of NVS: the
 * simulator's own key from /api/sim-key (a device "web-sim" on the admin page, revocable there;
 * after a revoke it hands out a new one), or one this badge was given by pairing with a code.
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
