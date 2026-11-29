/*
 * Lua scripts on the badge: new behaviour without new firmware.
 *
 * Jarvis pushes a script (signed with the badge's own key, see jv_client.c and PROTOCOL.md); the
 * badge keeps it and runs it here, in a sandboxed Lua 5.4. The firmware stays in charge of what
 * must be fast or safe (audio, IMU fusion, Wi-Fi, keys); a script decides what the screen, the
 * side lighting and the face do, and talks to Jarvis.
 *
 * What a script can use (the whole API; there is no io, os, package, debug, load or require):
 *
 *   print(...)                  to the badge log
 *   now()                       milliseconds since boot
 *   after(ms, fn) -> id         call fn once, ms from now
 *   every(ms, fn) -> id         call fn every ms (at least 20); it stops if fn raises an error
 *   cancel(id)
 *   on(event, fn)               one handler per event; fn = nil removes it. Events:
 *                                 "start"    ()                     once, after the script loaded
 *                                 "phase"    (phase)                listening / thinking / speaking / idle
 *                                 "link"     (state, detail)        finding / pairing / connecting / online / offline
 *                                 "text"     (kind, text)           "transcript" (what Jarvis heard) / "reply"
 *                                 "message"  (data)                 a script_msg from Jarvis (any JSON value)
 *                                 "visor"    ({online, open, moving})
 *   face(mood)                  show a mood (neutral, happy, sad, surprised, thinking, sleepy, ...);
 *                               face(nil) gives the face back to Jarvis and the firmware
 *   light(style, glow)          the side lighting: style "core" / "ring" / "arcs", glow 0..255 (both
 *                               ears, with the reactor's fades; a reactor controller still wins);
 *                               light(nil) gives it back to the visor
 *   send(name, data) -> ok      a script_event to Jarvis (data: a table / number / string / bool,
 *                               at most 4 KB of JSON; what JSON cannot hold, or nested deeper than
 *                               8, becomes null). At most 20 at once, then 10 a second: false when
 *                               over that, or when the link's queue is full
 *   string, table, math, utf8, coroutine and the safe base functions
 *
 * Limits: memory (default 256 KB), VM instructions per call (default 2 million; pattern-matching
 * steps count too, with Lua built with LUA_BADGE), nested C calls (LUAI_MAXCCALLS, 40 on the
 * badge: each can take over 1 KB of C stack), timers (16). A script over a limit gets a Lua error
 * in that call; errors are logged and reported, the badge carries on. Not thread-safe except
 * badge_script_event(): one task owns the script (on the badge, one with a large stack) and calls
 * badge_script_load() and badge_script_tick().
 *
 * Portable (tested on a PC, run by the web simulator). SPDX-License-Identifier: Apache-2.0
 */
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

enum {
    BADGE_SCRIPT_MAX_CODE = 32 * 1024,     /* bytes of Lua source */
    BADGE_SCRIPT_NO_STYLE = -1,
};

typedef struct {
    uint32_t (*now_ms)(void *user);
    void (*log)(const char *line, void *user);
    void (*lock)(void *user);              /* guards the event queue (badge_script_event from other tasks) */
    void (*unlock)(void *user);
    /* Output. mood NULL / style BADGE_SCRIPT_NO_STYLE = give it back to the firmware. */
    void (*face)(const char *mood, void *user);
    void (*light)(int style, int glow, void *user);
    bool (*send)(const char *name, const char *data_json, void *user);   /* false: not queued */
    /* A script error (load or runtime), already logged: e.g. to tell Jarvis. */
    void (*error)(const char *message, void *user);
    void *(*realloc)(void *p, size_t size);   /* NULL = realloc / free; size 0 frees */
    void *user;
    size_t mem_limit;                      /* 0 = 256 KB */
    uint32_t step_limit;                   /* 0 = 2,000,000 VM instructions per call */
} badge_script_host_t;

typedef struct badge_script badge_script_t;

badge_script_t *badge_script_new(const badge_script_host_t *host);

/* Replace the running script with `code` (NULL or "" = no script) and run its top level and the
   "start" event. Returns NULL, or the error (valid until the next call); on an error no script
   runs. Whatever the old script held (face, light) is given back first. */
const char *badge_script_load(badge_script_t *s, const char *name, const char *code);

/* Queue an event for the script: args_json is a JSON array of the handler's arguments (NULL = no
   arguments). Any thread; dropped when 16 are already waiting. */
void badge_script_event(badge_script_t *s, const char *name, const char *args_json);

/* Run queued events and due timers. Call every ~10-50 ms from the owning task. */
void badge_script_tick(badge_script_t *s);

bool badge_script_running(const badge_script_t *s);
const char *badge_script_name(const badge_script_t *s);
size_t badge_script_memory(const badge_script_t *s);   /* bytes the script's Lua state holds */

void badge_script_free(badge_script_t *s);

#ifdef __cplusplus
}
#endif
