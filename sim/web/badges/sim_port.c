/* See sim_port.h. Also the jv_port.h functions the firmware's visor code needs. SPDX-License-Identifier: Apache-2.0 */
#include "sim_port.h"

#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>

#include "jv_port.h"

uint32_t sim_now;
int64_t preview_now_us;
static uint32_t s_seed = 0x9e3779b9u;

void sim_set_now(uint32_t now_ms)
{
    sim_now = now_ms;
    preview_now_us = (int64_t)now_ms * 1000 + 1000;
}

__attribute__((export_name("sim_seed"))) void sim_seed(uint32_t seed)
{
    s_seed = seed ? seed : 1;
}

uint32_t sim_random(void)
{
    s_seed ^= s_seed << 13;     /* xorshift32: the page seeds it from crypto.getRandomValues */
    s_seed ^= s_seed >> 17;
    s_seed ^= s_seed << 5;
    return s_seed;
}

static void vlog(const char *fmt, va_list ap)
{
    char line[256];
    vsnprintf(line, sizeof line, fmt, ap);
    sim_js_log(line);
}

void sim_logf(const char *fmt, ...)
{
    va_list ap;
    va_start(ap, fmt);
    vlog(fmt, ap);
    va_end(ap);
}

uint32_t jv_now_ms(void) { return sim_now; }
void jv_sleep_ms(uint32_t ms) { (void)ms; }
uint32_t jv_random(void) { return sim_random(); }

void jv_log(const char *fmt, ...)
{
    va_list ap;
    va_start(ap, fmt);
    vlog(fmt, ap);
    va_end(ap);
}

struct jv_mutex { int unused; };
static struct jv_mutex s_mutex;
jv_mutex_t *jv_mutex_new(void) { return &s_mutex; }
void jv_lock(jv_mutex_t *m) { (void)m; }
void jv_unlock(jv_mutex_t *m) { (void)m; }
bool jv_key_load(char *buf, size_t size) { (void)buf; (void)size; return false; }
bool jv_key_save(const char *key) { (void)key; return false; }
void jv_key_erase(void) {}
void *jv_alloc_big(size_t size) { return malloc(size); }

/* Scratch memory the page writes strings and packets into before a call. */
static char s_scratch[4][512];
__attribute__((export_name("sim_scratch"))) char *sim_scratch(int i)
{
    return s_scratch[i & 3];
}
