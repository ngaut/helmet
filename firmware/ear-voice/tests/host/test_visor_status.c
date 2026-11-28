/*
 * Host tests for the visor status broadcast (jv_visor_status.c) with the real controller
 * (jv_visor.c) and the receiver model of the web simulator (sim/web/badges/sim_receiver.c):
 * the interlock starts with the command, lasts while the receiver's servo pulse travels (also
 * when the visor is blocked), survives lost packets for the travel time, and ends when the
 * badge is gone.   bash tests/host/run_visor_status.sh
 * SPDX-License-Identifier: Apache-2.0
 */
#include <stdio.h>
#include <string.h>

#include "jv_visor.h"
#include "jv_visor_status.h"
#include "sim_receiver.h"

static int fails, checks;
#define CHECK(c, ...)                                         \
    do {                                                      \
        checks++;                                             \
        if (!(c)) {                                           \
            fails++;                                          \
            printf("FAIL %s:%d  ", __FILE__, __LINE__);       \
            printf(__VA_ARGS__);                              \
            printf("\n");                                     \
        }                                                     \
    } while (0)

#define CH 6
static uint32_t now = 1000;
static jv_visor_t vis;
static jv_visor_status_tx_t tx;
static jv_visor_status_rx_t rx;
static bool drop_status, badge_off;
static unsigned status_sent;

/* One 10 ms step of the badge's radio task, the receiver and the turret's listener. */
static void step(void)
{
    now += 10;
    sim_receiver_tick(now);
    if (badge_off) return;
    jv_servo_msg_t out;
    if (jv_visor_tick(&vis, now, &out, NULL)) {
        out.channel = CH;
        uint8_t pkt[JV_SERVO_BYTES], reply[JV_SERVO_BYTES];
        jv_servo_encode(pkt, &out);
        jv_servo_msg_t m;
        if (sim_receiver_handle(pkt, sizeof pkt, CH, now, reply) && jv_servo_decode(&m, reply, sizeof reply)) {
            jv_visor_receive(&vis, &m, now, NULL);
        }
    }
    uint8_t st[JV_VISOR_STATUS_BYTES];
    if (jv_visor_status_tx_tick(&tx, now, vis.view.online, vis.view.position == JV_SERVO_OPEN,
                                jv_visor_in_motion(&vis), jv_visor_travel_ms(&vis), st)) {
        status_sent++;
        if (!drop_status) jv_visor_status_rx_packet(&rx, st, sizeof st, now);
    }
}

static void run(uint32_t ms)
{
    for (uint32_t end = now + ms; now < end;) step();
}

/* Opens or closes; returns how long the turret's interlock lasted, and the receiver's travel time. */
static uint32_t move(bool open, uint32_t *travel)
{
    uint32_t t0 = now, moving_end = 0, interlock_end = 0;
    jv_visor_request(&vis, 1, open, now, NULL);
    step();
    CHECK(jv_visor_status_rx_moving(&rx, now), "the interlock starts with the command (%u ms)", (unsigned)(now - t0));
    for (int i = 0; i < 600; i++) {
        step();
        if (sim_receiver_moving()) moving_end = now;
        if (jv_visor_status_rx_moving(&rx, now)) interlock_end = now;
    }
    *travel = moving_end - t0;
    return interlock_end - t0;
}

int main(void)
{
    /* the packet */
    uint8_t b[JV_VISOR_STATUS_BYTES];
    jv_visor_status_t s = {.boot = 7, .sequence = 9, .flags = JV_VISOR_STATUS_MOVING | 1, .hold_ms = 1230}, d;
    jv_visor_status_encode(b, &s);
    CHECK(jv_visor_status_decode(&d, b, sizeof b) && d.boot == 7 && d.sequence == 9 && d.flags == s.flags &&
              d.hold_ms == 1230, "round trip");
    CHECK(!jv_visor_status_decode(&d, b, 16), "a 16-byte lighting frame is not a status");
    b[0] ^= 1;
    CHECK(!jv_visor_status_decode(&d, b, sizeof b), "wrong magic");

    /* the receiver found on the badge's channel */
    sim_receiver_power(true, now);
    jv_visor_init(&vis, 0x1234, now);
    jv_visor_set_speeds(&vis, JV_VISOR_OPEN_SPEED, JV_VISOR_CLOSE_SPEED);
    jv_visor_status_tx_init(&tx, 42);
    jv_visor_status_rx_init(&rx);
    run(15000);
    CHECK(vis.view.online && !jv_visor_status_rx_moving(&rx, now), "receiver online, visor still");
    unsigned before = status_sent;
    run(5000);
    CHECK(status_sent - before >= 4 && status_sent - before <= 6, "idle: a heartbeat a second (%u in 5 s)",
          status_sent - before);

    uint32_t travel, held = move(true, &travel);
    CHECK(travel >= 800 && travel <= 900, "opens in ~0.83 s (%u)", (unsigned)travel);
    CHECK(held >= travel && held <= travel + 450, "the interlock covers the opening and ends soon after (%u vs %u)",
          (unsigned)held, (unsigned)travel);
    held = move(false, &travel);
    CHECK(travel >= 1400 && travel <= 1500, "closes in ~1.43 s (%u)", (unsigned)travel);
    CHECK(held >= travel && held <= travel + 450, "and while closing (%u vs %u)", (unsigned)held, (unsigned)travel);

    /* blocked: the visor stays where it is, its servos stall; the commanded motion still counts */
    sim_receiver_block(true);
    held = move(true, &travel);
    CHECK(sim_receiver_travel() < 0.01f, "the blocked visor did not move");
    CHECK(held >= travel && travel >= 800, "blocked visor: the interlock lasts for the pulse's travel (%u vs %u)",
          (unsigned)held, (unsigned)travel);
    sim_receiver_block(false);
    run(500);
    move(false, &travel);

    /* every status packet lost after the first: the interlock holds for the travel time, then ends */
    uint32_t t0 = now, end = 0;
    jv_visor_request(&vis, 2, true, now, NULL);
    step();
    drop_status = true;
    for (int i = 0; i < 400; i++) {
        step();
        if (jv_visor_status_rx_moving(&rx, now)) end = now;
    }
    drop_status = false;
    CHECK(end - t0 >= 830 && end - t0 <= 2100, "packets lost: held from the first packet's travel bound (%u ms)",
          (unsigned)(end - t0));
    run(2000);

    /* the badge goes off in the middle of a move: the turret is released when the hold runs out */
    t0 = now;
    jv_visor_request(&vis, 3, false, now, NULL);
    run(200);
    badge_off = true;
    end = 0;
    for (int i = 0; i < 400; i++) {
        step();
        if (jv_visor_status_rx_moving(&rx, now)) end = now;
    }
    CHECK(end && end - t0 <= 2300 + 300, "badge gone mid-move: released after at most the hold (%u ms)",
          (unsigned)(end - t0));
    badge_off = false;
    run(3000);

    /* a restarted badge (new boot, sequence from 1) is heard; a stale packet is not */
    jv_visor_status_tx_t t2;
    jv_visor_status_tx_init(&t2, 43);
    uint8_t p1[JV_VISOR_STATUS_BYTES], p2[JV_VISOR_STATUS_BYTES];
    jv_visor_status_tx_tick(&t2, now, true, false, true, 1430, p1);
    CHECK(jv_visor_status_rx_packet(&rx, p1, sizeof p1, now) && jv_visor_status_rx_moving(&rx, now),
          "a restarted badge is heard");
    jv_visor_status_tx_tick(&t2, now + 100, true, false, false, 1430, p2);
    CHECK(jv_visor_status_rx_packet(&rx, p2, sizeof p2, now + 100) && !jv_visor_status_rx_moving(&rx, now + 100),
          "\"not moving\" ends the interlock at once");
    CHECK(!jv_visor_status_rx_packet(&rx, p1, sizeof p1, now + 110) && !jv_visor_status_rx_moving(&rx, now + 110),
          "an older packet arriving late is ignored");

    printf("%d/%d visor status checks ok\n", checks - fails, checks);
    return fails != 0;
}
