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
 *                                 "mood"     (mood)                 the face's mood now, as the screen shows
 *                                                                    it (listening: surprised; thinking: thinking)
 *                                 "touch"    (kind, x, y)           "tap" / "double_tap" on the face, x, y on
 *                                                                    the 240 x 240 canvas (outside: the ring)
 *   face(mood)                  show a mood (neutral, happy, sad, surprised, thinking, sleepy, ...);
 *                               face(nil) gives the face back to Jarvis and the firmware
 *   light(style, glow)          the side lighting: style "core" / "ring" / "arcs", glow 0..255 (both
 *                               ears, with the reactor's fades; a reactor controller still wins);
 *                               light(nil) gives it back to the visor
 *   show(text [, ms [, color]])   a line of text on the screen (default 3 s; 0 = until show(nil))
 *   draw(shapes) / draw(nil)    the script's own picture instead of the face: a list of
 *                                 {"fill", color}, {"circle", x, y, r, color [, filled]},
 *                                 {"rect", x, y, w, h, color [, filled]}, {"line", x1, y1, x2, y2, color [, width]},
 *                                 {"arc", x, y, r, from_deg, to_deg, color [, width]}, {"text", x, y, text, color [, size [, align]]}
 *                               (size 16 or 32: 32 when the large font has every letter; align
 *                               "left", "center" (on x) or "right" (ending at x))
 *                               (x, y in 0..239; colours by name or "#rrggbb")
 *   tone(freq, ms [, volume]) -> ok      a beep through the speaker (not while Jarvis speaks)
 *   melody({{freq, ms [, volume]}, ...}) -> ok   freq 0 = a rest; at most 64 notes, 8 s
 *   battery() -> percent | nil
 *   mic_level() -> 0..100 | nil   how loud it is around the wearer now
 *   voice_level() -> 0..100       how loud Jarvis's voice is now (0 while it does not speak)
 *   brightness(percent) / brightness(nil)   the screen's backlight (5..100)
 *   Through Jarvis (on the Mac; fn(result) or fn(nil, error); false when it cannot be sent). The
 *   Mac decides what a program may do (server/jarvis/grants.py: camera, move, internet, speak,
 *   converse, commands); a call it was not granted gets fn(nil, "not allowed: ..."):
 *     say(text)                 Jarvis says it
 *     ask(prompt, fn)           an answer from Jarvis's language model (a request: 64 KB of JSON)
 *     jarvis(tool, args, fn)    a helmet tool: visor_set, turret_aim, turret_home, look, badge_face,
 *                               status_get, time_now
 *     clock(fn)                 the local date and time {year, month, day, hour, min, sec, wday}
 *     remember(key, value) / recall(key, fn)   values kept on the Mac across restarts
 *     fetch(url, fn)            fn({status, type, body | json}): a public web page or API (GET)
 *     tell(text)                a whole turn, marked as coming from the program
 *     status(text)              a line in Jarvis's status note (what the program is doing); nil clears
 *     picture(source [, fn])    a picture on the screen instead of the face: "camera" (what the
 *                               helmet's camera sees) or the URL of a public image; picture(nil) ends it
 *     command(name, description, fn)   a new tool for Jarvis's language model: when the wearer asks
 *                               for it, Jarvis calls fn(details) and uses what it returns;
 *                               command(name) removes it; 8 at most
 *   send(name, data) -> ok      a script_event to Jarvis (data: a table / number / string / bool,
 *                               at most 16 KB of JSON; what JSON cannot hold, or nested deeper than
 *                               8, becomes null). At most 20 at once, then 10 a second: false when
 *                               over that, or when the link's queue is full
 *   gfx: a 240 x 240 frame buffer the script draws into and shows (realtime; colours as names,
 *   "#rrggbb" or 0xrrggbb):
 *     gfx.clear(color), gfx.rect(x, y, w, h, color), gfx.pixels(x, y, w, h, rgb565_le_string),
 *     gfx.text(x, y, text, color [, size [, align]]) -> width, gfx.present() (shows what changed),
 *     gfx.release() (the face again), gfx.face(on): the frame buffer is the face (a face
 *     style): it shows while Jarvis listens, thinks and speaks too, and a press on it talks to
 *     Jarvis instead of reaching the script (until gfx.face(false), draw(nil) or gfx.release())
 *   on("frame", function(dt_ms, n)) every display frame; touch() -> down, x, y (canvas pixels);
 *   imu() -> pitch, roll, yaw (deg: + nod down, + right ear down, + turn right; yaw drifts),
 *   gx, gy, gz (deg/s, head frame: x right, y forward, z up), ax, ay, az (g), still; nil without
 *   an IMU. on("gesture", function(name)): "nod", "shake";
 *   perf() -> {fps, lua_ms, max_lua_ms, frames, over, touch_ms, screen_ms, memory_kb, image_kb}
 *   use(name) -> value            a library kept on the badge (Jarvis sends them): runs it once,
 *                               with the program's globals, and returns what it returns (true if
 *                               nothing); later calls return the same value. name: a-z, 0-9, _
 *   Apps: a program can be an app Jarvis installed on the badge (many files: Lua modules, pictures,
 *   sounds, videos, data; up to 2 MB of memory):
 *     app(name)                 run the app's main.lua (once, like use); one app per program
 *     use(name)                 in an app: its module "<name>.lua" first ("enemies", "lib/path")
 *     readfile(path) -> text | nil, error   a file of the app
 *     gfx.load(path) -> w, h | nil, error   decode a picture now (at the start, not mid-game)
 *     gfx.image(path, x, y [, sx, sy, sw, sh]) -> w, h   draw a picture (or a part of it: a sprite
 *                               sheet); transparent parts let what is below show. Pictures stay
 *                               decoded (2 MB of them; the least recently drawn go first)
 *     sound.play(path [, {volume = 0..100, loop = bool}]) -> id | nil, error   a sound of the app
 *                               (4 at once, mixed; each at most 2 MB, about 4 minutes); they pause
 *                               while Jarvis speaks. on("sound_done", function(id)) when one ends
 *     sound.stop([id]) (all without id), sound.playing([id]) -> bool
 *     video.play(path [, {loop = bool, volume = 0..100, sound = bool}]) -> id, w, h | nil, error
 *                               a video of the app (one at a time; the next replaces it; at most
 *                               240 x 240): it plays with its sound and pauses with it while
 *                               Jarvis speaks. gfx.video(id, x, y) -> w, h draws the frame due now
 *                               (the last once it ended; nil when the video is gone): call it in
 *                               on("frame"). on("video_done", function(id)) when it ends (not
 *                               looping); video.stop([id]), video.playing([id]) -> bool
 *   string, table, math, utf8, coroutine and the safe base functions
 *
 * Limits: memory (default 256 KB; an app's manifest may ask for up to 2 MB), VM instructions per call (default 2 million; pattern-matching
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
    BADGE_SCRIPT_MAX_PATH = 63,            /* a file's path in an app */
    BADGE_SCRIPT_MAX_APP_MEMORY = 2048 * 1024,   /* what an app's manifest may ask for */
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
    /* show: text NULL hides it; ms 0 = until hidden. draw: a JSON list of checked shapes ([kind,
       numbers..., text?, rgb, extra?]), NULL gives the screen back. sound: JSON [[freq, ms,
       volume], ...], false when it cannot play now. battery: percent, -1 unknown. call: a request
       for Jarvis (answer with badge_script_reply), false when it cannot be sent. */
    void (*show)(const char *text, int ms, uint32_t rgb, void *user);
    void (*draw)(const char *shapes_json, void *user);
    bool (*sound)(const char *notes_json, void *user);
    int (*battery)(void *user);
    bool (*call)(int id, const char *op, const char *args_json, void *user);
    /* brightness: the screen's backlight in percent, -1 = back to the firmware's. mic_level: how
       loud the microphone hears it now, 0..100 (-1 unknown). */
    void (*brightness)(int percent, void *user);
    int (*mic_level)(void *user);
    /* voice_level: how loud Jarvis's voice is now, 0..100 (0 when it does not speak). fb_face: the
       script's gfx.face(on) (the frame buffer is the face). NULL: none. */
    int (*voice_level)(void *user);
    void (*fb_face)(bool on, void *user);
    /* The library `name`'s Lua source for use(): a malloc'd copy (freed by the caller) and its
       length, or NULL when the badge has none. */
    char *(*lib)(const char *name, size_t *len, void *user);
    /* Apps (app()): app_info: the memory the app `name` asks for in KB (0: the default), -1 when
       the badge has no such app. app_file: the file `path` of the app (as its manifest names it):
       a malloc'd copy (freed by the caller) and its length, NULL when there is none. From the
       owning task; they may wait for flash. */
    int (*app_info)(const char *name, void *user);
    char *(*app_file)(const char *app, const char *path, size_t *len, void *user);
    /* An app's sounds (sound.play): sound_play takes a file's bytes (malloc'd; the host frees them
       when the sound ends, or at once when it cannot play it) and returns the sound's id (> 0), or
       0 with *why. sound_stop: that sound. The host reports each sound that ends by itself with
       badge_script_event(s, "sound_done", "[id]"). Any thread. NULL: no speaker. */
    int (*sound_play)(void *file, size_t len, int volume, bool loop, const char **why, void *user);
    void (*sound_stop)(int id, void *user);
    /* sound_ms: how much of the sound `id` the speaker has played so far, in ms (every loop
       counted; what is still queued for the speaker not yet): a video's clock. -1 when it is not
       playing. Any thread. app_read: n bytes of the app's file `path` from offset into buf; how
       many were read, -1 when there is no such file; buf NULL: the file's size. From the owning
       task; it may wait for flash. */
    int (*sound_ms)(int id, void *user);
    long (*app_read)(const char *app, const char *path, size_t offset, void *buf, size_t n, void *user);
    /* A script error (load or runtime), already logged: e.g. to tell Jarvis. */
    void (*error)(const char *message, void *user);
    void *(*realloc)(void *p, size_t size);   /* NULL = realloc / free; size 0 frees */
    /* The frame buffer (gfx): present copies the rectangle [x0, x1) x [y0, y1) of fb (240 x 240,
       RGB565) to the screen; the screen then shows it instead of the face until draw(NULL). text
       draws UTF-8 text into fb (240 wide, RGB565) with its top-left at x, y, size 16 or 32, and
       returns its width (fb NULL: only measures); NULL where the platform has no fonts. */
    void (*present)(const uint16_t *fb, int x0, int y0, int x1, int y1, void *user);
    int (*text)(uint16_t *fb, int x, int y, const char *text, uint32_t rgb, int size, void *user);
    uint32_t (*now_us)(void *user);        /* for perf(); NULL = now_ms * 1000 */
    /* The head now: pitch, roll, yaw (deg), gyro x y z (deg/s), accel x y z (g), still (0/1); false: no IMU */
    bool (*imu)(float out[10], void *user);
    void *user;
    size_t mem_limit;                      /* 0 = 256 KB */
    uint32_t step_limit;                   /* 0 = 2,000,000 VM instructions per call */
    uint32_t frame_step_limit;             /* per frame (on "frame"); 0 = step_limit */
} badge_script_host_t;

typedef struct badge_script badge_script_t;

/* The names and paths the badge takes (Jarvis checks the same, apps.py): a library's or an app's
   name is a-z, 0-9 and _, starting with a letter, 24 at most; a path in an app is letters, digits
   and _ - . with '/' between parts, no part starting with '.', 63 at most. */
bool badge_script_name_ok(const char *name);
bool badge_script_path_ok(const char *path);

badge_script_t *badge_script_new(const badge_script_host_t *host);

/* Replace the running script with `code` (NULL or "" = no script) and run its top level and the
   "start" event. Returns NULL, or the error (valid until the next call); on an error no script
   runs. Whatever the old script held (face, light) is given back first. */
const char *badge_script_load(badge_script_t *s, const char *name, const char *code);

/* Queue an event for the script: args_json is a JSON array of the handler's arguments (NULL = no
   arguments). Any thread; dropped when 16 are already waiting. */
void badge_script_event(badge_script_t *s, const char *name, const char *args_json);

/* Jarvis's answer to a call (host.call's id): ok with data_json (any JSON value), or not ok with
   data_json a JSON string (the error). Any thread. */
void badge_script_reply(badge_script_t *s, int id, bool ok, const char *data_json);

/* Run queued events and due timers. Call every ~10-50 ms from the owning task. */
void badge_script_tick(badge_script_t *s);

/* The screen's frame: the latest touch (down, and x, y on the 240 x 240 canvas; at_ms when it
   last changed) and then the script's on("frame", dt_ms) handler, which draws with gfx and calls
   gfx.present(). From the owning task, once per display frame. */
void badge_script_touch(badge_script_t *s, bool down, int x, int y, uint32_t at_ms);
void badge_script_frame(badge_script_t *s);
bool badge_script_wants_frames(badge_script_t *s);   /* it has an on("frame") handler */
/* How long the last presented frame took from there to the screen (the host measures it). */
void badge_script_shown(badge_script_t *s, uint32_t present_to_screen_us);

bool badge_script_running(const badge_script_t *s);
const char *badge_script_name(const badge_script_t *s);
size_t badge_script_memory(const badge_script_t *s);   /* bytes the script's Lua state holds */

void badge_script_free(badge_script_t *s);

#ifdef __cplusplus
}
#endif
