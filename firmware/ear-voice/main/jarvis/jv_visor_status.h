/*
 * The visor status broadcast: the left ear badge tells the rest of the helmet (the turret) whether
 * the visor may be moving, so the turret's servos hold still meanwhile (the battery side reaches
 * about 2.1 A while the visor servos run; both at once would pass the 3 A limit).
 *
 * The badge is the only one that commands the visor receiver, so it knows when a move starts,
 * before any current flows. "Moving" here is the commanded motion: a command in flight, or the
 * receiver reporting that its servo pulse is still travelling. A blocked visor therefore counts
 * as moving (its servos stall at full current) until the receiver's pulse has arrived.
 *
 * Packet: a 14-byte ESP-NOW broadcast on the badge's Wi-Fi channel, little-endian:
 *   0  u32 magic "HVS1"     4  u32 boot (random, per start)     8  u32 sequence
 *   12 u8 flags (1 online, 2 open = target, 4 moving)
 *   13 u8 hold, in 10 ms: how long from now the visor may still move if nothing newer is heard
 * Sent at once on a change, every 100 ms while moving, every second otherwise.
 *
 * The listener (the turret) treats the visor as moving while the newest packet says so and its
 * hold has not run out; a packet that says "not moving" ends it at once. Never heard, or the
 * badge gone: not moving (no one else can start the visor).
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

#define JV_VISOR_STATUS_MAGIC 0x31535648u      /* "HVS1" */
#define JV_VISOR_STATUS_BYTES 14

enum {
    JV_VISOR_STATUS_ONLINE = 1,
    JV_VISOR_STATUS_OPEN = 2,
    JV_VISOR_STATUS_MOVING = 4,
};

enum {
    JV_VISOR_STATUS_MOVING_MS = 100,           /* resend period while moving */
    JV_VISOR_STATUS_IDLE_MS = 1000,            /* heartbeat otherwise */
    JV_VISOR_STATUS_MARGIN_MS = 300,           /* added to the travel time left */
    JV_VISOR_STATUS_MIN_HOLD_MS = 400,         /* at least: covers a few lost packets */
};

typedef struct {
    uint32_t boot, sequence;
    uint8_t flags;
    uint16_t hold_ms;
} jv_visor_status_t;

void jv_visor_status_encode(uint8_t out[JV_VISOR_STATUS_BYTES], const jv_visor_status_t *s);
/* False for anything that is not a 14-byte packet of this format. */
bool jv_visor_status_decode(jv_visor_status_t *s, const uint8_t *data, size_t len);

/* ---- the sender (left badge) ---- */
typedef struct {
    uint32_t boot, sequence;
    uint8_t flags;
    bool sent;
    uint32_t sent_ms;
    uint32_t moving_since;
} jv_visor_status_tx_t;

void jv_visor_status_tx_init(jv_visor_status_tx_t *t, uint32_t boot);

/* Every ~10 ms. travel_ms: a full travel at the speed in use (10000 / speed). Returns true and
   fills `out` when a packet should be broadcast now. */
bool jv_visor_status_tx_tick(jv_visor_status_tx_t *t, uint32_t now, bool online, bool open, bool moving,
                             uint32_t travel_ms, uint8_t out[JV_VISOR_STATUS_BYTES]);

/* ---- the listener (turret) ---- */
typedef struct {
    bool heard;
    uint32_t boot, sequence;
    uint8_t flags;
    uint32_t heard_ms, until;
} jv_visor_status_rx_t;

void jv_visor_status_rx_init(jv_visor_status_rx_t *r);

/* A broadcast that arrived. Returns true if it was a newer visor status. */
bool jv_visor_status_rx_packet(jv_visor_status_rx_t *r, const uint8_t *data, size_t len, uint32_t now);

/* The interlock: the visor may be moving now. */
bool jv_visor_status_rx_moving(const jv_visor_status_rx_t *r, uint32_t now);

#ifdef __cplusplus
}
#endif
