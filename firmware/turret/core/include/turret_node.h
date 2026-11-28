/*
 * The crown turret as a Jarvis node: the portable core of the firmware on its own computer, the
 * XIAO ESP32S3 Sense in the stage's right arm (claude/turret.md, claude/system_architecture.md).
 *
 * The turret is a plug-in: the helmet gives it power through the pogo pins, and it does the rest
 * itself, so it is there exactly while it is plugged in.
 *   - Jarvis: the left ear badge's client (ear-voice/main/jarvis/jv_client.c) over the XIAO's own
 *     Wi-Fi, as node "turret" of the same helmet (same device key). Pictures go this way too:
 *     the slip ring's serial line is far too slow for them.
 *   - Servos: the yaw (STS3032, in the base) and pitch (SCS0009, in the stage) servos on one
 *     Feetech serial bus, through the slip ring; the XIAO drives it and reads both positions back.
 *   - Head angles: from the 6-axis IMU next to the XIAO (I2C). It sits on the yawing stage, so it
 *     measures the head's motion plus the turret's own yaw; the yaw servo's position is taken out
 *     (head = stage turned back by the servo's yaw). The turret calibrates it itself
 *     (turret_imu.h): the gyro bias in every still second, and once per board the board's tilt,
 *     by turning once round its yaw axis right after a still second while it is idle and the
 *     helmet stands within 30 deg of upright (lying on its side or upside down, the turret may be
 *     against the table). Any command stops the turn; it is tried again at the next still second,
 *     at most 3 times a boot.
 *   - Visor interlock: the left badge's visor status broadcast (ESP-NOW on the same Wi-Fi channel,
 *     jv_visor_status.h). While the visor may be moving, the servos hold still (current limit).
 *   - Detector: the camera's detections, matched with the head angles and servo positions of the
 *     moment the picture was taken (kept for the last 640 ms).
 *
 * It offers Jarvis:
 *   - caps "turret", and "camera" while the camera works;
 *   - turret_aim / turret_home, acked when the sensor head has arrived (the "turret" state is sent
 *     first, so Jarvis knows the pose when the ack comes);
 *   - camera_snap: one JPEG, acked with {"jpg": base64, "w", "h"};
 *   - state "turret": {"yaw", "pitch", "moving", "mode", "laser": false}.
 * The board glue (ESP-IDF later; sim/web/badges/turret_wasm.c in the web simulator) runs
 * turret_node_run() on a network task and turret_node_tick() every 10 ms on a control task.
 * SPDX-License-Identifier: Apache-2.0
 */
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "jv_client.h"
#include "turret_ctl.h"
#include "turret_imu.h"

#ifdef __cplusplus
extern "C" {
#endif

typedef struct {
    const char *fw;
    const char *discovery_addr;   /* "255.255.255.255" */
    uint16_t discovery_port;      /* 8766 */
    /* The camera: a JPEG of what it sees now into buf (at most cap bytes); returns its size, or 0
       if there is none. Called on the network task. */
    size_t (*camera_jpeg)(uint8_t *buf, size_t cap, int *w, int *h, void *user);
    bool (*camera_ready)(void *user);       /* the camera works */
    /* The IMU calibration, kept like the device key (NVS): load returns false if there is none. */
    bool (*cal_load)(turret_imu_cal_t *cal, void *user);
    void (*cal_save)(const turret_imu_cal_t *cal, void *user);
    void *user;
} turret_node_config_t;

typedef struct turret_node turret_node_t;

turret_node_t *turret_node_new(const turret_node_config_t *config, uint32_t now);
jv_client_t *turret_node_client(turret_node_t *t);

/* The network task: never returns. */
void turret_node_run(turret_node_t *t);

/* Every 10 ms (control task): the IMU sample (stage frame: x right, y forward, z up when the
   turret faces straight ahead; deg/s and g) and the servos' positions read back from the bus
   (deg, the controller's convention: yaw + right, pitch + up). */
void turret_node_tick(turret_node_t *t, uint32_t now, const float gyro_dps[3], const float accel_g[3],
                      float servo_yaw, float servo_pitch);

/* An ESP-NOW broadcast heard on the Wi-Fi channel (the visor status; anything else is ignored). */
void turret_node_espnow(turret_node_t *t, const uint8_t *data, size_t len, uint32_t now);

/* The camera's detector: the target's bearing in the picture taken at `taken` (see
   turret_detection(); the pose and head angles of that moment come from the node's own record). */
void turret_node_detection(turret_node_t *t, float bearing_yaw, float bearing_pitch, uint32_t taken);

/* By hand (a button, a remote): tracking on / off, aim. Return false with a reason if refused. */
void turret_node_track(turret_node_t *t, bool on);
bool turret_node_aim(turret_node_t *t, float yaw, float pitch, const char **error);

/* Forget the device key and pair again (a button; in the simulator, after a revoke). */
void turret_node_forget(turret_node_t *t);

/* For a display: a copy of the controller; the head angles as the turret estimates them
   (deg: yaw + right, pitch + nod down, roll + right ear down); the visor interlock. */
void turret_node_turret(turret_node_t *t, turret_t *out);
void turret_node_head(turret_node_t *t, float *yaw, float *pitch, float *roll);
bool turret_node_visor_hold(turret_node_t *t);
/* The IMU's calibration as it stands, and whether the alignment turn is under way. */
turret_imu_state_t turret_node_imu(turret_node_t *t, turret_imu_cal_t *cal, bool *turning);

#ifdef __cplusplus
}
#endif
