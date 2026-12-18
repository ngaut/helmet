/*
 * The helmet controller's visor drive (ESP32-C5 in the electronics pod; takes over from the ESP32-C3
 * visor receiver). It speaks the receiver's ESP-NOW protocol
 * (ear-voice/main/jarvis/jv_visor.h: 20-byte packets, STATE replies with the same session and
 * sequence), so the left badge drives it unchanged; it drives the two STS3032 visor servos on one
 * Feetech serial bus and reads them back.
 *
 *   - Commands: a command runs when its session is new or its sequence is higher than the last one
 *     run; every command or query gets a STATE reply. SET_POSITION: 0 closed, 1 open. SET_SPEED:
 *     the receiver's unit (5-50: a full travel takes 10000 / speed ms), kept across restarts by the
 *     caller (visor_ctl_speed_dirty()).
 *   - Channel: until it hears its controller it listens on channels 1-13 in turn, 1 s each; while
 *     packets keep coming (the badge polls every 0.5 s) it stays.
 *   - Moving: from the command until both servos report they have arrived. With no read-back
 *     (a bus fault) it goes by the travel time, as the receiver did.
 *   - Blocked: a servo whose load stays above VISOR_CTL_BLOCK_LOAD for VISOR_CTL_BLOCK_MS while
 *     it moves (something in the way: a finger, the face) stops the move. Closing, the visor goes
 *     back open (gently, never pressing on); opening, it stops where it is. The STATE then reports
 *     where it is going (open), so the badge sees the visor as open.
 *   - Battery: below VISOR_CTL_LOW_MV the servos do not start a move (the cell would brown out
 *     with both stalled); the STATE keeps the old target, so the badge's command times out.
 *   - Light: on while closed and still (the receiver's light output, for the side lighting).
 * Portable: no ESP-IDF; the glue (main/main.c) moves packets and bus bytes. One task owns it.
 * SPDX-License-Identifier: Apache-2.0
 */
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "jv_visor.h"

#ifdef __cplusplus
extern "C" {
#endif

enum {
    VISOR_CTL_HOLD_MS = 1000,       /* per channel while scanning; how long one packet holds it */
    VISOR_CTL_BLOCK_LOAD = 550,     /* STS load, 0.1 % of full torque (the visor needs ~13 %) */
    VISOR_CTL_BLOCK_MS = 150,
    VISOR_CTL_ARRIVE_STEPS = 12,    /* "arrived": within 1 deg of the goal (0.088 deg a step) */
    VISOR_CTL_LOW_MV = 3400,
    VISOR_CTL_SPEED_MIN = 5,
    VISOR_CTL_SPEED_MAX = 50,
    VISOR_CTL_SPEED_DEFAULT = 25,
    VISOR_CTL_MAX_STEPS_S = 3400,   /* the STS3032's top speed (50 rpm, 0.2 s / 60 deg of servo) */
    VISOR_CTL_REOPEN_SPEED = 8,     /* backing off a blocked close: slow */
};

typedef struct {
    bool ok;                        /* false: no answer from this servo */
    uint16_t pos;                   /* steps, 0-4095 */
    bool moving;
    int16_t load;                   /* 0.1 % of full torque, sign = direction */
} visor_servo_reading_t;

typedef struct {
    /* Servo positions (steps) for closed and open, per side (0 left, 1 right): the two servos
       turn opposite ways. */
    uint16_t closed[2], open[2];
    uint8_t speed;                  /* saved speed (0: VISOR_CTL_SPEED_DEFAULT) */
    /* Write a goal to one servo: position (steps) and speed (steps/s). */
    void (*servo_goal)(int side, uint16_t pos, uint16_t steps_s, void *user);
    void *user;
} visor_ctl_config_t;

typedef struct {
    visor_ctl_config_t cfg;
    /* the protocol */
    uint32_t last_session, last_sequence;
    bool heard;
    uint32_t heard_at, hop_at;
    uint8_t channel;
    /* the drive */
    uint8_t target;                 /* 0 closed, 1 open: what the STATE reports */
    uint8_t speed;
    bool speed_dirty;
    uint32_t speed_changed;
    float travel;                   /* 0 closed .. 1 open: read back, or estimated without it */
    bool known;                     /* read back at least once (the target starts from there) */
    float goal;                     /* where the servos are going (0..1) */
    bool moving;
    uint32_t last_tick;
    uint32_t loaded_since;          /* load above the limit since (0: not) */
    bool loaded;
    unsigned executed, blocked;
    uint16_t battery_mv;
} visor_ctl_t;

void visor_ctl_init(visor_ctl_t *v, const visor_ctl_config_t *cfg, uint32_t now);

/* The channel to listen on now (1-13). */
uint8_t visor_ctl_channel(visor_ctl_t *v, uint32_t now);

/* A packet from an allowed controller heard on `channel`: true and `out` filled with the reply. */
bool visor_ctl_packet(visor_ctl_t *v, const uint8_t *in, size_t len, uint8_t channel, uint32_t now,
                      uint8_t out[JV_SERVO_BYTES]);

/* Every ~10 ms with the servos' read-back (both NULL-safe: r may be NULL for no read-back) and the
   battery (mV; 0 = not measured). */
void visor_ctl_tick(visor_ctl_t *v, uint32_t now, const visor_servo_reading_t r[2], uint16_t battery_mv);

/* True once, 0.75 s after the speed changed: the caller saves v->speed (NVS). */
bool visor_ctl_speed_dirty(visor_ctl_t *v, uint32_t now);

/* Where the visor is (0 closed .. 1 open) and whether it is moving. */
float visor_ctl_travel(const visor_ctl_t *v);
bool visor_ctl_moving(const visor_ctl_t *v);

#ifdef __cplusplus
}
#endif
