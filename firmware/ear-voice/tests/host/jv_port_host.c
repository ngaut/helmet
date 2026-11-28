/* jv_port.h on a PC (POSIX threads, a key file). SPDX-License-Identifier: Apache-2.0 */
#include <pthread.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

#include "jv_port.h"

struct jv_mutex { pthread_mutex_t m; };

uint32_t jv_now_ms(void)
{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint32_t)(ts.tv_sec * 1000 + ts.tv_nsec / 1000000);
}

void jv_sleep_ms(uint32_t ms) { usleep(ms * 1000); }

uint32_t jv_random(void)
{
    static int seeded;
    if (!seeded) { srandom((unsigned)time(NULL) ^ (unsigned)getpid()); seeded = 1; }
    return (uint32_t)random() ^ ((uint32_t)random() << 16);
}

void jv_log(const char *fmt, ...)
{
    va_list ap;
    va_start(ap, fmt);
    fprintf(stderr, "[jv] ");
    vfprintf(stderr, fmt, ap);
    fprintf(stderr, "\n");
    va_end(ap);
}

jv_mutex_t *jv_mutex_new(void)
{
    jv_mutex_t *m = malloc(sizeof *m);
    pthread_mutex_init(&m->m, NULL);
    return m;
}
void jv_lock(jv_mutex_t *m) { pthread_mutex_lock(&m->m); }
void jv_unlock(jv_mutex_t *m) { pthread_mutex_unlock(&m->m); }

static const char *key_path(void) { const char *p = getenv("JV_KEY_FILE"); return p ? p : "/tmp/jv_key"; }

bool jv_net_up(void) { return true; }

bool jv_key_load(char *buf, size_t size)
{
    FILE *f = fopen(key_path(), "r");
    if (!f) return false;
    bool ok = fgets(buf, (int)size, f) != NULL;
    fclose(f);
    if (ok) buf[strcspn(buf, "\n")] = 0;
    return ok && buf[0];
}

bool jv_key_save(const char *key)
{
    FILE *f = fopen(key_path(), "w");
    if (!f) return false;
    fputs(key, f);
    fclose(f);
    return true;
}

void jv_key_erase(void) { remove(key_path()); }

void *jv_alloc_big(size_t size) { return malloc(size); }
