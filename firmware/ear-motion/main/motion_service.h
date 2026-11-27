/*
 * Ties it together: reads sugarat_imu at 100 Hz, remaps to the head frame, fuses, detects
 * gestures and streams pose packets over BLE. Runs on its own task; the UI only reads
 * motion_service_snapshot() and calls motion_service_recenter().
 * SPDX-License-Identifier: Apache-2.0
 */
#pragma once

#include <stdbool.h>
#include <stdint.h>

#include "esp_err.h"
#include "motion_ble.h"
#include "motion_gesture.h"

#ifdef __cplusplus
extern "C" {
#endif

typedef struct {
    bool imu_ok;
    bool gyro_bias_learned;
    bool still;
    float pitch, roll, yaw;        /* degrees, extension convention: + nod down, + right ear down, + turn right */
    float imu_hz, send_hz;
    motion_ble_state_t ble;
    float ble_interval_ms;
    motion_gesture_t last_gesture;
    uint32_t gesture_count;
    uint32_t read_errors;
} motion_snapshot_t;

/* Start the IMU, BLE and the fusion task. Call once, after sdgoods_touch_init() and sdgoods_hw_info_init(). */
esp_err_t motion_service_start(void);

void motion_service_snapshot(motion_snapshot_t *out);

/* Sends the recenter gesture (the browser takes the current pose as straight ahead) and
   zeroes the angles shown on the badge. */
void motion_service_recenter(void);

#ifdef __cplusplus
}
#endif
