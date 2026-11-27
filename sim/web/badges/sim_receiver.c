/*
 * The visor's ESP32-C3 receiver (esp32c3supermini `esp32c3/main/main.c`) for the web simulator:
 * same packet and rules as the host test's fake_receiver.c, plus what the page shows.
 *   - Powered off: silent. Powered on: it scans channels 1-13 (1 s each) until it hears its
 *     controller on the channel it is listening to, then stays there while packets keep coming.
 *   - A command runs when its session is new or its sequence is higher than the last one run;
 *     every command or query gets a STATE reply with its session and sequence.
 *   - SET_SPEED sets the servo speed (5-50 us of pulse per 10 ms, as built by
 *     firmware/visor-receiver/build.sh; 25 at start; kept while
 *     unpowered, as the receiver saves it); the servos travel between A (closed) and B (open,
 *     90 degrees = 1000 us) in 10000 / speed ms. The page reads the travel to turn the 3D visor.
 * SPDX-License-Identifier: Apache-2.0
 */
#include "sim_receiver.h"

#include <string.h>

#define HOLD_MS 1000

static struct {
    bool powered;
    uint8_t channel;
    uint32_t heard_at, hop_at;
    bool heard;
    uint32_t last_session, last_sequence;
    uint8_t target, speed;
    float travel;                 /* the commanded servo position: 0 = A (closed) .. 1 = B (open) */
    float physical;               /* where the visor really is (differs only while it is blocked) */
    bool blocked;
    uint32_t moved_ms;
    unsigned executed;
} rx = {.channel = 1, .speed = 25};

void sim_receiver_power(bool on, uint32_t now)
{
    if (on == rx.powered) return;
    rx.powered = on;
    rx.heard = false;
    rx.hop_at = now;
    rx.last_session = 0;
    rx.last_sequence = 0;
    rx.channel = (uint8_t)(1 + (now / 7) % 13);      /* wherever its scan happens to be */
    /* The servos hold their position without power; the target is whatever they are nearest. */
    rx.target = rx.travel > 0.5f ? 1 : 0;
}

/* Something blocks the visor: it stops where it is. The receiver cannot tell (it drives the
   servo pulse open loop, with no position or current sensing), so it still reports the move done. */
void sim_receiver_block(bool on) { rx.blocked = on; }

bool sim_receiver_powered(void) { return rx.powered; }
uint8_t sim_receiver_channel(void) { return rx.channel; }
float sim_receiver_travel(void) { return rx.physical; }

bool sim_receiver_moving(void)
{
    return rx.powered && rx.travel != (float)rx.target;
}

void sim_receiver_tick(uint32_t now)
{
    if (!rx.powered) return;
    if (rx.heard && now - rx.heard_at > HOLD_MS) rx.heard = false;
    if (!rx.heard && now - rx.hop_at >= HOLD_MS) {
        rx.hop_at = now;
        rx.channel = rx.channel % 13 + 1;
    }
    uint32_t dt = now - rx.moved_ms;
    rx.moved_ms = now;
    if (dt > 100) dt = 100;
    float step = (float)dt * rx.speed / 10000.0f, goal = rx.target;
    if (rx.travel < goal) rx.travel = rx.travel + step > goal ? goal : rx.travel + step;
    if (rx.travel > goal) rx.travel = rx.travel - step < goal ? goal : rx.travel - step;
    if (!rx.blocked) rx.physical = rx.travel;
}

bool sim_receiver_handle(const uint8_t *in, size_t len, uint8_t channel, uint32_t now, uint8_t out[JV_SERVO_BYTES])
{
    jv_servo_msg_t m;
    if (!rx.powered || channel != rx.channel || !jv_servo_decode(&m, in, len) || m.channel != rx.channel) return false;
    rx.heard = true;
    rx.heard_at = now;
    if (m.type < JV_SERVO_QUERY || (m.type > JV_SERVO_SET_ANGLE && m.type != JV_SERVO_SET_LIGHT)) return false;
    bool fresh = m.session != rx.last_session || m.sequence > rx.last_sequence;
    if (fresh && m.type == JV_SERVO_SET_POSITION && m.position <= 1) {
        rx.target = m.position;
        rx.last_session = m.session;
        rx.last_sequence = m.sequence;
        rx.executed++;
    } else if (fresh && m.type == JV_SERVO_SET_SPEED && m.speed >= 5 && m.speed <= 50) {
        rx.speed = m.speed;
        rx.last_session = m.session;
        rx.last_sequence = m.sequence;
    }
    bool moving = sim_receiver_moving();
    jv_servo_msg_t r = {.session = m.session, .sequence = m.sequence, .type = JV_SERVO_STATE,
                        .position = rx.target, .speed = rx.speed, .moving = moving, .angle_deg = 90,
                        .angle_limit_deg = 145, .channel = rx.channel,
                        .light = !moving && rx.target == 0 ? JV_LIGHT_ON : JV_LIGHT_OFF};
    jv_servo_encode(out, &r);
    return true;
}
