/* See turret_node.h. SPDX-License-Identifier: Apache-2.0 */
#include "turret_node.h"

#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "cJSON.h"
#include "jv_port.h"
#include "jv_head_pose.h"
#include "jv_visor_status.h"

#define JPEG_MAX (160 * 1024)
#define HISTORY 64                  /* 10 ms ticks: 640 ms, longer than the detector's latency */

struct turret_node {
    turret_node_config_t cfg;
    jv_client_t *client;
    jv_mutex_t *mu;
    turret_t turret;
    uint32_t now;                  /* the control task's clock: commands are stamped with it */
    char caps[48];
    char state[96];
    /* the head, from the left badge's head pose broadcast */
    jv_head_pose_rx_t head_rx;
    float head[2];                 /* yaw, pitch */
    bool head_fresh;
    float servo[2];                /* yaw, pitch as read back */
    struct { uint32_t at; float head_yaw, head_pitch, yaw, pitch; } hist[HISTORY];
    unsigned nhist;
    /* the visor interlock */
    jv_visor_status_rx_t visor;
};

static void finish(turret_node_t *m, const turret_event_t *ev)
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
static void report(turret_node_t *m)
{
    bool camera = m->cfg.camera_ready && m->cfg.camera_ready(m->cfg.user);
    char caps[sizeof m->caps];
    snprintf(caps, sizeof caps, "[\"turret\"%s]", camera ? ",\"camera\"" : "");
    if (strcmp(caps, m->caps) != 0) {
        snprintf(m->caps, sizeof m->caps, "%s", caps);
        jv_client_caps(m->client, caps);
    }
    char state[sizeof m->state];
    turret_state_json(&m->turret, state, sizeof state);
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

static void snap(turret_node_t *m, uint32_t tag)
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
    turret_node_t *m = user;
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

turret_node_t *turret_node_new(const turret_node_config_t *config, uint32_t now)
{
    turret_node_t *m = calloc(1, sizeof *m);
    if (!m) return NULL;
    m->cfg = *config;
    m->mu = jv_mutex_new();
    m->now = now;
    turret_init(&m->turret, now);
    turret_event_t ev;
    turret_attach(&m->turret, true, now, &ev);      /* powered = plugged in */
    jv_head_pose_rx_init(&m->head_rx);
    jv_visor_status_rx_init(&m->visor);
    jv_config_t c = {
        .node = "turret", .fw = config->fw ? config->fw : "turret-0.1", .caps_json = "[]",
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

jv_client_t *turret_node_client(turret_node_t *m) { return m->client; }

void turret_node_run(turret_node_t *m) { jv_client_run(m->client); }

void turret_node_tick(turret_node_t *m, uint32_t now, float servo_yaw, float servo_pitch)
{
    turret_event_t ev;
    jv_lock(m->mu);
    m->now = now;
    float hy, hp;
    m->head_fresh = jv_head_pose_rx_get(&m->head_rx, now, &hy, &hp);
    m->head[0] = hy;
    m->head[1] = hp;
    m->servo[0] = servo_yaw;
    m->servo[1] = servo_pitch;
    unsigned i = m->nhist++ % HISTORY;
    m->hist[i].at = now;
    m->hist[i].head_yaw = hy;
    m->hist[i].head_pitch = hp;
    m->hist[i].yaw = servo_yaw;
    m->hist[i].pitch = servo_pitch;
    bool hold = jv_visor_status_rx_moving(&m->visor, now);
    turret_tick(&m->turret, now, hy, hp, hold, &ev);
    finish(m, &ev);
    report(m);
    jv_unlock(m->mu);
}

void turret_node_espnow(turret_node_t *m, const uint8_t *data, size_t len, uint32_t now)
{
    jv_lock(m->mu);
    if (!jv_head_pose_rx_packet(&m->head_rx, data, len, now)) jv_visor_status_rx_packet(&m->visor, data, len, now);
    jv_unlock(m->mu);
}

void turret_node_detection(turret_node_t *m, float by, float bp, uint32_t taken)
{
    jv_lock(m->mu);
    /* The tick nearest the moment the picture was taken (the newest one if it is not recorded). */
    unsigned n = m->nhist < HISTORY ? m->nhist : HISTORY, best = (m->nhist + HISTORY - 1) % HISTORY;
    uint32_t gap = UINT32_MAX;
    for (unsigned k = 0; k < n; k++) {
        uint32_t d = m->hist[k].at > taken ? m->hist[k].at - taken : taken - m->hist[k].at;
        if (d < gap) {
            gap = d;
            best = k;
        }
    }
    if (m->nhist) {
        turret_detection(&m->turret, by, bp, m->hist[best].yaw, m->hist[best].pitch, m->hist[best].head_yaw,
                         m->hist[best].head_pitch, taken, m->now);
    }
    jv_unlock(m->mu);
}

void turret_node_track(turret_node_t *m, bool on)
{
    turret_event_t ev;
    jv_lock(m->mu);
    turret_track(&m->turret, on, m->now, &ev);
    finish(m, &ev);
    report(m);
    jv_unlock(m->mu);
}

bool turret_node_aim(turret_node_t *m, float yaw, float pitch, const char **error)
{
    turret_event_t ev;
    jv_lock(m->mu);
    bool ok = turret_aim(&m->turret, 0, yaw, pitch, m->now, &ev, error);
    finish(m, &ev);
    report(m);
    jv_unlock(m->mu);
    return ok;
}

void turret_node_forget(turret_node_t *m) { jv_client_forget(m->client); }

void turret_node_turret(turret_node_t *m, turret_t *out)
{
    jv_lock(m->mu);
    *out = m->turret;
    jv_unlock(m->mu);
}

bool turret_node_head(turret_node_t *m, float *yaw, float *pitch)
{
    jv_lock(m->mu);
    *yaw = m->head[0];
    *pitch = m->head[1];
    bool fresh = m->head_fresh;
    jv_unlock(m->mu);
    return fresh;
}

bool turret_node_visor_hold(turret_node_t *m)
{
    jv_lock(m->mu);
    bool hold = jv_visor_status_rx_moving(&m->visor, m->now);
    jv_unlock(m->mu);
    return hold;
}
