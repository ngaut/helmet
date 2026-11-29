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

/* The apps' storage (apps.c): in memory, as the page's storage is too small for pictures. Gone
   when the page reloads, like a badge whose flash was wiped: Jarvis installs the app again. */
typedef struct sim_afile {
    struct sim_afile *next;
    char path[96];
    char *data;
    size_t len;
} sim_afile_t;
static sim_afile_t *s_afiles;

static sim_afile_t *afind(const char *path)
{
    for (sim_afile_t *f = s_afiles; f; f = f->next)
        if (!strcmp(f->path, path)) return f;
    return NULL;
}

bool jv_app_write(const char *path, size_t offset, const void *data, size_t n)
{
    if (strlen(path) >= sizeof s_afiles->path) return false;
    sim_afile_t *f = afind(path);
    if (!f) {
        if (offset) return false;
        f = calloc(1, sizeof *f);
        if (!f) return false;
        snprintf(f->path, sizeof f->path, "%s", path);
        f->next = s_afiles;
        s_afiles = f;
    }
    if (!offset) f->len = 0;
    if (offset > f->len) return false;
    char *d = realloc(f->data, offset + n ? offset + n : 1);
    if (!d) return false;
    memcpy(d + offset, data, n);
    f->data = d;
    if (offset + n > f->len) f->len = offset + n;
    return true;
}

long jv_app_read(const char *path, size_t offset, void *buf, size_t n)
{
    sim_afile_t *f = afind(path);
    if (!f) return -1;
    if (offset >= f->len) return 0;
    if (n > f->len - offset) n = f->len - offset;
    memcpy(buf, f->data + offset, n);
    return (long)n;
}

long jv_app_size(const char *path)
{
    sim_afile_t *f = afind(path);
    return f ? (long)f->len : -1;
}

bool jv_app_remove(const char *path)
{
    for (sim_afile_t **p = &s_afiles; *p; p = &(*p)->next) {
        if (strcmp((*p)->path, path)) continue;
        sim_afile_t *f = *p;
        *p = f->next;
        free(f->data);
        free(f);
        break;
    }
    return true;
}

bool jv_app_rename(const char *from, const char *to)
{
    sim_afile_t *f = afind(from);
    if (!f || strlen(to) >= sizeof f->path) return false;
    if (strcmp(from, to)) jv_app_remove(to);
    snprintf(f->path, sizeof f->path, "%s", to);
    return true;
}

int jv_app_list(const char *dir, char *buf, size_t size)
{
    size_t dl = strlen(dir), used = 0;
    int count = 0;
    if (size) buf[0] = 0;
    for (sim_afile_t *f = s_afiles; f; f = f->next) {
        const char *rest = f->path;
        if (dl) {
            if (strncmp(f->path, dir, dl) || f->path[dl] != '/') continue;
            rest = f->path + dl + 1;
        }
        if (strchr(rest, '/')) continue;
        size_t k = strlen(rest);
        if (used + k + 2 > size) break;
        memcpy(buf + used, rest, k);
        used += k;
        buf[used++] = '\n';
        buf[used] = 0;
        count++;
    }
    return count;
}

long long jv_app_free(void) { return -1; }
bool jv_app_open(void) { return true; }
