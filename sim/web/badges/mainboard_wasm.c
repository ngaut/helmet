/*
 * The helmet mainboard for the web simulator: firmware/mainboard/core (its Jarvis node, with the
 * firmware's jv_client.c) and common/turret_ctl, compiled to WebAssembly with Asyncify like the
 * left badge. The page plays the board around it: the camera (a JPEG of the 3D view from the
 * turret's lens), the head's angles from the right badge, the visor interlock, the detector.
 * SPDX-License-Identifier: Apache-2.0
 */
#include <string.h>

#include "mainboard.h"
#include "sim_port.h"

SIM_IMPORT(camera_jpeg) int js_camera_jpeg(uint8_t *buf, size_t cap, int *w, int *h);
SIM_IMPORT(camera_ready) int js_camera_ready(void);

static mainboard_t *mb;
static turret_t view;
static float pose[2];
static uint32_t last;
/* The servos follow the controller's setpoint with a lag (about 30 ms), unless ideal: where the
   sensor head (and its camera) really points. */
static bool ideal;
static float real_yaw, real_pitch;

__attribute__((export_name("mb_ideal"))) void mb_ideal(int on) { ideal = on != 0; }

static size_t camera_jpeg(uint8_t *buf, size_t cap, int *w, int *h, void *user)
{
    (void)user;
    int n = js_camera_jpeg(buf, cap, w, h);
    return n > 0 ? (size_t)n : 0;
}

static bool camera_ready(void *user)
{
    (void)user;
    return js_camera_ready() != 0;
}

__attribute__((export_name("mb_init"))) int mb_init(uint32_t now)
{
    sim_set_now(now);
    mainboard_config_t c = {.fw = "mainboard-0.1", .camera_jpeg = camera_jpeg, .camera_ready = camera_ready};
    mb = mainboard_new(&c, now);
    last = now;
    return mb != NULL;
}

/* The network task: called once, and again by the page each time a wait is over (Asyncify). */
__attribute__((export_name("mb_net_start"))) void mb_net_start(void)
{
    if (mb) mainboard_run(mb);
}

/* Advance the control task to `now` in 10 ms steps. Returns 1 if the turret moved or changed. */
__attribute__((export_name("mb_step"))) int mb_step(uint32_t now, float head_yaw, float head_pitch, int visor_moving)
{
    extern uint32_t sim_jv_latest;          /* never tick before a time the network task has read */
    if (now - last > 2000) last = now - 2000;
    turret_t before = view;
    while ((int32_t)(now - last) >= 10) {
        last += 10;
        uint32_t at = (int32_t)(sim_jv_latest - last) > 0 ? sim_jv_latest : last;
        sim_set_now(at);
        mainboard_tick(mb, at, head_yaw, head_pitch, visor_moving != 0);
        mainboard_turret(mb, &view);
        float sy, sp;
        turret_pose(&view, &sy, &sp);
        float dy = sy - real_yaw;
        while (dy > 180) dy -= 360;
        while (dy < -180) dy += 360;
        float k = ideal ? 1.0f : 10.0f / 40.0f;              /* first order, tau 30 ms, 10 ms steps */
        real_yaw += k * dy;
        if (real_yaw > 180) real_yaw -= 360;
        if (real_yaw < -180) real_yaw += 360;
        real_pitch += k * (sp - real_pitch);
    }
    mainboard_turret(mb, &view);
    return memcmp(&before.yaw, &view.yaw, sizeof view.yaw) || memcmp(&before.pitch, &view.pitch, sizeof view.pitch)
           || before.mode != view.mode || before.attached != view.attached;
}

__attribute__((export_name("mb_detection"))) void mb_detection(float by, float bp, float py, float pp, float hy, float hp,
                                                               uint32_t taken)
{
    mainboard_detection(mb, by, bp, py, pp, hy, hp, taken);
}

__attribute__((export_name("mb_forget"))) void mb_forget(void) { mainboard_forget(mb); }
__attribute__((export_name("mb_attach"))) void mb_attach(int on) { mainboard_attach(mb, on != 0); }
__attribute__((export_name("mb_track"))) void mb_track(int on) { mainboard_track(mb, on != 0); }

/* Aim by hand. Returns NULL if accepted, else the reason. */
__attribute__((export_name("mb_aim"))) const char *mb_aim(float yaw, float pitch)
{
    const char *err = NULL;
    return mainboard_aim(mb, yaw, pitch, &err) ? NULL : err;
}

/* Where the sensor head really points (yaw, pitch in degrees), as two floats. */
__attribute__((export_name("mb_pose"))) float *mb_pose(void)
{
    pose[0] = real_yaw;
    pose[1] = real_pitch;
    return pose;
}

__attribute__((export_name("mb_state"))) const char *mb_state(void)
{
    if (!view.attached) return "";
    turret_state_json(&view, sim_scratch(1), 512);
    return sim_scratch(1);
}

__attribute__((export_name("mb_mode"))) int mb_mode(void) { return view.attached ? (int)view.mode : -1; }
__attribute__((export_name("mb_light"))) int mb_light(void) { return turret_light(&view, sim_now); }
__attribute__((export_name("mb_held"))) int mb_held(void) { return view.held; }

static uint32_t async_area[2 + 16384];
__attribute__((export_name("mb_async_area"))) uint32_t *mb_async_area(void) { return async_area; }
