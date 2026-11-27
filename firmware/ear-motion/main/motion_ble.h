/*
 * BLE motion service (NimBLE peripheral), protocol/PROTOCOL.md:
 *   service 6a4e3e10-6b3a-4c1e-9a7e-0d1e5b7a4a01 (advertised)
 *   pose    ...4a02  read + notify, 22 bytes
 *   gesture ...4a03  read + notify, 1 byte (1 nod, 2 shake, 3 recenter)
 * One central at a time; advertising restarts when it disconnects.
 * SPDX-License-Identifier: Apache-2.0
 */
#pragma once

#include <stdbool.h>
#include <stdint.h>

#include "esp_err.h"

#ifdef __cplusplus
extern "C" {
#endif

typedef enum {
    MOTION_BLE_OFF = 0,
    MOTION_BLE_ADVERTISING,
    MOTION_BLE_CONNECTED,      /* connected, pose notifications not enabled yet */
    MOTION_BLE_STREAMING,      /* the central subscribed to pose notifications */
} motion_ble_state_t;

/* Start the stack and advertise as `name` (at most 20 characters). */
esp_err_t motion_ble_start(const char *name);

/* Send a pose packet if a central subscribed; returns true when it was queued. */
bool motion_ble_send_pose(const uint8_t *pkt, uint16_t len);

/* Send a gesture byte if a central subscribed. */
bool motion_ble_send_gesture(uint8_t gesture);

motion_ble_state_t motion_ble_state(void);

/* Connection interval in ms (0 when not connected). */
float motion_ble_interval_ms(void);

#ifdef __cplusplus
}
#endif
