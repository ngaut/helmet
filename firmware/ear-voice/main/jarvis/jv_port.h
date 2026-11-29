/*
 * What the Jarvis client needs from the platform. jv_port_esp.c implements it on the badge
 * (FreeRTOS, NVS, esp_random); tests/host/jv_port_host.c implements it on a PC, so the same
 * client code runs against the real Jarvis server in tests.
 * Sockets are plain BSD sockets on both (lwIP on the badge).
 * SPDX-License-Identifier: Apache-2.0
 */
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

uint32_t jv_now_ms(void);
uint32_t jv_now_us(void);          /* microseconds, wrapping (for measuring) */
void jv_sleep_ms(uint32_t ms);
uint32_t jv_random(void);
void jv_log(const char *fmt, ...) __attribute__((format(printf, 1, 2)));

/* A wake-up for a waiting task: jv_event_set from any task (one pending at most), jv_event_wait
   returns when it is set or after `ms`. */
typedef struct jv_event jv_event_t;
jv_event_t *jv_event_new(void);
void jv_event_set(jv_event_t *e);
void jv_event_wait(jv_event_t *e, uint32_t ms);

typedef struct jv_mutex jv_mutex_t;
jv_mutex_t *jv_mutex_new(void);
void jv_lock(jv_mutex_t *m);
void jv_unlock(jv_mutex_t *m);

/* The device key from pairing, kept across restarts (NVS on the badge). */
bool jv_key_load(char *buf, size_t size);
bool jv_key_save(const char *key);
void jv_key_erase(void);

/* The network is up (Wi-Fi joined, an address), so a failed discovery means no Jarvis rather
   than no Wi-Fi. */
bool jv_net_up(void);

/* The badge's script (Lua source, badge_script.h), kept across restarts. load: a heap copy in
   *code (free it), false if there is none. save: "" removes it. Not from a task whose stack is in
   PSRAM (jv_thread_start): flash writes need an internal-RAM stack. */
bool jv_script_store_load(char **code);
bool jv_script_store_save(const char *code);

/* Named files Jarvis keeps on the badge (script.c: the Lua libraries), kept across restarts.
   name: a-z, 0-9 and _ (24 at most). load: a heap copy (PSRAM, a NUL after the bytes) in *data
   and its length; false if there is none. save: len 0 removes it; false when it could not be kept
   (no appdata: the badge then holds it until the next restart). list: the names kept, written into
   names[max][25]; returns how many. Like the script store: not from a PSRAM-stack task. */
#define JV_FILE_NAME_MAX 24
bool jv_file_load(const char *name, char **data, size_t *len);
bool jv_file_save(const char *name, const void *data, size_t len);
int jv_file_list(char names[][JV_FILE_NAME_MAX + 1], int max);

/* The apps' storage (apps.c): files under one directory, kept across restarts (the badge:
   <app's appdata directory>/apps on the FAT partition; a PC: $JV_APPS_DIR; the web simulator:
   memory). path: relative, '/' between parts (apps.c checks them). write: n bytes at `offset`
   (0 creates or empties the file first), making the folders it needs. read: up to n bytes from
   `offset`, returns how many, -1 when there is no such file. size: -1 when none. remove: a file.
   rename: `from` becomes `to`, replacing it. list: the names in a folder, each followed by '\n',
   returns how many, -1 when there is no such folder. free: bytes free, -1 unknown.
   open: mount the storage and get ready (the badge: its reading task); call it before the rest.
   Writes, removes and renames: not from a PSRAM-stack task (the network task does them). Reads,
   sizes and lists: from any task (the badge hands those to a small task of its own when asked
   from a PSRAM stack, which cannot touch flash). */
bool jv_app_open(void);       /* once, at start, from a task that may touch flash: false = no storage */
bool jv_app_write(const char *path, size_t offset, const void *data, size_t n);
long jv_app_read(const char *path, size_t offset, void *buf, size_t n);
long jv_app_size(const char *path);
bool jv_app_remove(const char *path);
bool jv_app_rename(const char *from, const char *to);
int jv_app_list(const char *dir, char *buf, size_t size);
long long jv_app_free(void);

/* A task with a `stack`-byte stack that may be in slow memory (PSRAM on the badge: such a task
   must not touch flash). false when the platform has none (the web simulator). */
bool jv_thread_start(const char *name, void (*fn)(void *arg), void *arg, size_t stack);

/* The script crash guard: jv_script_running(true) while a script runs. jv_script_crashed() is
   true (once, at start) when the badge restarted after a crash (panic, watchdog) while one ran. */
void jv_script_running(bool on);
bool jv_script_crashed(void);

/* Large buffers (PSRAM on the badge). */
void *jv_alloc_big(size_t size);
/* realloc for many small blocks that need not be fast (a script's Lua state): PSRAM on the badge.
   size 0 frees. */
void *jv_realloc_slow(void *p, size_t size);

#ifdef __cplusplus
}
#endif
