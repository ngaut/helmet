/* See turret_ctl.h. SPDX-License-Identifier: Apache-2.0 */
#include "turret_ctl.h"

#include <math.h>
#include <stdio.h>
#include <string.h>

static float wrap180(float a)
{
    a = fmodf(a + 180.0f, 360.0f);
    if (a < 0) a += 360.0f;
    return a - 180.0f;
}

static float clampf(float v, float lo, float hi)
{
    return v < lo ? lo : v > hi ? hi : v;
}

static void axis_init(turret_axis_t *a, float speed, float accel, float step)
{
    memset(a, 0, sizeof *a);
    a->speed = speed;
    a->accel = accel;
    a->step = step;
}

/* One step of a trapezoid move toward goal. */
static void axis_step(turret_axis_t *a, float dt)
{
    float d = a->goal - a->pos;
    if (fabsf(d) < 1e-4f && fabsf(a->vel) < 1e-3f) {
        a->pos = a->goal;
        a->vel = 0;
        return;
    }
    float want = sqrtf(2.0f * a->accel * fabsf(d));
    if (want > a->speed) want = a->speed;
    if (d < 0) want = -want;
    float dv = want - a->vel, lim = a->accel * dt;
    a->vel += clampf(dv, -lim, lim);
    float next = a->pos + a->vel * dt;
    if ((a->goal - next) * d <= 0) {           /* reached or passed the goal this step */
        a->pos = a->goal;
        a->vel = 0;
    } else {
        a->pos = next;
    }
}

static bool axis_still(const turret_axis_t *a)
{
    return a->vel == 0 && a->pos == a->goal;
}

static float quant(float v, float step)
{
    return roundf(v / step) * step;
}

void turret_init(turret_t *t, uint32_t now)
{
    memset(t, 0, sizeof *t);
    axis_init(&t->yaw, TURRET_YAW_SPEED, TURRET_YAW_ACCEL, TURRET_YAW_STEP);
    axis_init(&t->pitch, TURRET_PITCH_SPEED, TURRET_PITCH_ACCEL, TURRET_PITCH_STEP);
    t->last_ms = now;
}

static void fail(turret_t *t, turret_event_t *ev, const char *error)
{
    if (ev) memset(ev, 0, sizeof *ev);
    if (!t->busy) return;
    t->busy = false;
    if (ev) {
        ev->result = TURRET_FAILED;
        ev->tag = t->tag;
        ev->error = error;
    }
}

void turret_attach(turret_t *t, bool attached, uint32_t now, turret_event_t *ev)
{
    if (ev) memset(ev, 0, sizeof *ev);
    if (attached == t->attached) return;
    if (!attached) {
        fail(t, ev, "the turret came off (magnetic breakaway)");
        t->mode = TURRET_IDLE;
        t->target_known = false;
    } else {
        /* The servos report their real positions when the turret comes back: start from there
           (the sensor head straight ahead after a breakaway, as it springs back). */
        turret_init(t, now);
    }
    t->attached = attached;
    t->last_ms = now;
}

static void set_goal(turret_t *t, float yaw, float pitch)
{
    /* No slip ring: the yaw stays within its stops, so a goal across the back goes the long way
       round. A direction past the stops (straight behind) waits at the stop nearer where the
       turret is, so a target crossing behind the wearer does not swing it round to the other one. */
    float w = wrap180(yaw);
    if (w > TURRET_YAW_LIMIT || w < -TURRET_YAW_LIMIT) w = t->yaw.pos >= 0 ? TURRET_YAW_LIMIT : -TURRET_YAW_LIMIT;
    t->yaw.goal = w;
    t->pitch.goal = clampf(pitch, TURRET_PITCH_MIN, TURRET_PITCH_MAX);
}

bool turret_aim(turret_t *t, uint32_t tag, float yaw, float pitch, uint32_t now, turret_event_t *replaced,
                const char **error)
{
    if (replaced) memset(replaced, 0, sizeof *replaced);
    if (!t->attached) {
        *error = "no turret attached";
        return false;
    }
    if (!(yaw >= -TURRET_YAW_LIMIT && yaw <= TURRET_YAW_LIMIT)) {
        *error = "yaw must be -170 to 170 (the turret's cable stops it there)";
        return false;
    }
    if (!(pitch >= TURRET_PITCH_MIN && pitch <= TURRET_PITCH_MAX)) {
        *error = "pitch must be -35 to 60";
        return false;
    }
    fail(t, replaced, "replaced by a newer turret command");
    t->target_known = false;
    /* (rounding to a servo step must not carry a goal at a stop past it: set_goal would take that
       for "behind" and could send it to the other stop) */
    set_goal(t, clampf(quant(yaw, t->yaw.step), -TURRET_YAW_LIMIT, TURRET_YAW_LIMIT), quant(pitch, t->pitch.step));
    t->mode = TURRET_MOVING;
    t->busy = true;
    t->tag = tag;
    t->started = now;
    return true;
}

bool turret_home(turret_t *t, uint32_t tag, uint32_t now, turret_event_t *replaced, const char **error)
{
    return turret_aim(t, tag, 0, 0, now, replaced, error);
}

void turret_track(turret_t *t, bool on, uint32_t now, turret_event_t *replaced)
{
    if (replaced) memset(replaced, 0, sizeof *replaced);
    if (!t->attached) return;
    fail(t, replaced, on ? "replaced by tracking" : "tracking stopped");
    t->target_known = false;
    t->seen_ms = now;
    if (on) {
        t->mode = TURRET_TRACKING;
    } else {
        t->mode = TURRET_IDLE;
        t->yaw.goal = t->yaw.pos;
        t->pitch.goal = t->pitch.pos;
    }
}

void turret_detection(turret_t *t, float bearing_yaw, float bearing_pitch, float pose_yaw, float pose_pitch,
                      float head_yaw, float head_pitch, uint32_t taken, uint32_t now)
{
    if (!t->attached || (t->mode != TURRET_TRACKING && t->mode != TURRET_LOST)) return;
    float wy = head_yaw + pose_yaw + bearing_yaw, wp = pose_pitch + bearing_pitch - head_pitch;
    int32_t dt = (int32_t)(taken - t->target_taken);
    if (t->target_known && t->mode == TURRET_TRACKING && dt > 0) {
        /* Gate: where the target should be now, from its last position and speed. A detection
           far from it is held back as an outlier (a reflection, another sticker), and taken only
           if the next detection agrees with it (the target really moved, or a new one). */
        float ahead = (float)(dt > (int32_t)TURRET_PREDICT_MS ? (int32_t)TURRET_PREDICT_MS : dt) / 1000.0f;
        float ey = wrap180(wy - (t->target_world_yaw + t->target_vel_yaw * ahead));
        float ep = wp - (t->target_world_pitch + t->target_vel_pitch * ahead);
        if (ey * ey + ep * ep > (float)TURRET_GATE_DEG * TURRET_GATE_DEG) {
            bool agrees = t->outlier_known && (int32_t)(taken - t->outlier_taken) > 0
                          && (int32_t)(taken - t->outlier_taken) <= 1000
                          && wrap180(wy - t->outlier_yaw) * wrap180(wy - t->outlier_yaw)
                             + (wp - t->outlier_pitch) * (wp - t->outlier_pitch)
                             <= (float)TURRET_GATE_DEG * TURRET_GATE_DEG;
            if (!agrees) {
                t->outlier_known = true;
                t->outlier_yaw = wy;
                t->outlier_pitch = wp;
                t->outlier_taken = taken;
                t->outliers++;
                return;
            }
            t->target_known = false;               /* re-acquired: start the speed afresh */
            dt = 0;
        }
    }
    t->outlier_known = false;
    if (t->target_known && t->mode == TURRET_TRACKING && dt >= 40 && dt <= 1000) {
        /* the target's speed, smoothed over detections (a detector's box jitters) */
        float vy = wrap180(wy - t->target_world_yaw) * 1000.0f / (float)dt;
        float vp = (wp - t->target_world_pitch) * 1000.0f / (float)dt;
        t->target_vel_yaw = 0.5f * t->target_vel_yaw + 0.5f * vy;
        t->target_vel_pitch = 0.5f * t->target_vel_pitch + 0.5f * vp;
    } else if (dt <= 0 && t->target_known) {
        return;                                   /* older than what we have */
    } else {
        t->target_vel_yaw = t->target_vel_pitch = 0;
    }
    t->target_world_yaw = wy;
    t->target_world_pitch = wp;
    t->target_taken = taken;
    t->target_known = true;
    t->seen_ms = now;
    t->mode = TURRET_TRACKING;
}

void turret_pose(const turret_t *t, float *yaw, float *pitch)
{
    *yaw = quant(t->yaw.pos, t->yaw.step);
    *pitch = quant(t->pitch.pos, t->pitch.step);
}

bool turret_tick(turret_t *t, uint32_t now, float head_yaw, float head_pitch, bool visor_moving, turret_event_t *ev)
{
    if (ev) memset(ev, 0, sizeof *ev);
    float dt = (float)(int32_t)(now - t->last_ms) / 1000.0f;
    t->last_ms = now;
    t->head_yaw = head_yaw;
    t->head_pitch = head_pitch;
    if (!t->attached || dt <= 0) return false;
    if (dt > 0.1f) dt = 0.1f;
    turret_mode_t was_mode = t->mode;
    bool was_still = axis_still(&t->yaw) && axis_still(&t->pitch);

    if (t->mode == TURRET_TRACKING) {
        if (t->target_known && now - t->seen_ms > TURRET_LOST_MS) {
            t->mode = TURRET_LOST;               /* stop where we are */
            t->yaw.goal = t->yaw.pos;
            t->pitch.goal = t->pitch.pos;
        } else if (!t->target_known && now - t->seen_ms > TURRET_LOST_MS) {
            t->mode = TURRET_LOST;
        } else if (t->target_known) {            /* head feed-forward: keep it fixed in the world */
            int32_t age = (int32_t)(now - t->target_taken);
            float ahead = (float)(age < 0 ? 0 : age > TURRET_PREDICT_MS ? TURRET_PREDICT_MS : age) / 1000.0f;
            set_goal(t, t->target_world_yaw + t->target_vel_yaw * ahead - head_yaw,
                     t->target_world_pitch + t->target_vel_pitch * ahead + head_pitch);
        }
    }

    t->held = visor_moving;
    if (t->held) {                               /* interlock: stand still, the clock waits */
        t->yaw.vel = t->pitch.vel = 0;
        t->started += (uint32_t)(dt * 1000.0f);
    } else {
        axis_step(&t->yaw, dt);
        axis_step(&t->pitch, dt);
    }

    bool still = axis_still(&t->yaw) && axis_still(&t->pitch);
    if (t->busy && still && !t->held) {
        t->busy = false;
        t->mode = TURRET_IDLE;
        if (ev) {
            ev->result = TURRET_DONE;
            ev->tag = t->tag;
        }
    } else if (t->busy && (int32_t)(now - t->started) > TURRET_COMMAND_MS) {
        fail(t, ev, "the turret did not reach the position in time");
        t->mode = TURRET_IDLE;
    }
    return t->mode != was_mode || still != was_still || (ev && ev->result != TURRET_NONE);
}

void turret_camera_used(turret_t *t, uint32_t now)
{
    t->camera_until = now + TURRET_CAMERA_MS;
}

bool turret_light(const turret_t *t, uint32_t now)
{
    return t->attached && (t->mode == TURRET_TRACKING || t->mode == TURRET_LOST ||
                           (int32_t)(t->camera_until - now) > 0);
}

const char *turret_mode_name(turret_mode_t m)
{
    switch (m) {
    case TURRET_MOVING: return "moving";
    case TURRET_TRACKING: return "tracking";
    case TURRET_LOST: return "target lost";
    default: return "idle";
    }
}

size_t turret_state_json(const turret_t *t, char *buf, size_t size)
{
    if (!size) return 0;
    buf[0] = 0;
    if (!t->attached) return 0;
    float y, p;
    turret_pose(t, &y, &p);
    if (fabsf(y) < 0.05f) y = 0;                 /* no "-0.0" */
    if (fabsf(p) < 0.05f) p = 0;
    bool moving = !(axis_still(&t->yaw) && axis_still(&t->pitch));
    int n = snprintf(buf, size, "{\"yaw\":%.1f,\"pitch\":%.1f,\"moving\":%s,\"mode\":\"%s\",\"laser\":false}",
                     (double)y, (double)p, moving ? "true" : "false", turret_mode_name(t->mode));
    return n < 0 ? 0 : (size_t)n >= size ? size - 1 : (size_t)n;
}
