/*
 * Controller side of the visor receiver's radio protocol (the ESP32-C3 Super Mini that drives the
 * two visor servos, firmware in JonahXplorer/esp32c3supermini, `common/servo_radio`).
 * Every packet is 20 bytes, little-endian; the receiver answers each command with a STATE packet
 * carrying the same session and sequence. A = closed, B = open.
 *
 * Portable: no radio calls. The badge glue (main/visor.c) moves packets over ESP-NOW; the host
 * test moves them to a simulated receiver. Not thread-safe: one task owns a jv_visor_t.
 * SPDX-License-Identifier: Apache-2.0
 */
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define JV_SERVO_PROTOCOL 0x33565253u
#define JV_SERVO_BYTES 20

enum {
    JV_SERVO_QUERY = 1,
    JV_SERVO_SET_POSITION = 2,
    JV_SERVO_SET_SPEED = 3,
    JV_SERVO_SET_ANGLE = 4,
    JV_SERVO_STATE = 5,
    JV_SERVO_SET_LIGHT = 6,
};

enum { JV_SERVO_CLOSED = 0, JV_SERVO_OPEN = 1 };            /* receiver positions A and B */
enum { JV_LIGHT_UNKNOWN = 0, JV_LIGHT_OFF = 1, JV_LIGHT_ON = 2 };

typedef struct {
    uint32_t protocol, session, sequence;
    uint8_t type, position, speed, moving, angle_deg, angle_limit_deg, channel, light;
} jv_servo_msg_t;

void jv_servo_encode(uint8_t out[JV_SERVO_BYTES], const jv_servo_msg_t *m);
/* False for anything that is not a 20-byte packet of this protocol. */
bool jv_servo_decode(jv_servo_msg_t *m, const uint8_t *data, size_t len);

/* Servo speed, as the receiver takes it (SET_SPEED): microseconds of pulse change per 10 ms tick;
   90 degrees of travel is 1000 us, so it takes 10000 / speed ms. The receiver has one speed for
   both directions (and saves it, 0.75 s after a change), so the badge sets the speed for each
   direction just before it moves the visor, only when the receiver's differs.
   The stock receiver takes 10-50; built with firmware/visor-receiver/build.sh it takes 5-50. A
   receiver that refuses a speed below 10 gets 10 instead (and from then on), so the visor still
   moves, as slowly as that receiver allows. */
enum {
    JV_SERVO_SPEED_MIN = 5,
    JV_SERVO_SPEED_STOCK_MIN = 10,
    JV_SERVO_SPEED_MAX = 50,
    JV_VISOR_OPEN_SPEED = 12,     /* about 0.83 s to open */
    JV_VISOR_CLOSE_SPEED = 7,     /* about 1.4 s to close: gentle in front of the face */
};

enum {
    JV_VISOR_RETRY_MS = 180,      /* resend until the matching STATE arrives */
    JV_VISOR_COMMAND_MS = 5500,   /* the receiver may be scanning channels for us */
    JV_VISOR_POLL_MS = 500,       /* keeps the receiver on our channel (it holds 1 s per packet) */
    JV_VISOR_OFFLINE_MS = 5000,   /* no reply for this long: report the visor as gone */
};

typedef struct {
    bool online;
    uint8_t position;             /* target: JV_SERVO_CLOSED / JV_SERVO_OPEN */
    bool moving;
    uint8_t light;
} jv_visor_view_t;

typedef struct {
    uint32_t session, sequence;
    /* the command in flight */
    bool busy;
    uint32_t id;                  /* caller's id, handed back on completion */
    jv_servo_msg_t cmd;           /* the packet being sent: SET_SPEED first if needed, then SET_POSITION */
    uint8_t want_position;
    uint8_t open_speed, close_speed;   /* 0: leave the receiver's speed alone */
    uint8_t rx_speed;             /* the speed the receiver last reported (0 = not heard yet) */
    uint8_t speed_floor;          /* the slowest speed this receiver took (stock: 10) */
    uint32_t started, next_send;
    unsigned sends;
    /* what the receiver last said */
    jv_visor_view_t view;
    uint32_t last_reply, next_poll;
    uint32_t last_rx;             /* newest sequence answered: older replies are stale */
    bool heard;
} jv_visor_t;

typedef enum {
    JV_VISOR_NONE = 0,
    JV_VISOR_DONE,        /* the command `id` reached the receiver: target confirmed */
    JV_VISOR_FAILED,      /* the command `id` got no confirmation in time (or was replaced) */
} jv_visor_result_t;

typedef struct {
    jv_visor_result_t result;
    uint32_t id;
    const char *error;    /* static text for JV_VISOR_FAILED */
} jv_visor_event_t;

void jv_visor_init(jv_visor_t *v, uint32_t session, uint32_t now);

/* The servo speed for opening and for closing (JV_SERVO_SPEED_MIN..MAX; 0 = leave the receiver's
   own speed). Defaults: JV_VISOR_OPEN_SPEED, JV_VISOR_CLOSE_SPEED. Applies from the next request. */
void jv_visor_set_speeds(jv_visor_t *v, uint8_t open_speed, uint8_t close_speed);

/* Ask for a position. A command still in flight is replaced and reported FAILED in `replaced`. */
void jv_visor_request(jv_visor_t *v, uint32_t id, bool open, uint32_t now, jv_visor_event_t *replaced);

/* Call every ~10 ms. Returns true and fills `out` when a packet should go out now; fills `ev`
   when a command timed out. `out->channel` is left 0 for the radio glue to fill in. */
bool jv_visor_tick(jv_visor_t *v, uint32_t now, jv_servo_msg_t *out, jv_visor_event_t *ev);

/* A packet from the receiver. Returns true if the view changed; fills `ev` when it confirms the
   command in flight. */
bool jv_visor_receive(jv_visor_t *v, const jv_servo_msg_t *m, uint32_t now, jv_visor_event_t *ev);

/* The visor may be moving: a command in flight, or the receiver's servo pulse still travelling
   (what the visor status broadcast reports, jv_visor_status.h). */
bool jv_visor_in_motion(const jv_visor_t *v);
/* A full travel at the speed in use (or about to be), in ms: 10000 / speed. */
uint32_t jv_visor_travel_ms(const jv_visor_t *v);

/* "closed" / "open" / "closing" / "opening", or NULL while offline. */
const char *jv_visor_state_name(const jv_visor_view_t *view);

#ifdef __cplusplus
}
#endif
