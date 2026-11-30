/* The badge's Lua script, wired to Jarvis and the screen (script.h). SPDX-License-Identifier: Apache-2.0 */
#include "script.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "apps.h"
#include "badge_script.h"
#include "head.h"
#include "cJSON.h"
#include "jv_crypto.h"
#include "jv_port.h"

/* The script runs on its own task: nested C calls in Lua (pcall, gsub callbacks, metamethods) take
   up to ~1.3 KB of C stack each, and 40 are allowed (LUAI_MAXCCALLS), far more than the screen's
   or the network task's 16 / 8 KB. The stack is in PSRAM, so that task never touches flash: the
   network task loads and saves the kept script and hands the code over. */
#define TASK_STACK (96 * 1024)
#define TICK_MS 20                      /* timers and events without frames; frames wake the task at once */
#define FRAME_STEPS 60000               /* VM instructions a frame may take (a few ms on the S3) */
#ifndef SCRIPT_SCREEN_SWAP
#define SCRIPT_SCREEN_SWAP 1            /* LV_COLOR_16_SWAP, as on the badge and in the web simulator */
#endif
#define LOAD_WAIT_MS 5000

static badge_script_t *s_bs;
static jv_client_t *s_client;
static jv_mutex_t *s_mu;        /* the Lua state and the load request */
static jv_mutex_t *s_qmu;       /* small shared state: face, sticky events (a leaf lock) */
static bool s_threaded;         /* the script task runs; otherwise script_tick() comes from outside */
static char s_face[16];
static bool s_face_on;
static script_hooks_t s_hooks;
/* What the screen shows for the script (s_qmu): a text line, a drawing (JSON, heap), changes counted. */
static struct {
    char text[96];
    uint32_t rgb, until, seq;           /* until: jv_now_ms, 0 = until hidden */
    bool on;
} s_show;
static char *s_drawing;
static uint16_t *s_pic;                 /* or a picture (script_picture), RGB565 */
static int s_pic_w, s_pic_h;
static uint32_t s_draw_seq;
static volatile int s_style = BADGE_SCRIPT_NO_STYLE, s_glow;

/* The frame loop: the screen asks for a frame (script_frame), the script task runs it at once. */
static jv_event_t *s_wake;
static volatile bool s_frame_due, s_wants_frames;
/* The screen the script draws with gfx: 240 x 240 in the display's pixel order, the screen's
   canvas buffer too (s_qmu for what changed). */
static uint16_t *s_screen;
static struct { int x0, y0, x1, y1; bool any; uint32_t at_us; } s_changed;
static int (*s_text)(uint16_t *fb, int x, int y, const char *text, uint32_t rgb, int size);

/* A load handed to the script task. code: heap, freed by the task; done/err set by it. */
static struct {
    char name[32];
    char *code;
    bool pending, done;
    char err[256];
} s_req;

/* The last state of the events a script needs from its start (they are sent only on changes). */
static const char *const STICKY[] = {"link", "phase", "visor", "mood"};
#define N_STICKY (int)(sizeof STICKY / sizeof STICKY[0])
static char *s_sticky[N_STICKY];
static volatile int s_voice_level;          /* Jarvis's voice now, 0..100 (script_face_state) */
static volatile bool s_fb_face;             /* gfx.face(true): the frame buffer is the face */

static uint32_t h_now(void *u) { return jv_now_ms(); }
static uint32_t h_now_us(void *u) { return jv_now_us(); }

static void h_present(const uint16_t *fb, int x0, int y0, int x1, int y1, void *u)
{
    if (!s_screen) return;
    jv_lock(s_qmu);
    for (int r = y0; r < y1; r++) {
        const uint16_t *src = fb + r * 240 + x0;
        uint16_t *dst = s_screen + r * 240 + x0;
        for (int q = x0; q < x1; q++, src++, dst++) *dst = SCRIPT_SCREEN_SWAP ? (uint16_t)(*src >> 8 | *src << 8) : *src;
    }
    if (!s_changed.any) {
        s_changed.x0 = x0, s_changed.y0 = y0, s_changed.x1 = x1, s_changed.y1 = y1;
        s_changed.any = true;
        s_changed.at_us = jv_now_us();
    } else {
        if (x0 < s_changed.x0) s_changed.x0 = x0;
        if (y0 < s_changed.y0) s_changed.y0 = y0;
        if (x1 > s_changed.x1) s_changed.x1 = x1;
        if (y1 > s_changed.y1) s_changed.y1 = y1;
    }
    jv_unlock(s_qmu);
}

static bool h_imu(float v[10], void *u)
{
    head_state_t st;
    if (!head_get(&st)) return false;
    v[0] = st.pitch, v[1] = st.roll, v[2] = st.yaw;
    for (int i = 0; i < 3; i++) v[3 + i] = st.gyro[i], v[6 + i] = st.accel[i];
    v[9] = st.still;
    return true;
}

static int h_text(uint16_t *fb, int x, int y, const char *text, uint32_t rgb, int size, void *u)
{
    return s_text ? s_text(fb, x, y, text, rgb, size) : 0;
}
static void h_log(const char *line, void *u) { jv_log("%s", line); }
static void h_lock(void *u) { jv_lock(s_qmu); }
static void h_unlock(void *u) { jv_unlock(s_qmu); }

static void h_face(const char *mood, void *u)
{
    jv_lock(s_qmu);
    s_face_on = mood != NULL;
    snprintf(s_face, sizeof s_face, "%s", mood ? mood : "");
    jv_unlock(s_qmu);
}

static void h_light(int style, int glow, void *u)
{
    s_glow = glow;
    s_style = style;
}

static bool h_send(const char *name, const char *data_json, void *u)
{
    return s_client && jv_client_event(s_client, name, data_json);
}

static void h_show(const char *text, int ms, uint32_t rgb, void *u)
{
    jv_lock(s_qmu);
    s_show.on = text != NULL;
    snprintf(s_show.text, sizeof s_show.text, "%s", text ? text : "");
    s_show.rgb = rgb;
    s_show.until = text && ms ? (jv_now_ms() + (uint32_t)ms) | 1 : 0;
    s_show.seq++;
    jv_unlock(s_qmu);
}

static void h_draw(const char *json, void *u)
{
    char *copy = NULL;
    if (json) {
        size_t n = strlen(json) + 1;
        copy = jv_alloc_big(n);
        if (!copy) return;
        memcpy(copy, json, n);
    }
    jv_lock(s_qmu);
    free(s_drawing);
    s_drawing = copy;
    if (!json) {                                       /* draw(nil): no picture either, nor a face */
        s_fb_face = false;
        free(s_pic);
        s_pic = NULL;
    }
    s_draw_seq++;
    jv_unlock(s_qmu);
}

void script_on_picture(int w, int h, const char *b64, void *user)
{
    if (w < 1 || h < 1 || w > 240 || h > 240) return;
    size_t want = (size_t)w * h * 2;
    uint8_t *px = jv_alloc_big(want);
    if (!px) return;
    size_t n = jv_base64_decode(b64, px, want);
    if (n != want) {
        free(px);
        return;
    }
    jv_lock(s_qmu);
    if (!s_drawing && !s_pic) {            /* the script let go of the screen (draw(nil), or it is gone) */
        jv_unlock(s_qmu);                  /* before this picture came: a late one must not stick */
        free(px);
        return;
    }
    free(s_drawing);
    s_drawing = NULL;
    free(s_pic);
    s_pic = (uint16_t *)px;
    s_pic_w = w;
    s_pic_h = h;
    s_draw_seq++;
    jv_unlock(s_qmu);
}

static bool h_sound(const char *notes, void *u) { return s_hooks.sound && s_hooks.sound(notes); }

static int h_sound_play(void *file, size_t len, int volume, bool loop, const char **why, void *u)
{
    if (s_hooks.play) return s_hooks.play(file, len, volume, loop, why);
    free(file);
    *why = "this badge plays no sounds";
    return 0;
}
static void h_sound_stop(int id, void *u) { if (s_hooks.stop) s_hooks.stop(id); }
static int h_sound_ms(int id, void *u) { return s_hooks.sound_ms ? s_hooks.sound_ms(id) : -1; }
static long h_app_read(const char *app, const char *path, size_t at, void *buf, size_t n, void *u)
{
    return apps_read(app, path, at, buf, n);
}
static void h_brightness(int pct, void *u) { if (s_hooks.brightness) s_hooks.brightness(pct); }
static int h_mic_level(void *u) { return s_hooks.mic_level ? s_hooks.mic_level() : -1; }
static int h_voice_level(void *u) { return s_voice_level; }
static void h_fb_face(bool on, void *u) { s_fb_face = on; }
static int h_battery(void *u) { return s_hooks.battery ? s_hooks.battery() : -1; }

static bool h_call(int id, const char *op, const char *args, void *u)
{
    return s_client && jv_client_script_call(s_client, id, op, args);
}

static void h_error(const char *message, void *u)
{
    if (!s_client) return;
    cJSON *j = cJSON_CreateString(message);               /* badge_script gives valid UTF-8 */
    char *text = j ? cJSON_PrintUnformatted(j) : NULL;
    cJSON_Delete(j);
    if (text) jv_client_event(s_client, "script_error", text);
    free(text);
}

static char s_kept_hash[65];    /* of the script in the store: an unchanged one is not written again */

/* The libraries Jarvis keeps on the badge (use()): read from flash at start and when one comes,
   both on tasks with internal-RAM stacks; the script task only reads these copies (s_qmu). */
#define MAX_FILES 16
#define MAX_FILE (32 * 1024)
static struct {
    char name[JV_FILE_NAME_MAX + 1];
    char *data;                     /* PSRAM, NUL after it */
    size_t len;
    char hash[65];
} s_files[MAX_FILES];

/* hello's "files": {name: hash} */
static void tell_files(void)
{
    char *m = malloc(MAX_FILES * (JV_FILE_NAME_MAX + 72) + 4);
    if (!m || !s_client) {
        free(m);
        return;
    }
    size_t n = 0;
    m[n++] = '{';
    jv_lock(s_qmu);
    for (int i = 0; i < MAX_FILES; i++)
        if (s_files[i].data) n += (size_t)sprintf(m + n, "%s\"%s\":\"%s\"", n > 1 ? "," : "", s_files[i].name, s_files[i].hash);
    jv_unlock(s_qmu);
    m[n++] = '}';
    m[n] = 0;
    jv_client_files(s_client, m);
    free(m);
}

/* Hold `data` as the file `name` (len 0: drop it). The bytes are copied. false: no room. */
static bool hold_file(const char *name, const char *data, size_t len)
{
    char *copy = NULL;
    if (len) {
        copy = jv_alloc_big(len + 1);
        if (!copy) return false;
        memcpy(copy, data, len);
        copy[len] = 0;
    }
    jv_lock(s_qmu);
    int at = -1, free_at = -1;
    for (int i = 0; i < MAX_FILES; i++) {
        if (s_files[i].data && !strcmp(s_files[i].name, name)) at = i;
        if (!s_files[i].data && free_at < 0) free_at = i;
    }
    if (at < 0) at = len ? free_at : -1;
    bool ok = at >= 0 || !len;
    if (at >= 0) {
        free(s_files[at].data);
        s_files[at].data = copy;
        s_files[at].len = len;
        snprintf(s_files[at].name, sizeof s_files[at].name, "%s", name);
        if (len) jv_sha256_text(data, len, s_files[at].hash);
        copy = NULL;
    }
    jv_unlock(s_qmu);
    free(copy);
    return ok;
}

static char *h_lib(const char *name, size_t *len, void *u)
{
    char *out = NULL;
    jv_lock(s_qmu);
    for (int i = 0; i < MAX_FILES && !out; i++) {
        if (!s_files[i].data || strcmp(s_files[i].name, name)) continue;
        out = jv_alloc_big(s_files[i].len + 1);
        if (out) {
            memcpy(out, s_files[i].data, s_files[i].len + 1);
            *len = s_files[i].len;
        }
    }
    jv_unlock(s_qmu);
    return out;
}

static int h_app_info(const char *name, void *u) { return apps_memory_kb(name); }
static char *h_app_file(const char *app, const char *path, size_t *len, void *u) { return apps_file(app, path, len); }

const char *script_on_file(const char *name, const char *data, size_t len, void *user)
{
    if (len > MAX_FILE) return "a file is at most 32 KB";
    if (!hold_file(name, data, len)) return "no room for another file (16 at most)";
    if (!jv_file_save(name, data, len))           /* held anyway: the badge has it until it restarts */
        jv_log("script: could not keep file %s in flash", name);
    tell_files();
    return NULL;
}

static void hash_of(const char *code, char hex[65])
{
    hex[0] = 0;
    if (code && *code) jv_sha256_text(code, strlen(code), hex);
}

static void set_hash(const char *code)
{
    char hex[65];
    hash_of(code, hex);
    if (s_client) jv_client_script_hash(s_client, hex);
}

/* Keep `code` ("" = none) unless the store already holds it: flash writes cost wear and a pause
   of the touch screen. */
static void keep(const char *code)
{
    char hex[65];
    hash_of(code, hex);
    if (strcmp(hex, s_kept_hash) == 0) return;
    if (jv_script_store_save(code)) snprintf(s_kept_hash, sizeof s_kept_hash, "%s", hex);
    else jv_log("script: could not keep it (it runs until the next restart)");
}

/* On the task that owns the script, with s_mu held. */
static const char *load_here(const char *name, const char *code)
{
    const char *err = badge_script_load(s_bs, name, code);
    jv_script_running(badge_script_running(s_bs));
    if (!err && badge_script_running(s_bs)) {
        char *now[N_STICKY];                               /* where things stand now */
        jv_lock(s_qmu);
        for (int i = 0; i < N_STICKY; i++) now[i] = s_sticky[i] ? strdup(s_sticky[i]) : NULL;
        jv_unlock(s_qmu);                                  /* (the event queue takes it too) */
        for (int i = 0; i < N_STICKY; i++) {
            if (now[i]) badge_script_event(s_bs, STICKY[i], now[i]);
            free(now[i]);
        }
    }
    return err;
}

static void tick_here(void)
{
    if (s_req.pending) {
        const char *err = load_here(s_req.name, s_req.code);
        snprintf(s_req.err, sizeof s_req.err, "%s", err ? err : "");
        free(s_req.code);
        s_req.code = NULL;
        s_req.pending = false;
        s_req.done = true;
    }
    badge_script_tick(s_bs);
    if (s_frame_due) {                     /* events first: what they change shows in this frame */
        s_frame_due = false;
        badge_script_frame(s_bs);
    }
    s_wants_frames = badge_script_wants_frames(s_bs);
}

static void script_task(void *arg)
{
    for (;;) {
        jv_lock(s_mu);
        tick_here();
        jv_unlock(s_mu);
        jv_event_wait(s_wake, TICK_MS);    /* a frame (script_frame) or a load wakes it at once */
    }
}

/* Load `code` on the task that owns the script and wait for it. Returns NULL or the error (a
   static buffer, valid until the next load). */
static const char *load(const char *name, const char *code)
{
    static char err[256];
    if (!s_threaded) {
        jv_lock(s_mu);
        const char *e = load_here(name, code);
        snprintf(err, sizeof err, "%s", e ? e : "");
        jv_unlock(s_mu);
        return err[0] ? err : NULL;
    }
    jv_lock(s_mu);
    free(s_req.code);                                      /* one left by a load we gave up on */
    size_t n = code ? strlen(code) : 0;
    s_req.code = jv_alloc_big(n + 1);                      /* PSRAM: up to 32 KB */
    if (s_req.code) memcpy(s_req.code, code ? code : "", n + 1);
    snprintf(s_req.name, sizeof s_req.name, "%s", name ? name : "main");
    s_req.done = false;
    s_req.pending = s_req.code != NULL;
    jv_unlock(s_mu);
    if (!s_req.pending) return "no memory for the script";
    if (s_wake) jv_event_set(s_wake);
    for (uint32_t waited = 0; waited < LOAD_WAIT_MS; waited += 5) {
        jv_sleep_ms(5);
        jv_lock(s_mu);
        bool done = s_req.done;
        if (done) snprintf(err, sizeof err, "%s", s_req.err);
        jv_unlock(s_mu);
        if (done) return err[0] ? err : NULL;
    }
    return "the script task does not answer";
}

void script_init(jv_client_t *client)
{
    s_client = client;
    s_mu = jv_mutex_new();
    s_qmu = jv_mutex_new();
    /* 200k VM instructions per call: a few tens of ms on the S3; the Lua state in PSRAM. */
    badge_script_host_t h = {.now_ms = h_now, .log = h_log, .lock = h_lock, .unlock = h_unlock, .face = h_face,
                             .light = h_light, .send = h_send, .error = h_error, .realloc = jv_realloc_slow,
                             .show = h_show, .draw = h_draw, .sound = h_sound, .battery = h_battery, .call = h_call,
                             .brightness = h_brightness, .mic_level = h_mic_level, .lib = h_lib,
                             .voice_level = h_voice_level, .fb_face = h_fb_face,
                             .app_info = h_app_info, .app_file = h_app_file,
                             .sound_play = h_sound_play, .sound_stop = h_sound_stop,
                             .sound_ms = h_sound_ms, .app_read = h_app_read,
                             .present = h_present, .text = h_text, .now_us = h_now_us, .imu = h_imu,
                             .mem_limit = 256 * 1024, .step_limit = 200000, .frame_step_limit = FRAME_STEPS};
    s_bs = badge_script_new(&h);
    if (!s_bs) return;
    s_screen = jv_alloc_big(240 * 240 * 2);
    if (s_screen) memset(s_screen, 0, 240 * 240 * 2);
    s_wake = jv_event_new();
    s_threaded = jv_thread_start("script", script_task, NULL, TASK_STACK);

    /* The apps and the libraries first: the kept script may use them. */
    apps_init(client);
    static char names[MAX_FILES][JV_FILE_NAME_MAX + 1];
    int nf = jv_file_list(names, MAX_FILES);
    for (int i = 0; i < nf; i++) {
        char *d = NULL;
        size_t n = 0;
        if (jv_file_load(names[i], &d, &n) && n <= MAX_FILE) hold_file(names[i], d, n);
        free(d);
    }
    tell_files();

    char *kept = NULL;
    if (!jv_script_store_load(&kept)) return;
    if (jv_script_crashed()) {
        /* It may be what crashed the badge: not again. Jarvis is told and does not resend it. */
        static const char note[] = "the badge restarted after a crash while its script ran; it was removed";
        jv_log("script: %s", note);
        jv_script_store_save("");
        s_kept_hash[0] = 0;
        jv_client_script_note(client, note);
        h_error(note, NULL);
    } else {
        const char *err = load("kept", kept);
        if (err) {
            jv_log("script: the kept script does not run (%s); removed", err);
            jv_script_store_save("");
        } else {
            set_hash(kept);                                /* hello names it, so Jarvis does not resend it */
            hash_of(kept, s_kept_hash);
        }
    }
    free(kept);
}

const char *script_on_script(const char *name, const char *code, void *user)
{
    if (!s_bs) return "no script runtime";
    static char err[256];
    const char *e = load(name, code);
    if (!e) {
        keep(code);
        set_hash(code);
        return NULL;
    }
    /* Refused (or it failed at its top level): the kept script runs again, so the badge goes on
       doing what its hash says. */
    snprintf(err, sizeof err, "%s", e);
    char *kept = NULL;
    if (jv_script_store_load(&kept)) {
        const char *e2 = load("kept", kept);
        if (e2) {
            keep("");
            set_hash("");
        } else {
            set_hash(kept);
        }
        free(kept);
    } else {
        set_hash("");
    }
    return err;
}

void script_set_hooks(const script_hooks_t *hooks)
{
    s_hooks = *hooks;
}

void script_on_reply(int id, bool ok, const char *data_json, void *user)
{
    if (s_bs) badge_script_reply(s_bs, id, ok, data_json);
}

void script_on_invoke(int id, const char *name, const char *args_json, void *user)
{
    if (!s_bs) return;
    cJSON *a = cJSON_CreateArray();
    cJSON_AddItemToArray(a, cJSON_CreateNumber(id));
    cJSON_AddItemToArray(a, cJSON_CreateString(name));
    cJSON *d = cJSON_Parse(args_json);
    cJSON_AddItemToArray(a, d ? d : cJSON_CreateNull());
    char *s = cJSON_PrintUnformatted(a);
    cJSON_Delete(a);
    if (s) badge_script_event(s_bs, "_invoke", s);
    free(s);
}

bool script_show(char text[96], uint32_t *rgb, uint32_t *seq)
{
    if (!s_qmu) return false;
    jv_lock(s_qmu);
    if (s_show.on && s_show.until && (int32_t)(jv_now_ms() - s_show.until) >= 0) {
        s_show.on = false;                             /* its time is up */
        s_show.seq++;
    }
    bool on = s_show.on;
    snprintf(text, 96, "%s", s_show.text);
    *rgb = s_show.rgb;
    *seq = s_show.seq;
    jv_unlock(s_qmu);
    return on;
}

bool script_drawing(uint32_t *seq, char **json, uint16_t **pic, int *w, int *h)
{
    if (!s_qmu) return false;
    jv_lock(s_qmu);
    bool changed = *seq != s_draw_seq;
    *seq = s_draw_seq;
    *json = NULL;
    *pic = NULL;
    if (changed && s_drawing) {
        size_t n = strlen(s_drawing) + 1;
        *json = jv_alloc_big(n);
        if (*json) memcpy(*json, s_drawing, n);
    } else if (changed && s_pic) {
        size_t n = (size_t)s_pic_w * s_pic_h * 2;
        *pic = jv_alloc_big(n);
        if (*pic) memcpy(*pic, s_pic, n);
        *w = s_pic_w;
        *h = s_pic_h;
    }
    jv_unlock(s_qmu);
    return changed;
}

void script_touch(const char *kind, int x, int y)
{
    char a[64];
    snprintf(a, sizeof a, "[\"%s\",%d,%d]", kind, x, y);
    script_event("touch", a);
}

void script_on_message(const char *data_json, void *user)
{
    size_t n = strlen(data_json) + 3;
    char *a = malloc(n);
    if (!a) return;
    snprintf(a, n, "[%s]", data_json);
    script_event("message", a);
    free(a);
}

void script_event(const char *event, const char *args_json)
{
    if (!s_bs) return;
    for (int i = 0; i < N_STICKY; i++) {
        if (strcmp(event, STICKY[i]) != 0) continue;
        char *copy = args_json ? strdup(args_json) : NULL;
        jv_lock(s_qmu);
        free(s_sticky[i]);
        s_sticky[i] = copy;
        jv_unlock(s_qmu);
    }
    badge_script_event(s_bs, event, args_json);
}

void script_face_state(const char *mood, int voice_level)
{
    static char last[16];
    s_voice_level = voice_level;
    if (!mood || strcmp(mood, last) == 0) return;
    snprintf(last, sizeof last, "%s", mood);
    char a[32];
    snprintf(a, sizeof a, "[\"%s\"]", last);
    script_event("mood", a);
}

bool script_fb_face(void) { return s_fb_face; }

void script_visor(bool online, bool open, bool moving)
{
    static int last = -1;
    int now = online | open << 1 | moving << 2;
    if (now == last) return;
    last = now;
    char a[80];
    snprintf(a, sizeof a, "[{\"online\":%s,\"open\":%s,\"moving\":%s}]", online ? "true" : "false",
             open ? "true" : "false", moving ? "true" : "false");
    script_event("visor", a);
}

void script_tick(void)
{
    if (!s_bs || s_threaded) return;
    jv_lock(s_mu);
    tick_here();
    jv_unlock(s_mu);
}

void script_frame(void)
{
    if (!s_bs) return;
    s_frame_due = true;
    if (s_threaded) {
        if (s_wake) jv_event_set(s_wake);
        return;
    }
    jv_lock(s_mu);
    tick_here();
    jv_unlock(s_mu);
}

bool script_wants_frames(void) { return s_wants_frames; }

void script_touch_state(bool down, int x, int y)
{
    if (s_bs) badge_script_touch(s_bs, down, x, y, jv_now_ms());
}

uint16_t *script_screen_buffer(void) { return s_screen; }

bool script_screen_changed(int r[4], uint32_t *at_us)
{
    if (!s_qmu) return false;
    jv_lock(s_qmu);
    bool any = s_changed.any;
    if (any) {
        r[0] = s_changed.x0, r[1] = s_changed.y0, r[2] = s_changed.x1, r[3] = s_changed.y1;
        *at_us = s_changed.at_us;
        s_changed.any = false;
    }
    jv_unlock(s_qmu);
    return any;
}

void script_screen_shown(uint32_t present_to_screen_us)
{
    if (s_bs) badge_script_shown(s_bs, present_to_screen_us);
}

void script_set_text(int (*fn)(uint16_t *fb, int x, int y, const char *text, uint32_t rgb, int size)) { s_text = fn; }

bool script_face(char mood[16])
{
    if (!s_qmu) return false;
    jv_lock(s_qmu);
    bool on = s_face_on;
    if (on) snprintf(mood, 16, "%s", s_face);
    jv_unlock(s_qmu);
    return on;
}

bool script_light(int *style, int *glow)
{
    int st = s_style;
    if (st == BADGE_SCRIPT_NO_STYLE) return false;
    *style = st;
    *glow = s_glow;
    return true;
}
