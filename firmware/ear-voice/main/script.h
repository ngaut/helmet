/*
 * The badge's Lua script (firmware/common/badge_script) wired to Jarvis and the screen.
 *
 *   - Jarvis sends a signed script (jv_client on_script); it runs at once and is kept, and runs
 *     again after a restart. hello tells Jarvis which script runs (its SHA-256).
 *   - The firmware's events go to the script (phase, link, text, visor, Jarvis's script_msg); the
 *     script's send() goes to Jarvis as script_event.
 *   - What the script asks for is read by the screen (face, ui_helloapp.c) and by the side
 *     lighting's leader (light, visor.c), so both ears show it.
 *   - It runs on its own task with a 96 KB PSRAM stack (jv_thread_start); where there is none (the
 *     web simulator) the screen's step runs it (script_tick). A failed new script leaves the kept
 *     one running. A kept script is removed after a crash while it ran (jv_script_crashed), and
 *     Jarvis is told not to resend it by itself.
 *
 * Portable: the badge, the PC test badge (tests/host/badge_sim.c) and the web simulator.
 * SPDX-License-Identifier: Apache-2.0
 */
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "jv_client.h"

#ifdef __cplusplus
extern "C" {
#endif

/* Before jv_client_run (from a task with an internal-RAM stack): starts the script task and runs
   the kept script, if any, so hello names it. */
void script_init(jv_client_t *client);

/* jv_config_t callbacks. */
const char *script_on_script(const char *name, const char *code, void *user);
void script_on_message(const char *data_json, void *user);
void script_on_reply(int id, bool ok, const char *data_json, void *user);
void script_on_invoke(int id, const char *name, const char *args_json, void *user);
void script_on_picture(int w, int h, const char *rgb565_base64, void *user);
const char *script_on_file(const char *name, const char *data, size_t len, void *user);   /* the libraries */

/* What only the platform has: the speaker (notes JSON [[freq, ms, volume], ...], false = not now;
   an app's sounds: play takes the file (freed by the platform) and returns an id or 0 with *why,
   stop takes an id, and the platform reports an end with
   script_event("sound_done", "[id]")) and the battery (percent, -1 unknown). Any may be NULL. */
typedef struct {
    bool (*sound)(const char *notes_json);
    int (*play)(void *file, size_t len, int volume, bool loop, const char **why);
    void (*stop)(int id);
    int (*sound_ms)(int id);             /* how much of it the speaker played (ms), -1: not playing */
    int (*battery)(void);
    void (*brightness)(int percent);     /* the backlight, -1 = the firmware's own */
    int (*mic_level)(void);              /* 0..100, -1 unknown */
} script_hooks_t;
void script_set_hooks(const script_hooks_t *hooks);

/* The screen's side (any task, cheap). script_show: the script's line of text (and its colour);
   seq changes whenever it does. script_drawing: true when the drawing changed since *seq (updated);
   then *json is a heap copy of the shapes, or *pic a heap copy of a w x h RGB565 picture, to
   render and free(); both NULL: no drawing any more. */
bool script_show(char text[96], uint32_t *rgb, uint32_t *seq);
bool script_drawing(uint32_t *seq, char **json, uint16_t **pic, int *w, int *h);

/* A touch on the face for the script: "tap", "double_tap", at x, y on the 240 x 240 canvas (outside
   it: the ring around it). */
void script_touch(const char *kind, int x, int y);

/* The frame loop (realtime programs). The screen, once per display frame:
     script_frame()              runs the script's on("frame") now (on its task, woken at once;
                                 inline where there is none) after its events and timers
     script_touch_state(...)     the latest touch: down, x, y on the 240 x 240 canvas
     script_wants_frames()       the script has on("frame"): poll touch and frame every display frame
   The frame buffer (gfx): script_screen_buffer() is 240 x 240 in the display's pixel order (the
   screen's canvas uses it as its buffer); script_screen_changed() gives the rectangle presented
   since the last call (x0, y0, x1, y1; x1/y1 exclusive) and when; script_screen_shown() tells the
   script how long from present to the screen (perf()). script_set_text: draws text into the
   frame buffer (RGB565), returns its width (fb NULL: measures); from the script's task. */
void script_frame(void);
void script_touch_state(bool down, int x, int y);
bool script_wants_frames(void);
uint16_t *script_screen_buffer(void);
bool script_screen_changed(int r[4], uint32_t *at_us);
void script_screen_shown(uint32_t present_to_screen_us);
void script_set_text(int (*fn)(uint16_t *fb, int x, int y, const char *text, uint32_t rgb, int size));

/* An event for the script: args_json is a JSON array of its arguments. Any thread. */
void script_event(const char *event, const char *args_json);

/* The face the screen shows now (its mood, as the firmware decides it: listening is "surprised",
   thinking "thinking", a script's face(), else Jarvis's badge_face) and Jarvis's voice level
   (0..100, 0 when it does not speak): the script gets on("mood", m) when the mood changes, and
   voice_level(). From the screen, every step. script_fb_face: the script's frame buffer is a
   face (gfx.face(true)): the screen shows it in every phase, and presses on it talk to Jarvis. */
void script_face_state(const char *mood, int voice_level);
bool script_fb_face(void);

/* The visor as the receiver reports it: an event for the script when it changes. Any thread. */
void script_visor(bool online, bool open, bool moving);

/* Run the script's events and timers: every ~10-50 ms from the screen's step. Does nothing when
   the script has its own task. */
void script_tick(void);

/* What the script holds. false = it leaves it to the firmware. */
bool script_face(char mood[16]);
bool script_light(int *style, int *glow);

#ifdef __cplusplus
}
#endif
