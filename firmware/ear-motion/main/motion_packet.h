/*
 * The 22-byte pose packet of the BLE motion service (protocol/PROTOCOL.md), little-endian:
 *   u16 seq | i16 qw qx qy qz (Q14) | i16 gyro x y z (0.1 deg/s) | i16 accel x y z (mg)
 * All vectors are in the head frame (x right, y forward, z up).
 * SPDX-License-Identifier: Apache-2.0
 */
#pragma once

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define MOTION_POSE_PACKET_LEN 22

void motion_pose_pack(uint8_t out[MOTION_POSE_PACKET_LEN], uint16_t seq, const float q[4],
                      const float gyro_dps[3], const float accel_g[3]);

#ifdef __cplusplus
}
#endif
