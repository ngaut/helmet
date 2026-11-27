/* See mainboard.h. SPDX-License-Identifier: Apache-2.0 */
#include "mainboard.h"

#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "cJSON.h"
#include "jv_port.h"

#define JPEG_MAX (160 * 1024)

struct mainboard {
    mainboard_config_t cfg;
    jv_client_t *client;
    jv_mutex_t *mu;
    turret_t turret;
    uint32_t now;                  /* the control task's clock: commands are stamped with it */
    char caps[48];
    char state[96];
};

static void finish(mainboard_t *m, const turret_event_t *ev)
{
    if (ev->result == TURRET_NONE || ev->tag == 0) return;        /* tag 0: by hand */
    if (ev->result == TURRET_DONE) {
        char pose[96];
        turret_state_json(&m->turret, pose, sizeof pose);
        jv_client_state(m->client, "turret", pose);                 /* the pose before the ack */
        snprintf(m->state, sizeof m->state, "%s", pose);
        jv_client_ack(m->client, ev->tag, true, pose, NULL);
    } else {
        jv_client_ack(m->client, ev->tag, false, NULL, ev->error);
    }
}

/* Caps and state as they are now; sent only when they change. Called with the lock held. */
static void report(mainboard_t *m)
{
    bool camera = m->turret.attached && m->cfg.camera_ready && m->cfg.camera_ready(m->cfg.user);
    char caps[sizeof m->caps];
    snprintf(caps, sizeof caps, "[%s%s]", m->turret.attached ? "\"turret\"" : "", camera ? ",\"camera\"" : "");
    if (strcmp(caps, m->caps) != 0) {
        snprintf(m->caps, sizeof m->caps, "%s", caps);
        jv_client_caps(m->client, caps);
    }
    char state[sizeof m->state];
    if (m->turret.attached) turret_state_json(&m->turret, state, sizeof state);
    else snprintf(state, sizeof state, "null");
    if (strcmp(state, m->state) != 0) {
        snprintf(m->state, sizeof m->state, "%s", state);
        jv_client_state(m->client, "turret", state);
    }
}

static const char B64[] = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";

static void base64(const uint8_t *in, size_t n, char *out)
{
    size_t o = 0;
    for (size_t i = 0; i < n; i += 3) {
        uint32_t v = (uint32_t)in[i] << 16 | (i + 1 < n ? (uint32_t)in[i + 1] << 8 : 0) | (i + 2 < n ? in[i + 2] : 0);
        out[o++] = B64[v >> 18 & 63];
        out[o++] = B64[v >> 12 & 63];
        out[o++] = i + 1 < n ? B64[v >> 6 & 63] : '=';
        out[o++] = i + 2 < n ? B64[v & 63] : '=';
    }
    out[o] = 0;
}

static void snap(mainboard_t *m, uint32_t tag)
{
    jv_lock(m->mu);
    bool attached = m->turret.attached;
    if (attached) turret_camera_used(&m->turret, m->now);         /* the status light: on */
    jv_unlock(m->mu);
    if (!attached || !m->cfg.camera_jpeg) {
        jv_client_ack(m->client, tag, false, NULL, attached ? "no camera on this turret" : "no camera: the turret is not attached");
        return;
    }
    uint8_t *jpg = jv_alloc_big(JPEG_MAX);
    char *json = jv_alloc_big(JPEG_MAX / 3 * 4 + 64);
    int w = 0, h = 0;
    size_t n = jpg && json ? m->cfg.camera_jpeg(jpg, JPEG_MAX, &w, &h, m->cfg.user) : 0;
    if (n) {
        int k = snprintf(json, 16, "{\"jpg\":\"");
        base64(jpg, n, json + k);
        size_t len = strlen(json);
        snprintf(json + len, 48, "\",\"w\":%d,\"h\":%d}", w, h);
        jv_client_ack(m->client, tag, true, json, NULL);
    } else {
        jv_client_ack(m->client, tag, false, NULL, jpg && json ? "the camera gave no picture" : "out of memory");
    }
    free(jpg);
    free(json);
}

static bool on_command(uint32_t tag, const char *name, const char *args_json, void *user)
{
    mainboard_t *m = user;
    if (strcmp(name, "camera_snap") == 0) {
        snap(m, tag);
        return true;
    }
    bool home = strcmp(name, "turret_home") == 0;
    if (!home && strcmp(name, "turret_aim") != 0) return false;
    float yaw = 0, pitch = 0;
    if (!home) {
        cJSON *a = cJSON_Parse(args_json);
        const cJSON *y = cJSON_GetObjectItem(a, "yaw"), *p = cJSON_GetObjectItem(a, "pitch");
        bool ok = cJSON_IsNumber(y) && cJSON_IsNumber(p) && isfinite(y->valuedouble) && isfinite(p->valuedouble);
        if (ok) {
            yaw = (float)y->valuedouble;
            pitch = (float)p->valuedouble;
        }
        cJSON_Delete(a);
        if (!ok) {
            jv_client_ack(m->client, tag, false, NULL, "turret_aim needs yaw and pitch");
            return true;
        }
    }
    turret_event_t replaced;
    const char *err = NULL;
    jv_lock(m->mu);
    bool ok = turret_aim(&m->turret, tag, yaw, pitch, m->now, &replaced, &err);
    finish(m, &replaced);
    report(m);
    jv_unlock(m->mu);
    if (!ok) jv_client_ack(m->client, tag, false, NULL, err ? err : "refused");
    return true;
}

mainboard_t *mainboard_new(const mainboard_config_t *config, uint32_t now)
{
    mainboard_t *m = calloc(1, sizeof *m);
    if (!m) return NULL;
    m->cfg = *config;
    m->mu = jv_mutex_new();
    m->now = now;
    turret_init(&m->turret, now);
    jv_config_t c = {
        .node = "mainboard", .fw = config->fw ? config->fw : "mainboard-0.1", .caps_json = "[]",
        .discovery_addr = config->discovery_addr ? config->discovery_addr : "255.255.255.255",
        .discovery_port = config->discovery_port ? config->discovery_port : 8766,
        .on_command = on_command, .user = m,
    };
    m->client = jv_client_new(&c);
    if (!m->mu || !m->client) {
        free(m);
        return NULL;
    }
    jv_lock(m->mu);
    report(m);
    jv_unlock(m->mu);
    return m;
}

jv_client_t *mainboard_client(mainboard_t *m) { return m->client; }

void mainboard_run(mainboard_t *m) { jv_client_run(m->client); }

void mainboard_tick(mainboard_t *m, uint32_t now, float head_yaw, float head_pitch, bool visor_moving)
{
    turret_event_t ev;
    jv_lock(m->mu);
    m->now = now;
    turret_tick(&m->turret, now, head_yaw, head_pitch, visor_moving, &ev);
    finish(m, &ev);
    report(m);
    jv_unlock(m->mu);
}

void mainboard_detection(mainboard_t *m, float by, float bp, float py, float pp, float hy, float hp, uint32_t taken)
{
    jv_lock(m->mu);
    turret_detection(&m->turret, by, bp, py, pp, hy, hp, taken, m->now);
    jv_unlock(m->mu);
}

void mainboard_attach(mainboard_t *m, bool attached)
{
    turret_event_t ev;
    jv_lock(m->mu);
    turret_attach(&m->turret, attached, m->now, &ev);
    finish(m, &ev);
    report(m);
    jv_unlock(m->mu);
}

void mainboard_track(mainboard_t *m, bool on)
{
    turret_event_t ev;
    jv_lock(m->mu);
    turret_track(&m->turret, on, m->now, &ev);
    finish(m, &ev);
    report(m);
    jv_unlock(m->mu);
}

bool mainboard_aim(mainboard_t *m, float yaw, float pitch, const char **error)
{
    turret_event_t ev;
    jv_lock(m->mu);
    bool ok = turret_aim(&m->turret, 0, yaw, pitch, m->now, &ev, error);
    finish(m, &ev);
    report(m);
    jv_unlock(m->mu);
    return ok;
}

void mainboard_forget(mainboard_t *m) { jv_client_forget(m->client); }

void mainboard_turret(mainboard_t *m, turret_t *out)
{
    jv_lock(m->mu);
    *out = m->turret;
    jv_unlock(m->mu);
}
