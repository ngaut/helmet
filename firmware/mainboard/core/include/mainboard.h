/*
 * The helmet mainboard as a Jarvis node: the portable core of its firmware.
 *
 * The mainboard carries the crown turret (common/turret_ctl) and its camera. It connects to Jarvis
 * with the same client as the left ear badge (ear-voice/main/jarvis/jv_client.c) as node
 * "mainboard", in the same helmet as the badge, and offers:
 *   - caps "turret" while the turret is attached, "camera" while it is attached and the camera works;
 *   - turret_aim / turret_home, acked when the sensor head has arrived (the "turret" state is sent
 *     first, so Jarvis knows the pose when the ack comes);
 *   - camera_snap: one JPEG from the turret camera, acked with {"jpg": base64, "w", "h"};
 *   - state "turret": {"yaw", "pitch", "moving", "mode", "laser": false}, or null when detached.
 * The board glue (ESP-IDF later; sim/web/badges/mainboard_wasm.c in the web simulator) runs
 * mainboard_run() on a network task and mainboard_tick() every 10 ms on a control task, and
 * hands in the head's angles (from the right ear badge's IMU), the visor interlock and the
 * camera's detections.
 * SPDX-License-Identifier: Apache-2.0
 */
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "jv_client.h"
#include "turret_ctl.h"

#ifdef __cplusplus
extern "C" {
#endif

typedef struct {
    const char *fw;
    const char *discovery_addr;   /* "255.255.255.255" */
    uint16_t discovery_port;      /* 8766 */
    /* The turret camera: a JPEG of what it sees now into buf (at most cap bytes); returns its
       size, or 0 if there is none. Called on the network task. */
    size_t (*camera_jpeg)(uint8_t *buf, size_t cap, int *w, int *h, void *user);
    bool (*camera_ready)(void *user);       /* a camera is fitted and working */
    void *user;
} mainboard_config_t;

typedef struct mainboard mainboard_t;

mainboard_t *mainboard_new(const mainboard_config_t *config, uint32_t now);
jv_client_t *mainboard_client(mainboard_t *m);

/* The network task: never returns. */
void mainboard_run(mainboard_t *m);

/* Every 10 ms (control task): head yaw / pitch in degrees (+ right, + nod down), whether the
   visor is moving (the turret holds still meanwhile). */
void mainboard_tick(mainboard_t *m, uint32_t now, float head_yaw, float head_pitch, bool visor_moving);

/* The camera's detector: see turret_detection(). */
void mainboard_detection(mainboard_t *m, float bearing_yaw, float bearing_pitch, float pose_yaw, float pose_pitch,
                         float head_yaw, float head_pitch, uint32_t taken);

/* The magnetic mount: the turret came off / went back on. */
void mainboard_attach(mainboard_t *m, bool attached);

/* By hand (buttons, a remote): tracking on / off, aim. Return false with a reason if refused. */
void mainboard_track(mainboard_t *m, bool on);
bool mainboard_aim(mainboard_t *m, float yaw, float pitch, const char **error);

/* Forget the device key and pair again (a button; in the simulator, after a revoke). */
void mainboard_forget(mainboard_t *m);

/* A copy of the turret controller, for a display. */
void mainboard_turret(mainboard_t *m, turret_t *out);

#ifdef __cplusplus
}
#endif
