/* The badge's Lua script, wired to Jarvis and the screen (script.h). SPDX-License-Identifier: Apache-2.0 */
#include "script.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "badge_script.h"
#include "jv_crypto.h"
#include "jv_port.h"

static badge_script_t *s_bs;
static jv_client_t *s_client;
static jv_mutex_t *s_mu;        /* the Lua state: the network task loads, the screen's task ticks */
static jv_mutex_t *s_qmu;       /* the script's event queue */
static char *s_kept;            /* the kept script, loaded at the first tick */
static bool s_kept_pending;
static char s_face[16];
static bool s_face_on;
static int s_style = BADGE_SCRIPT_NO_STYLE, s_glow;

static uint32_t h_now(void *u) { return jv_now_ms(); }
static void h_log(const char *line, void *u) { jv_log("%s", line); }
static void h_lock(void *u) { jv_lock(s_qmu); }
static void h_unlock(void *u) { jv_unlock(s_qmu); }

static void h_face(const char *mood, void *u)
{
    s_face_on = mood != NULL;
    snprintf(s_face, sizeof s_face, "%s", mood ? mood : "");
}

static void h_light(int style, int glow, void *u)
{
    s_style = style;
    s_glow = glow;
}

static void h_send(const char *name, const char *data_json, void *u)
{
    if (s_client) jv_client_event(s_client, name, data_json);
}

static void h_error(const char *message, void *u)
{
    if (!s_client) return;
    char *esc = malloc(strlen(message) * 2 + 3), *o = esc;     /* as a JSON string */
    if (!esc) return;
    *o++ = '"';
    for (const char *p = message; *p; p++) {
        if (*p == '"' || *p == '\\') *o++ = '\\';
        *o++ = (*p == '\n' || *p == '\t') ? ' ' : *p;
    }
    *o++ = '"';
    *o = 0;
    jv_client_event(s_client, "script_error", esc);
    free(esc);
}

static void set_hash(const char *code)
{
    char hex[65] = "";
    if (code && *code) {
        uint8_t h[32];
        jv_sha256((const uint8_t *)code, strlen(code), h);
        for (int i = 0; i < 32; i++) snprintf(hex + 2 * i, 3, "%02x", h[i]);
    }
    if (s_client) jv_client_script_hash(s_client, hex);
}

void script_init(jv_client_t *client)
{
    s_client = client;
    s_mu = jv_mutex_new();
    s_qmu = jv_mutex_new();
    /* 200k VM instructions: a few tens of ms on the S3 (the screen's frame is 33 ms); the Lua
       state in PSRAM. */
    badge_script_host_t h = {.now_ms = h_now, .log = h_log, .lock = h_lock, .unlock = h_unlock, .face = h_face,
                             .light = h_light, .send = h_send, .error = h_error, .realloc = jv_realloc_slow,
                             .mem_limit = 256 * 1024, .step_limit = 200000};
    s_bs = badge_script_new(&h);
    if (jv_script_store_load(&s_kept)) {
        set_hash(s_kept);                 /* hello already names it, so Jarvis does not resend it */
        s_kept_pending = true;
    }
}

const char *script_on_script(const char *name, const char *code, void *user)
{
    if (!s_bs) return "no script runtime";
    jv_lock(s_mu);
    s_kept_pending = false;
    const char *err = badge_script_load(s_bs, name, code);
    if (!err) {
        if (!jv_script_store_save(code)) jv_log("script: could not keep it (it runs until the next restart)");
        set_hash(code);
    }
    jv_unlock(s_mu);
    return err;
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
    if (s_bs) badge_script_event(s_bs, event, args_json);
}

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
    if (!s_bs) return;
    jv_lock(s_mu);
    if (s_kept_pending) {
        s_kept_pending = false;
        const char *err = badge_script_load(s_bs, "kept", s_kept);
        if (err) {
            jv_log("script: the kept script does not run (%s); removed", err);
            jv_script_store_save("");
            set_hash("");
        }
        free(s_kept);
        s_kept = NULL;
    }
    badge_script_tick(s_bs);
    jv_unlock(s_mu);
}

bool script_face(char mood[16])
{
    if (!s_face_on) return false;
    snprintf(mood, 16, "%s", s_face);
    return true;
}

bool script_light(int *style, int *glow)
{
    if (s_style == BADGE_SCRIPT_NO_STYLE) return false;
    *style = s_style;
    *glow = s_glow;
    return true;
}
