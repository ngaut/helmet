/*
 * The crown turret's motion controller (cad/TURRET.md): a yaw servo (Feetech STS3032,
 * −170°…+170°, 0.088° steps; no slip ring, so it never turns through the back) and a pitch servo (SCS0009, −35°…+60°,
 * 0.29° steps) carrying the sensor head (camera; the laser is never switched on here).
 *
 *   - turret_aim / turret_home: Jarvis's turret_aim(yaw, pitch) and turret_home, angles relative
 *     to the helmet's straight ahead. Yaw goes the way that stays within its stops. The command is confirmed
 *     (TURRET_DONE) when the head arrives, so a "look" right after it sees the new direction.
 *     A newer command replaces one in flight, which is reported TURRET_FAILED.
 *   - Smooth moves: setpoints follow a trapezoid (speed and acceleration limits per axis), the way
 *     the servos' goal position + speed + acceleration registers would be written.
 *   - Interlock: while the visor moves the turret holds still (the battery cannot feed both
 *     drives at their peaks); commands wait and continue afterwards.
 *   - Tracking: follows a target the camera detects (~6 detections a second, each a bearing in
 *     the camera's frame). The head's yaw and pitch (the left badge's IMU) feed forward, so the target stays put
 *     in the world while the wearer turns; no detection for TURRET_LOST_MS: the turret stops and
 *     reports the target lost.
 *   - Magnetic breakaway: a detached turret fails what is in flight and reports nothing more.
 *   - The status light is on while the camera is in use (privacy).
 *
 * Portable (tested on a PC, compiled into the web simulator); one task owns a turret_t.
 * SPDX-License-Identifier: Apache-2.0
 */
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define TURRET_PITCH_MIN (-35.0f)
#define TURRET_PITCH_MAX 60.0f
#define TURRET_YAW_LIMIT 170.0f
#define TURRET_YAW_STEP 0.087890625f       /* 360 / 4096 */
#define TURRET_PITCH_STEP 0.29296875f      /* 300 / 1024 */
#define TURRET_YAW_SPEED 240.0f            /* deg/s */
#define TURRET_YAW_ACCEL 900.0f            /* deg/s^2 */
#define TURRET_PITCH_SPEED 300.0f
#define TURRET_PITCH_ACCEL 1500.0f

enum {
    TURRET_COMMAND_MS = 5000,     /* a move that has not arrived by then failed */
    TURRET_LOST_MS = 1500,        /* tracking: no detection for this long = target lost */
    TURRET_CAMERA_MS = 1200,      /* the status light stays on this long after a picture */
    TURRET_PREDICT_MS = 500,      /* tracking: extrapolate the target's motion at most this far */
    TURRET_GATE_DEG = 8,          /* tracking: a detection this far from where the target should be
                                     is an outlier (a false detection) unless the next one agrees */
};

typedef enum { TURRET_IDLE = 0, TURRET_MOVING, TURRET_TRACKING, TURRET_LOST } turret_mode_t;

typedef enum { TURRET_NONE = 0, TURRET_DONE, TURRET_FAILED } turret_result_t;

typedef struct {
    turret_result_t result;
    uint32_t tag;
    const char *error;            /* static text for TURRET_FAILED */
} turret_event_t;

typedef struct {
    float pos, vel;               /* setpoint (deg) and its speed */
    float goal;
    float speed, accel, step;
} turret_axis_t;

typedef struct {
    bool attached;
    turret_axis_t yaw, pitch;
    turret_mode_t mode;
    /* the command in flight */
    bool busy;
    uint32_t tag, started;
    /* tracking: the target's direction in the world (head yaw/pitch + turret + bearing) */
    bool target_known;
    float target_world_yaw, target_world_pitch;
    float target_vel_yaw, target_vel_pitch;   /* deg/s in the world, from successive detections */
    uint32_t target_taken;                    /* when the last picture with the target was taken */
    bool outlier_known;                       /* a detection outside the gate, held back */
    float outlier_yaw, outlier_pitch;
    uint32_t outlier_taken;
    unsigned outliers;                        /* how many were dropped (for a display or a log) */
    uint32_t seen_ms;
    /* inputs */
    float head_yaw, head_pitch;   /* deg, + turn right, + nod down */
    bool held;                    /* interlock active (visor moving) */
    uint32_t camera_until;
    uint32_t last_ms;
} turret_t;

void turret_init(turret_t *t, uint32_t now);

/* The turret was plugged in (true) or broke away / was unplugged (false; fails what is in flight). */
void turret_attach(turret_t *t, bool attached, uint32_t now, turret_event_t *ev);

/* Jarvis: point at (yaw −170…170, pitch −35…60). False with an error in `ev` for bad angles or
   no turret. A command in flight is replaced and reported FAILED in `replaced`. */
bool turret_aim(turret_t *t, uint32_t tag, float yaw, float pitch, uint32_t now, turret_event_t *replaced,
                const char **error);
bool turret_home(turret_t *t, uint32_t tag, uint32_t now, turret_event_t *replaced, const char **error);

/* Tracking on / off (on: follow detections until lost). Ends a command in flight. */
void turret_track(turret_t *t, bool on, uint32_t now, turret_event_t *replaced);

/* A detection: the target's bearing from the camera's optical axis (deg, + right, + up) in the
   picture taken at `taken`, with the turret pose (turret_pose()) and head angles of that moment.
   The detector delivers it later (`now`); successive detections give the target's speed, and the
   turret aims where the target is now, not where it was in the picture. */
void turret_detection(turret_t *t, float bearing_yaw, float bearing_pitch, float pose_yaw, float pose_pitch,
                      float head_yaw, float head_pitch, uint32_t taken, uint32_t now);

/* Every ~10 ms. head_*: the head angles (deg, the left badge's IMU); visor_moving: the interlock. Fills `ev` when
   a command finished or failed. Returns true when the reported state changed (worth sending). */
bool turret_tick(turret_t *t, uint32_t now, float head_yaw, float head_pitch, bool visor_moving, turret_event_t *ev);

/* The camera took a picture (status light on for a moment). */
void turret_camera_used(turret_t *t, uint32_t now);
bool turret_light(const turret_t *t, uint32_t now);

/* Where the head points now, relative to the helmet (deg, servo steps). */
void turret_pose(const turret_t *t, float *yaw, float *pitch);

/* {"yaw":12.3,"pitch":-4.1,"moving":false,"mode":"idle","laser":false}; "" when detached. */
size_t turret_state_json(const turret_t *t, char *buf, size_t size);
const char *turret_mode_name(turret_mode_t m);

#ifdef __cplusplus
}
#endif
