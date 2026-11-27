/*
 * A stand-in for the visor's ESP32-C3 receiver (esp32c3supermini `esp32c3/main/main.c`) in the
 * host test: same packet, same rules. A command executes when its session is new or its sequence
 * is higher than the last executed one; every command gets a STATE reply with its session and
 * sequence; packets announcing another channel are dropped; SET_SPEED sets the servo speed
 * (10-50 us per 10 ms, 25 at start), and a move takes 10000 / speed ms.
 *   JV_FAKE_VISOR=1        answering receiver
 *   JV_FAKE_VISOR=late     answers only 2 s after the first packet (still scanning channels)
 *   JV_FAKE_VISOR=dead     never answers
 *   JV_FAKE_VISOR=vanish   answers for 1.5 s after the first packet, then goes silent (power cut)
 *   JV_FAKE_VISOR=slow     answers queries, but a new position command only 4 s after it arrives
 *   JV_FAKE_VISOR=stock    answering, but takes speeds 10-50 only (the receiver as it ships;
 *                          built with firmware/visor-receiver/build.sh it takes 5-50)
 * SPDX-License-Identifier: Apache-2.0
 */
#include "fake_receiver.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "jv_port.h"

#define CHANNEL 6

static struct {
    int mode;                 /* 0 off, 1 answering, 2 late, 3 dead, 4 vanish, 5 slow, 6 stock */
    uint32_t cmd_seq, cmd_at;    /* slow: the position command being held back */
    uint32_t first_at;
    bool seen;
    uint32_t last_session, last_sequence;
    uint8_t target, light, speed;
    uint32_t moved_at;
    unsigned executed;
} rx = {.light = 2, .speed = 25};

void fake_receiver_init(void)
{
    const char *m = getenv("JV_FAKE_VISOR");
    rx.mode = !m ? 0 : strcmp(m, "late") == 0 ? 2 : strcmp(m, "dead") == 0 ? 3 : strcmp(m, "vanish") == 0 ? 4 : strcmp(m, "slow") == 0 ? 5 : strcmp(m, "stock") == 0 ? 6 : 1;
}

bool fake_receiver_present(void)
{
    return rx.mode != 0;
}

uint8_t fake_receiver_channel(void)
{
    return CHANNEL;
}

bool fake_receiver_handle(const uint8_t *in, size_t len, uint8_t out[JV_SERVO_BYTES])
{
    uint32_t now = jv_now_ms();
    jv_servo_msg_t m;
    if (!rx.mode || !jv_servo_decode(&m, in, len) || m.channel != CHANNEL) return false;
    if (!rx.seen) {
        rx.seen = true;
        rx.first_at = now;
    }
    if (rx.mode == 3 || (rx.mode == 2 && now - rx.first_at < 2000) || (rx.mode == 4 && now - rx.first_at > 1500)) {
        return false;
    }
    if (m.type < JV_SERVO_QUERY || (m.type > JV_SERVO_SET_ANGLE && m.type != JV_SERVO_SET_LIGHT)) return false;
    if (rx.mode == 5 && m.type == JV_SERVO_SET_POSITION) {
        if (m.sequence != rx.cmd_seq) {
            rx.cmd_seq = m.sequence;
            rx.cmd_at = now;
        }
        if (now - rx.cmd_at < 4000) return false;
    }
    bool fresh = m.session != rx.last_session || m.sequence > rx.last_sequence;
    if (fresh && m.type == JV_SERVO_SET_POSITION && m.position <= 1) {
        if (m.position != rx.target) rx.moved_at = now;
        rx.target = m.position;
        rx.last_session = m.session;
        rx.last_sequence = m.sequence;
        rx.executed++;
        printf("RECEIVER %s\n", m.position ? "open" : "close");
        fflush(stdout);
    }
    if (fresh && m.type == JV_SERVO_SET_SPEED && m.speed >= (rx.mode == 6 ? 10 : 5) && m.speed <= 50) {
        rx.speed = m.speed;
        rx.last_session = m.session;
        rx.last_sequence = m.sequence;
        printf("RECEIVER speed %u\n", (unsigned)m.speed);
        fflush(stdout);
    }
    bool moving = rx.moved_at && now - rx.moved_at < 10000u / rx.speed;
    rx.light = !moving && rx.target == 0 ? 2 : 1;
    jv_servo_msg_t r = {.session = m.session, .sequence = m.sequence, .type = JV_SERVO_STATE,
                        .position = rx.target, .speed = rx.speed, .moving = moving, .angle_deg = 90,
                        .angle_limit_deg = 145, .channel = CHANNEL, .light = rx.light};
    jv_servo_encode(out, &r);
    return true;
}
