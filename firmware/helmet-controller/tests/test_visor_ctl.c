/*
 * Host tests for the helmet controller's visor drive (core/visor_ctl.c) with the left badge's real
 * visor client (ear-voice/main/jarvis/jv_visor.c) on the other end, two simulated STS3032 servos
 * (they follow their goal at the speed written, report load when something is in the way) and the
 * bus packets (core/sts_bus.c).   bash tests/run.sh
 * SPDX-License-Identifier: Apache-2.0
 */
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "jv_visor.h"
#include "sts_bus.h"
#include "visor_ctl.h"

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

/* ---- two servos, mirrored: left closed 1000 -> open 4000, right closed 3000 -> open 0. The visor
   is one rigid part: something in the way limits its travel (0 closed .. 1 open) on both sides. ---- */
static const float CLOSED[2] = {1000, 3000}, OPEN[2] = {4000, 0};
static struct {
    float pos, goal, sps;
    bool dead;
} sv[2] = {{1000, 1000, 0, false}, {3000, 3000, 0, false}};
static float lo = 0, hi = 1;          /* where something stops the visor */
static unsigned goals_written;

static void servo_goal(int side, uint16_t pos, uint16_t sps, void *user)
{
    (void)user;
    sv[side].goal = pos;
    sv[side].sps = sps;
    goals_written++;
}

static float tr(int s, float pos) { return (pos - CLOSED[s]) / (OPEN[s] - CLOSED[s]); }
static float at(int s, float t) { return CLOSED[s] + (OPEN[s] - CLOSED[s]) * t; }

static void servos_step(visor_servo_reading_t r[2])
{
    for (int s = 0; s < 2; s++) {
        float d = sv[s].goal - sv[s].pos, step = sv[s].sps * 0.01f;
        sv[s].pos = fabsf(d) <= step ? sv[s].goal : sv[s].pos + (d > 0 ? step : -step);
        bool pushing = false;
        if (tr(s, sv[s].pos) < lo) {
            sv[s].pos = at(s, lo);
            pushing = tr(s, sv[s].goal) < lo;
        } else if (tr(s, sv[s].pos) > hi) {
            sv[s].pos = at(s, hi);
            pushing = tr(s, sv[s].goal) > hi;
        }
        r[s] = (visor_servo_reading_t){.ok = !sv[s].dead, .pos = (uint16_t)lroundf(sv[s].pos),
                                       .moving = sv[s].pos != sv[s].goal && !pushing, .load = pushing ? 900 : 130};
    }
}

static visor_ctl_t ctl;
static jv_visor_t vis;
static bool readback = true;
static uint16_t battery = 3900;

static void step(void)
{
    now += 10;
    visor_servo_reading_t r[2];
    servos_step(r);
    visor_ctl_tick(&ctl, now, readback ? r : NULL, battery);
    jv_servo_msg_t out;
    if (jv_visor_tick(&vis, now, &out, NULL)) {
        out.channel = CH;
        uint8_t pkt[JV_SERVO_BYTES], reply[JV_SERVO_BYTES];
        jv_servo_encode(pkt, &out);
        jv_servo_msg_t m;
        if (visor_ctl_packet(&ctl, pkt, sizeof pkt, visor_ctl_channel(&ctl, now) == CH ? CH : 0, now, reply) &&
            jv_servo_decode(&m, reply, sizeof reply)) {
            jv_visor_receive(&vis, &m, now, NULL);
        }
    }
}

static void run(uint32_t ms)
{
    for (uint32_t end = now + ms; now < end;) step();
}

/* Run until the servos have arrived (returns how long that took), then until the badge has seen it. */
static uint32_t settle(void)
{
    uint32_t t0 = now, took = 0;
    for (int i = 0; i < 1000 && (visor_ctl_moving(&ctl) || jv_visor_in_motion(&vis)); i++) {
        step();
        if (visor_ctl_moving(&ctl)) took = now - t0;
    }
    return took;
}

int main(void)
{
    /* ---- the bus packets ---- */
    uint8_t p[STS_PACKET_MAX];
    size_t n = sts_write_goal(p, 1, 2048, 1000);
    static const uint8_t want[] = {0xFF, 0xFF, 1, 9, 3, 42, 0x00, 0x08, 0, 0, 0xE8, 0x03, 0};
    unsigned sum = 0;
    for (int i = 2; i < 12; i++) sum += want[i];
    CHECK(n == 13 && memcmp(p, want, 12) == 0 && p[12] == (uint8_t)~sum, "goal packet: id 1, 2048, 1000 steps/s");
    n = sts_read_present(p, 2);
    CHECK(n == 8 && p[4] == STS_READ && p[5] == 56 && p[6] == 11, "read 11 bytes from 56");
    uint8_t st[32] = {0xFF, 0xFF, 2, 13, 0, 0x34, 0x12, 0, 0, 0x2C, 0x05, 74, 30, 0, 0, 1, 0};
    /* (an echo of the request first, as the half-duplex line gives it back) */
    uint8_t line[48];
    memcpy(line, p, n);
    unsigned s2 = 0;
    for (int i = 2; i < 16; i++) s2 += st[i];
    st[16] = (uint8_t)~s2;
    memcpy(line + n, st, 17);
    uint8_t got[STS_PRESENT_LEN];
    CHECK(sts_parse_status(line, n + 17, 2, got, sizeof got), "status found after the echo");
    visor_servo_reading_t rd = sts_reading(got);
    CHECK(rd.ok && rd.pos == 0x1234 && rd.load == -300 && rd.moving, "reading: pos 0x1234, load -30.0 %%, moving");
    line[n + 9] ^= 1;
    CHECK(!sts_parse_status(line, n + 17, 2, got, sizeof got), "a bad checksum is refused");

    /* ---- the controller and the badge ---- */
    visor_ctl_config_t cfg = {.closed = {1000, 3000}, .open = {4000, 0}, .servo_goal = servo_goal};
    visor_ctl_init(&ctl, &cfg, now);
    jv_visor_init(&vis, 0x77, now);
    jv_visor_set_speeds(&vis, JV_VISOR_OPEN_SPEED, JV_VISOR_CLOSE_SPEED);
    run(20000);
    CHECK(vis.view.online && ctl.channel == CH, "it finds the badge's channel while scanning (channel %u)", ctl.channel);
    CHECK(vis.view.position == JV_SERVO_CLOSED && !vis.view.moving && vis.view.light == JV_LIGHT_ON,
          "reported closed and still, light on");

    jv_visor_request(&vis, 1, true, now, NULL);
    step();
    uint32_t took = settle();
    CHECK(fabsf(sv[0].pos - 4000) < 1 && fabsf(sv[1].pos - 0) < 1, "both servos open (%.0f, %.0f)", sv[0].pos, sv[1].pos);
    CHECK(took > 800 && took < 1000, "opened at the badge's open speed (12: 0.83 s; the servo tops out at 0.88 s): %u ms",
          (unsigned)took);
    CHECK(vis.view.position == JV_SERVO_OPEN && !vis.view.moving && vis.view.light == JV_LIGHT_OFF, "the badge sees it open");
    CHECK(fabsf(visor_ctl_travel(&ctl) - 1) < 0.01f, "travel 1");

    jv_visor_request(&vis, 2, false, now, NULL);
    step();
    took = settle();
    CHECK(fabsf(sv[0].pos - 1000) < 1 && fabsf(sv[1].pos - 3000) < 1 && took > 1350 && took < 1550,
          "closed at the close speed (7: 1.43 s): %u ms", (unsigned)took);
    for (int i = 0; i < 100 && !visor_ctl_speed_dirty(&ctl, now); i++) step();
    CHECK(ctl.speed == JV_VISOR_CLOSE_SPEED, "the speed to save: %u", ctl.speed);

    /* something in the way while closing: it stops pressing and goes back open */
    jv_visor_request(&vis, 3, true, now, NULL);
    step();
    settle();
    lo = 0.5f;
    unsigned blocked = ctl.blocked;
    jv_visor_request(&vis, 4, false, now, NULL);
    step();
    run(3000);
    CHECK(ctl.blocked == blocked + 1, "the blocked close is noticed");
    CHECK(fabsf(sv[0].pos - 4000) < 1 && fabsf(sv[1].pos - 0) < 1, "and the visor goes back open (%.0f, %.0f)", sv[0].pos, sv[1].pos);
    run(1000);
    CHECK(vis.view.position == JV_SERVO_OPEN && !vis.view.moving, "the badge sees it open again");
    lo = 0;

    /* blocked while opening: it stops where it is */
    jv_visor_request(&vis, 5, false, now, NULL);
    step();
    settle();
    hi = 0.5f;
    jv_visor_request(&vis, 6, true, now, NULL);
    step();
    run(3000);
    CHECK(!visor_ctl_moving(&ctl) && fabsf(sv[1].pos - 1500) < 1 && fabsf(visor_ctl_travel(&ctl) - 0.5f) < 0.01f,
          "a blocked open stops where it is (travel %.2f)", visor_ctl_travel(&ctl));
    hi = 1;
    jv_visor_request(&vis, 7, false, now, NULL);
    step();
    settle();

    /* no read-back (bus fault): by the travel time, as the receiver did */
    readback = false;
    jv_visor_request(&vis, 8, true, now, NULL);
    step();
    took = settle();
    CHECK(took > 780 && took < 900 && fabsf(visor_ctl_travel(&ctl) - 1) < 0.01f, "without read-back: %u ms", (unsigned)took);
    readback = true;
    jv_visor_request(&vis, 9, false, now, NULL);
    step();
    settle();

    /* low battery: no move started, the badge's command times out */
    battery = 3300;
    unsigned before = goals_written;
    jv_visor_event_t ev = {0};
    jv_visor_request(&vis, 10, true, now, NULL);
    for (int i = 0; i < 700 && ev.result == JV_VISOR_NONE; i++) {
        now += 10;
        visor_servo_reading_t r[2];
        servos_step(r);
        visor_ctl_tick(&ctl, now, r, battery);
        jv_servo_msg_t out;
        if (jv_visor_tick(&vis, now, &out, &ev)) {
            out.channel = CH;
            uint8_t pkt[JV_SERVO_BYTES], reply[JV_SERVO_BYTES];
            jv_servo_encode(pkt, &out);
            jv_servo_msg_t m;
            if (visor_ctl_packet(&ctl, pkt, sizeof pkt, CH, now, reply) && jv_servo_decode(&m, reply, sizeof reply)) {
                jv_visor_receive(&vis, &m, now, ev.result == JV_VISOR_NONE ? &ev : NULL);
            }
        }
    }
    CHECK(goals_written == before && ev.result == JV_VISOR_FAILED && ev.id == 10, "low battery: no move, the command fails");
    battery = 3900;

    /* a restart with the visor open: it starts from where it is */
    visor_ctl_t c2;
    visor_ctl_init(&c2, &cfg, now);
    visor_servo_reading_t ro[2] = {{.ok = true, .pos = 4000}, {.ok = true, .pos = 0}};
    visor_ctl_tick(&c2, now + 10, ro, 3900);
    CHECK(c2.target == JV_SERVO_OPEN && !visor_ctl_moving(&c2) && fabsf(visor_ctl_travel(&c2) - 1) < 0.01f,
          "restarted open: reported open, nothing moves");

    /* the badge gone: it scans again */
    uint8_t c0 = ctl.channel;
    for (int i = 0; i < 300; i++) {
        now += 10;
        visor_ctl_tick(&ctl, now, NULL, battery);
    }
    CHECK(ctl.channel != c0, "nothing heard: back to scanning");
    uint8_t junk[JV_SERVO_BYTES] = {0}, reply[JV_SERVO_BYTES];
    CHECK(!visor_ctl_packet(&ctl, junk, sizeof junk, ctl.channel, now, reply), "not a servo packet: no reply");

    printf("%d/%d helmet controller checks ok\n", checks - fails, checks);
    return fails != 0;
}
