/*
 * The crown turret for the web simulator: firmware/common/turret_ctl compiled to WebAssembly.
 * The page plays the helmet mainboard around it: it passes Jarvis's turret commands in, the IMU's
 * head angles, the visor interlock and the camera's detections, and turns the 3D sensor head to
 * the pose this code reports.
 * SPDX-License-Identifier: Apache-2.0
 */
#include <string.h>

#include "sim_port.h"
#include "turret_ctl.h"

SIM_IMPORT(turret_done) void js_turret_done(uint32_t tag, int ok, const char *error);

static turret_t t;
static float pose[2];

static void report(const turret_event_t *ev)
{
    if (ev->result == TURRET_DONE) js_turret_done(ev->tag, 1, "");
    else if (ev->result == TURRET_FAILED) js_turret_done(ev->tag, 0, ev->error);
}

__attribute__((export_name("turret_init"))) void turret_init_w(uint32_t now)
{
    sim_set_now(now);
    turret_init(&t, now);
}

__attribute__((export_name("turret_attach"))) void turret_attach_w(int on)
{
    turret_event_t ev;
    turret_attach(&t, on != 0, sim_now, &ev);
    report(&ev);
}

/* Returns 1 if accepted; otherwise 0 and the error in scratch 0. */
__attribute__((export_name("turret_aim"))) int turret_aim_w(uint32_t tag, float yaw, float pitch)
{
    turret_event_t ev;
    const char *err = "";
    bool ok = turret_aim(&t, tag, yaw, pitch, sim_now, &ev, &err);
    report(&ev);
    if (!ok) strncpy(sim_scratch(0), err, 511);
    return ok;
}

__attribute__((export_name("turret_home"))) int turret_home_w(uint32_t tag)
{
    return turret_aim_w(tag, 0, 0);
}

__attribute__((export_name("turret_track"))) void turret_track_w(int on)
{
    turret_event_t ev;
    turret_track(&t, on != 0, sim_now, &ev);
    report(&ev);
}

__attribute__((export_name("turret_detection"))) void turret_detection_w(float by, float bp, float py, float pp,
                                                                        float hy, float hp, uint32_t taken)
{
    turret_detection(&t, by, bp, py, pp, hy, hp, taken, sim_now);
}

/* Advance to `now` in 10 ms steps. Returns 1 when the state worth reporting changed. */
__attribute__((export_name("turret_step"))) int turret_step_w(uint32_t now, float head_yaw, float head_pitch,
                                                              int visor_moving)
{
    int changed = 0;
    uint32_t at = t.last_ms;
    if (now - at > 2000) at = now - 2000;
    while ((int32_t)(now - at) >= 10) {
        at += 10;
        sim_set_now(at);
        turret_event_t ev;
        changed |= turret_tick(&t, at, head_yaw, head_pitch, visor_moving != 0, &ev);
        report(&ev);
    }
    sim_set_now(now);
    return changed;
}

/* The sensor head's pose (yaw, pitch in degrees), as two floats. */
__attribute__((export_name("turret_pose"))) float *turret_pose_w(void)
{
    turret_pose(&t, &pose[0], &pose[1]);
    return pose;
}

__attribute__((export_name("turret_state"))) const char *turret_state_w(void)
{
    turret_state_json(&t, sim_scratch(1), 512);
    return sim_scratch(1);
}

__attribute__((export_name("turret_mode"))) int turret_mode_w(void) { return t.attached ? (int)t.mode : -1; }
__attribute__((export_name("turret_light"))) int turret_light_w(void) { return turret_light(&t, sim_now); }
__attribute__((export_name("turret_camera_used"))) void turret_camera_used_w(void) { turret_camera_used(&t, sim_now); }
__attribute__((export_name("turret_held"))) int turret_held_w(void) { return t.held; }
