/*
 * The crown turret for the web simulator: its node firmware (firmware/turret/core: Jarvis node
 * "turret" with the firmware's jv_client.c, common/turret_ctl, the head pose and visor status
 * listeners), compiled to WebAssembly with Asyncify like the left badge. This file plays the
 * hardware around the XIAO:
 *   - the servos on the bus: they follow the controller's goal with a lag (first order, ~35 ms
 *     at 10 ms steps), unless ideal, and are read back in their own steps (0.088 / 0.29 deg);
 *   - the camera (the page's JPEG of the 3D view from the lens) and the ESP-NOW broadcasts heard
 *     (the page carries the left badge's head pose and visor status here).
 * The turret has no IMU: the head's angles come from the left badge's broadcast.
 * SPDX-License-Identifier: Apache-2.0
 */
#include <math.h>
#include <string.h>

#include "sim_port.h"
#include "turret_node.h"

SIM_IMPORT(camera_jpeg) int js_camera_jpeg(uint8_t *buf, size_t cap, int *w, int *h);
SIM_IMPORT(camera_ready) int js_camera_ready(void);

static turret_node_t *tn;
static turret_t view;
static float out2[2], out3[3];
static uint32_t last;
static bool ideal;
static float real_yaw, real_pitch;       /* where the servos (and the camera) really point */

__attribute__((export_name("tn_ideal"))) void tn_ideal(int on) { ideal = on != 0; }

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

__attribute__((export_name("tn_init"))) int tn_init(uint32_t now)
{
    sim_set_now(now);
    turret_node_config_t c = {.fw = "turret-0.1", .camera_jpeg = camera_jpeg, .camera_ready = camera_ready};
    tn = turret_node_new(&c, now);
    last = now;
    return tn != NULL;
}

/* The network task: called once, and again by the page each time a wait is over (Asyncify). */
__attribute__((export_name("tn_net_start"))) void tn_net_start(void)
{
    if (tn) turret_node_run(tn);
}

/* Advance the control task to `now` in 10 ms steps. Returns 1 if the turret moved or changed. */
__attribute__((export_name("tn_step"))) int tn_step(uint32_t now)
{
    extern uint32_t sim_jv_latest;          /* never tick before a time the network task has read */
    if (now - last > 2000) last = now - 2000;
    turret_t before = view;
    while ((int32_t)(now - last) >= 10) {
        last += 10;
        uint32_t at = (int32_t)(sim_jv_latest - last) > 0 ? sim_jv_latest : last;
        sim_set_now(at);
        float ry = roundf(real_yaw / TURRET_YAW_STEP) * TURRET_YAW_STEP;      /* read back in steps */
        float rp = roundf(real_pitch / TURRET_PITCH_STEP) * TURRET_PITCH_STEP;
        turret_node_tick(tn, at, ry, rp);
        turret_node_turret(tn, &view);
        float sy, sp;
        turret_pose(&view, &sy, &sp);
        float g = ideal ? 1.0f : 10.0f / 40.0f;
        real_yaw += g * (sy - real_yaw);
        real_pitch += g * (sp - real_pitch);
    }
    turret_node_turret(tn, &view);
    return memcmp(&before.yaw, &view.yaw, sizeof view.yaw) || memcmp(&before.pitch, &view.pitch, sizeof view.pitch)
           || before.mode != view.mode;
}

/* An ESP-NOW broadcast (in scratch 2), as the XIAO hears it on its Wi-Fi channel. */
__attribute__((export_name("tn_espnow"))) void tn_espnow(int len, uint32_t now)
{
    turret_node_espnow(tn, (const uint8_t *)sim_scratch(2), (size_t)(len < 0 ? 0 : len > 512 ? 512 : len), now);
}

__attribute__((export_name("tn_detection"))) void tn_detection(float by, float bp, uint32_t taken)
{
    turret_node_detection(tn, by, bp, taken);
}

__attribute__((export_name("tn_forget"))) void tn_forget(void) { turret_node_forget(tn); }
__attribute__((export_name("tn_track"))) void tn_track(int on) { turret_node_track(tn, on != 0); }

/* Aim by hand. Returns NULL if accepted, else the reason. */
__attribute__((export_name("tn_aim"))) const char *tn_aim(float yaw, float pitch)
{
    const char *err = NULL;
    return turret_node_aim(tn, yaw, pitch, &err) ? NULL : err;
}

/* Where the sensor head really points (yaw, pitch in degrees). */
__attribute__((export_name("tn_pose"))) float *tn_pose(void)
{
    out2[0] = real_yaw;
    out2[1] = real_pitch;
    return out2;
}

/* The head's angles the turret goes by (yaw, pitch) and whether they are fresh (1) or stale (0). */
__attribute__((export_name("tn_head"))) float *tn_head(void)
{
    out3[2] = turret_node_head(tn, &out3[0], &out3[1]) ? 1.0f : 0.0f;
    return out3;
}

__attribute__((export_name("tn_visor_hold"))) int tn_visor_hold(void) { return turret_node_visor_hold(tn); }

__attribute__((export_name("tn_state"))) const char *tn_state(void)
{
    turret_state_json(&view, sim_scratch(1), 512);
    return sim_scratch(1);
}

__attribute__((export_name("tn_mode"))) int tn_mode(void) { return (int)view.mode; }
__attribute__((export_name("tn_light"))) int tn_light(void) { return turret_light(&view, sim_now); }
__attribute__((export_name("tn_held"))) int tn_held(void) { return view.held; }

static uint32_t async_area[2 + 16384];
__attribute__((export_name("tn_async_area"))) uint32_t *tn_async_area(void) { return async_area; }
