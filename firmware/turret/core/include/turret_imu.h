/*
 * The turret's 6-axis IMU (no magnetometer: next to the mount's N52 magnets, steel plates and
 * servo motors it would be useless, and tracking needs no absolute heading), calibrated by the
 * turret itself:
 *
 *   - Gyro bias. A cheap 6-axis part is off by 1-3 deg/s per axis, which would turn into that much
 *     yaw drift. Whenever the IMU has been still for a second (servos holding, gyro and
 *     accelerometer steady: the helmet on a table, or a very still head), the mean gyro reading of
 *     that second is the bias: the first such second of a boot sets it, later ones follow it
 *     slowly (it wanders with temperature). Until the first, a saved bias is used.
 *
 *   - Mounting tilt. The IMU board can sit a few degrees off the stage (foam, solder, the bay's
 *     tolerances), which mixes the turret's and the head's turns into the wrong axes. Once per
 *     board, the turret turns itself once round its yaw axis (three 120 deg legs); the gyro's
 *     direction during that turn is the yaw axis in the board's frame. Samples count only while
 *     the gyro's rate matches the yaw servo's own encoder (so the head was still). The twist of
 *     the board about that axis cannot be seen this way (the head's tilt is unknown); it is taken
 *     as built, where a degree or two only mixes a few percent of pitch into roll.
 *
 * The calibration is kept like the device key (the glue saves it: NVS on the board). Portable;
 * not thread-safe (the control task owns it).
 * SPDX-License-Identifier: Apache-2.0
 */
#pragma once

#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

enum {
    TURRET_IMU_WINDOW = 100,           /* samples (10 ms): one still second */
    TURRET_IMU_SPIN_MIN = 60,          /* samples that agree with the encoder for a turn to count */
};

/* What is saved (28 bytes, little-endian floats as the CPU has them). */
typedef struct {
    float bias[3];                     /* deg/s, board frame */
    float axis[3];                     /* the stage's yaw axis (+ up) in the board frame, unit */
    uint8_t has_bias, has_axis, pad[2];
} turret_imu_cal_t;

typedef enum { TURRET_IMU_RAW = 0, TURRET_IMU_BIAS, TURRET_IMU_ALIGNED } turret_imu_state_t;

typedef struct {
    turret_imu_cal_t cal;
    bool learned;                      /* the bias was measured this boot */
    float R[9];                        /* board frame -> stage frame (row major) */
    /* the current still window */
    unsigned n;
    unsigned windows;                  /* still seconds seen (each one a moment to calibrate in) */
    double gs[3], gq[3], as[3], aq[3];
    /* the alignment turn */
    bool spinning;
    unsigned spin_ok, spin_bad;
    double spin_sum[3];
    float last_yaw;
    bool have_last;
    bool dirty;                        /* the calibration changed: save it */
} turret_imu_t;

/* saved: the stored calibration, or NULL. */
void turret_imu_init(turret_imu_t *m, const turret_imu_cal_t *saved);

/* One sample. raw_*: the board's gyro (deg/s) and accelerometer (g); servo_yaw: read back (deg);
   servos_still: neither servo has moved since the last sample. Fills the stage-frame, bias-free
   readings. Returns true when the stage is still (the fusion then stops integrating the gyro). */
bool turret_imu_sample(turret_imu_t *m, const float raw_g[3], const float raw_a[3], float servo_yaw,
                       bool servos_still, float dt, float out_g[3], float out_a[3]);

/* The alignment turn: begin before the first leg; end after the last (true: the axis was taken). */
void turret_imu_spin_begin(turret_imu_t *m);
bool turret_imu_spin_end(turret_imu_t *m);
void turret_imu_spin_abort(turret_imu_t *m);

turret_imu_state_t turret_imu_state(const turret_imu_t *m);

#ifdef __cplusplus
}
#endif
