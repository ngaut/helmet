/*
 * The head pose broadcast: the left ear badge tells the turret where the head points, from its own
 * IMU (head.c), so the turret needs no IMU of its own. Tracking feeds the head's yaw and pitch
 * forward, so a target stays put in the world while the wearer turns.
 *
 * Packet: a 16-byte ESP-NOW broadcast on the badge's Wi-Fi channel (the turret's too), little-endian:
 *   0  u32 magic "HHP1"     4  u32 sequence
 *   8  i16 yaw, 0.01 deg (+ turn right; drifts slowly, only relative angles matter)
 *   10 i16 pitch, 0.01 deg (+ nod down)
 *   12 i16 yaw rate, 0.1 deg/s     14 i16 pitch rate, 0.1 deg/s
 * Sent every 20 ms while the badge has a fresh IMU sample.
 *
 * The listener takes the newest packet and runs it forward by its rates for the time since it
 * arrived (at most JV_HEAD_POSE_AHEAD_MS), which covers the radio's delay and a lost packet or
 * two. Nothing for JV_HEAD_POSE_STALE_MS: the pose is stale; the turret then keeps the last one
 * (no feed-forward: it still follows the camera).
 * Portable; not thread-safe (one task owns each struct).
 * SPDX-License-Identifier: Apache-2.0
 */
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define JV_HEAD_POSE_MAGIC 0x31504848u      /* "HHP1" */
#define JV_HEAD_POSE_BYTES 16

enum {
    JV_HEAD_POSE_PERIOD_MS = 20,
    JV_HEAD_POSE_AHEAD_MS = 60,
    JV_HEAD_POSE_STALE_MS = 250,
};

typedef struct {
    uint32_t sequence;
    float yaw, pitch;               /* deg */
    float yaw_rate, pitch_rate;     /* deg/s, same signs */
} jv_head_pose_t;

void jv_head_pose_encode(uint8_t out[JV_HEAD_POSE_BYTES], const jv_head_pose_t *p);
/* False for anything that is not a 16-byte packet of this format. */
bool jv_head_pose_decode(jv_head_pose_t *p, const uint8_t *data, size_t len);

/* The rates from a head-frame gyro sample (deg/s: x right, y forward, z up). */
void jv_head_pose_rates(const float gyro[3], float *yaw_rate, float *pitch_rate);

/* ---- the sender (left badge) ---- */
typedef struct {
    uint32_t sequence, next;
} jv_head_pose_tx_t;

void jv_head_pose_tx_init(jv_head_pose_tx_t *t, uint32_t now);
/* Every radio tick, with the newest sample (taken at `at`): true and `out` filled when one is due. */
bool jv_head_pose_tx(jv_head_pose_tx_t *t, uint32_t now, float yaw, float pitch, const float gyro[3], uint32_t at,
                     uint8_t out[JV_HEAD_POSE_BYTES]);

/* ---- the listener (turret) ---- */
typedef struct {
    bool have;
    jv_head_pose_t last;
    uint32_t at;                    /* when it arrived */
} jv_head_pose_rx_t;

void jv_head_pose_rx_init(jv_head_pose_rx_t *r);
/* Any ESP-NOW broadcast heard; returns true if it was a head pose. */
bool jv_head_pose_rx_packet(jv_head_pose_rx_t *r, const uint8_t *data, size_t len, uint32_t now);
/* The head's yaw and pitch now. True while fresh; false when stale or never heard (then the last
   pose heard, or 0 / 0). */
bool jv_head_pose_rx_get(const jv_head_pose_rx_t *r, uint32_t now, float *yaw, float *pitch);

#ifdef __cplusplus
}
#endif
