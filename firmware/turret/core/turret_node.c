/* See turret_node.h. SPDX-License-Identifier: Apache-2.0 */
#include "turret_node.h"

#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "cJSON.h"
#include "jv_port.h"
#include "jv_visor_status.h"
#include "motion_fusion.h"

#define JPEG_MAX (160 * 1024)
#define TURN_TRIES 3                /* alignment turns per boot, then not again until the next */
#define TURN_UPRIGHT_DEG 30.0f      /* only with the helmet this close to upright: lying on its side
                                       or upside down, the turret may be against the table */
#define HISTORY 64                  /* 10 ms ticks: 640 ms, longer than the detector's latency */
#define D2R 0.017453292519943295f
#define R2D 57.29577951308232f

struct turret_node {
    turret_node_config_t cfg;
    jv_client_t *client;
    jv_mutex_t *mu;
    turret_t turret;
    uint32_t now;                  /* the control task's clock: commands are stamped with it */
    char caps[48];
    char state[96];
    /* the head, from the stage's IMU and the yaw servo */
    motion_fusion_t fusion;
    uint32_t last_imu;
    float head[3];                 /* yaw, pitch, roll */
    float servo[2];                /* yaw, pitch as read back */
    struct { uint32_t at; float head_yaw, head_pitch, yaw, pitch; } hist[HISTORY];
    unsigned nhist;
    /* the visor interlock */
    jv_visor_status_rx_t visor;
    /* the IMU's calibration and the alignment turn (legs of 120 deg, by hand: tag 0) */
    turret_imu_t imu;
    int leg;                       /* 0: not turning; 1..3: the leg under way */
    unsigned turns;                /* alignment turns started this boot (at most TURN_TRIES) */
    float up[3];                   /* the accelerometer, stage frame (g): which way is up */
    float leg_from;                /* yaw where the turn started (it ends there) */
    unsigned windows_seen;
};

static void stop_turn(turret_node_t *m);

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
    stop_turn(m);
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
    m->now = m->last_imu = now;
    turret_init(&m->turret, now);
    turret_event_t ev;
    turret_attach(&m->turret, true, now, &ev);      /* powered = plugged in */
    motion_fusion_init(&m->fusion);
    jv_visor_status_rx_init(&m->visor);
    turret_imu_cal_t saved;
    bool have = config->cal_load && config->cal_load(&saved, config->user);
    turret_imu_init(&m->imu, have ? &saved : NULL);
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

static void qmul(const float a[4], const float b[4], float o[4])
{
    o[0] = a[0] * b[0] - a[1] * b[1] - a[2] * b[2] - a[3] * b[3];
    o[1] = a[0] * b[1] + a[1] * b[0] + a[2] * b[3] - a[3] * b[2];
    o[2] = a[0] * b[2] - a[1] * b[3] + a[2] * b[0] + a[3] * b[1];
    o[3] = a[0] * b[3] + a[1] * b[2] - a[2] * b[1] + a[3] * b[0];
}

/* As head_angles() in ear-motion's motion_service.c: + turn right, + nod down, + right ear down. */
static void head_angles(const float q[4], float *pitch, float *roll, float *yaw)
{
    float w = q[0], x = q[1], y = q[2], z = q[3];
    float r01 = 2 * (x * y - w * z), r11 = 1 - 2 * (x * x + z * z);
    float r20 = 2 * (x * z - w * y), r21 = 2 * (y * z + w * x), r22 = 1 - 2 * (x * x + y * y);
    r21 = r21 > 1 ? 1 : (r21 < -1 ? -1 : r21);
    *pitch = -asinf(r21) * R2D;
    *roll = atan2f(-r20, r22) * R2D;
    *yaw = -atan2f(-r01, r11) * R2D;
}

/* Any command, by hand or from Jarvis, stops the alignment turn (it is tried again later). Lock held. */
static void stop_turn(turret_node_t *m)
{
    if (!m->leg) return;
    turret_imu_spin_abort(&m->imu);
    m->leg = 0;
    jv_log("turret: IMU alignment turn stopped by a command; again at the next still moment");
}

static float wrap180(float a)
{
    while (a > 180) a -= 360;
    while (a < -180) a += 360;
    return a;
}

/* The alignment turn, after a still second while idle: three legs of +120 deg back to the start. */
static void turn_step(turret_node_t *m, uint32_t now, const turret_event_t *ev, bool visor_hold)
{
    if (m->leg && ev->result != TURRET_NONE && ev->tag == 0) {
        if (ev->result == TURRET_FAILED) {
            stop_turn(m);
            return;
        }
        if (m->leg < 3) {
            m->leg++;
            float pitch, yaw;
            turret_pose(&m->turret, &yaw, &pitch);
            turret_event_t replaced;
            const char *err;
            turret_aim(&m->turret, 0, wrap180(m->leg_from + 120.0f * (float)m->leg), pitch, now, &replaced, &err);
            return;
        }
        m->leg = 0;
        bool ok = turret_imu_spin_end(&m->imu);
        const float *a = m->imu.cal.axis;
        if (ok) {
            jv_log("turret: IMU aligned: the yaw axis is %.2f deg off the board's z", acosf(a[2]) * R2D);
        } else {
            jv_log("turret: IMU alignment turn not usable (the head moved?); again at the next still moment");
        }
        return;
    }
    if (m->leg || m->imu.cal.has_axis || !m->imu.learned || m->imu.windows == m->windows_seen) return;
    m->windows_seen = m->imu.windows;
    if (m->turret.mode != TURRET_IDLE || visor_hold || m->turns >= TURN_TRIES) return;
    float un = sqrtf(m->up[0] * m->up[0] + m->up[1] * m->up[1] + m->up[2] * m->up[2]);
    if (un < 0.5f || m->up[2] / un < cosf(TURN_UPRIGHT_DEG * D2R)) return;     /* not upright: wait */
    m->turns++;
    float yaw, pitch;
    turret_pose(&m->turret, &yaw, &pitch);
    m->leg_from = yaw;
    m->leg = 1;
    turret_imu_spin_begin(&m->imu);
    turret_event_t replaced;
    const char *err;
    if (!turret_aim(&m->turret, 0, wrap180(yaw + 120.0f), pitch, now, &replaced, &err)) {
        turret_imu_spin_abort(&m->imu);
        m->leg = 0;
        return;
    }
    jv_log("turret: still: turning once round to align the IMU");
}

void turret_node_tick(turret_node_t *m, uint32_t now, const float raw_g[3], const float raw_a[3], float servo_yaw,
                      float servo_pitch)
{
    float dt = (float)(now - m->last_imu) / 1000.0f;
    m->last_imu = now;
    if (dt <= 0 || dt > 0.1f) dt = 0.01f;
    bool servos_still = m->nhist && fabsf(wrap180(servo_yaw - m->servo[0])) < 0.01f &&
                        fabsf(servo_pitch - m->servo[1]) < 0.01f;
    /* The stage's readings: bias out, the board's tilt turned out (turret_imu.h). */
    float gyro[3], accel[3];
    bool still = turret_imu_sample(&m->imu, raw_g, raw_a, servo_yaw, servos_still, dt, gyro, accel);
    memcpy(m->up, accel, sizeof m->up);
    /* The stage's attitude; the stage is the head turned right by the yaw servo, so the head is
       the stage turned back: q_head = q_stage * Rz(+yaw) (a right turn is a negative z rotation). */
    motion_fusion_update(&m->fusion, gyro, accel, dt, still);
    float rz[4] = {cosf(servo_yaw * D2R / 2), 0, 0, sinf(servo_yaw * D2R / 2)}, q[4];
    qmul(m->fusion.q, rz, q);
    float hy, hp, hr;
    head_angles(q, &hp, &hr, &hy);

    turret_event_t ev;
    jv_lock(m->mu);
    m->now = now;
    m->head[0] = hy;
    m->head[1] = hp;
    m->head[2] = hr;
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
    turn_step(m, now, &ev, hold);
    finish(m, &ev);
    report(m);
    bool save = m->imu.dirty;
    turret_imu_cal_t cal = m->imu.cal;
    m->imu.dirty = false;
    jv_unlock(m->mu);
    if (save && m->cfg.cal_save) m->cfg.cal_save(&cal, m->cfg.user);
}

void turret_node_espnow(turret_node_t *m, const uint8_t *data, size_t len, uint32_t now)
{
    jv_lock(m->mu);
    jv_visor_status_rx_packet(&m->visor, data, len, now);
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
    stop_turn(m);
    turret_track(&m->turret, on, m->now, &ev);
    finish(m, &ev);
    report(m);
    jv_unlock(m->mu);
}

bool turret_node_aim(turret_node_t *m, float yaw, float pitch, const char **error)
{
    turret_event_t ev;
    jv_lock(m->mu);
    stop_turn(m);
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

void turret_node_head(turret_node_t *m, float *yaw, float *pitch, float *roll)
{
    jv_lock(m->mu);
    *yaw = m->head[0];
    *pitch = m->head[1];
    *roll = m->head[2];
    jv_unlock(m->mu);
}

bool turret_node_visor_hold(turret_node_t *m)
{
    jv_lock(m->mu);
    bool hold = jv_visor_status_rx_moving(&m->visor, m->now);
    jv_unlock(m->mu);
    return hold;
}

turret_imu_state_t turret_node_imu(turret_node_t *m, turret_imu_cal_t *cal, bool *turning)
{
    jv_lock(m->mu);
    turret_imu_state_t st = turret_imu_state(&m->imu);
    if (cal) *cal = m->imu.cal;
    if (turning) *turning = m->leg != 0;
    jv_unlock(m->mu);
    return st;
}
