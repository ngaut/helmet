/* Host tests for the turret power switch (core/turret_pwr.c). SPDX-License-Identifier: Apache-2.0 */
#include <stdio.h>
#include <stdlib.h>

#include "turret_pwr.h"

static int fails, checks;
#define CHECK(c, ...) do { checks++; if (!(c)) { fails++; printf("FAIL %s:%d: ", __FILE__, __LINE__); printf(__VA_ARGS__); printf("\n"); } } while (0)

/* The world around the logic: a turret on the mount or not, the switch's FAULT, the battery. */
static struct {
    turret_pwr_t t;
    uint32_t now;
    bool present, shorted, laser;
    uint16_t mv;
    unsigned on_ms;          /* time the switch was on */
    uint32_t on_at;          /* when the switch last turned on */
    bool was_on;
} w;

static void reset(void)
{
    w = (typeof(w)){.now = 1000, .mv = 3900};
    turret_pwr_init(&w.t, w.now);
}

/* Run `ms` in 10 ms ticks, as main.c does: read the pin, read FAULT, tick, set the pins. */
static void run(unsigned ms)
{
    for (unsigned i = 0; i < ms / 10; i++) {
        w.now += 10;
        bool high = turret_pwr_drive_high(&w.t) || !w.present;      /* driven, or the pull-up alone */
        bool on = turret_pwr_switch_on(&w.t);
        /* The TPS2553 asserts FAULT 7.5 ms after a short starts drawing its limit (only while on). */
        bool fault = on && w.shorted && w.now - w.on_at >= 10;
        turret_pwr_tick(&w.t, w.now, !high, fault, w.mv, w.laser);
        bool now_on = turret_pwr_switch_on(&w.t);
        if (now_on && !w.was_on) w.on_at = w.now;
        if (now_on) w.on_ms += 10;
        w.was_on = now_on;
    }
}

static bool on(void) { return turret_pwr_switch_on(&w.t); }
static turret_pwr_state_t st(void) { return w.t.state; }

int main(void)
{
    /* An empty mount: the contacts stay dead. */
    reset();
    run(5000);
    CHECK(!on() && st() == TURRET_PWR_ABSENT && w.on_ms == 0, "empty mount: off (%s)", turret_pwr_state_name(st()));
    w.laser = true;
    run(1000);
    CHECK(!turret_pwr_drive_high(&w.t), "empty mount: the laser line is never driven");

    /* Plugged in: on after the pins have settled. */
    reset();
    w.present = true;
    run(190);
    CHECK(!on() && st() == TURRET_PWR_SEATING, "190 ms after plugging in: still settling");
    run(20);
    CHECK(on(), "200 ms after plugging in: on");

    /* A bouncing plug-in starts the wait over. */
    reset();
    w.present = true; run(150);
    w.present = false; run(10);
    CHECK(st() == TURRET_PWR_ABSENT, "a bounce: back to absent");
    w.present = true; run(150);
    CHECK(!on(), "a bounce restarts the settling time");
    run(60);
    CHECK(on(), "then on");

    /* Taken off: off within the absent time, not on one stray reading. */
    w.present = false; run(20);
    CHECK(on(), "20 ms off the mount: still on (could be a bounce)");
    run(20);
    CHECK(!on() && st() == TURRET_PWR_ABSENT, "40 ms off the mount: off");

    /* A short across the contacts: off at once, two more tries 2 s apart, then locked off. */
    reset();
    w.present = true; w.shorted = true;
    run(300);
    CHECK(!on() && st() == TURRET_PWR_FAULT && w.t.trips == 1, "a short: off (%s, %u trips)", turret_pwr_state_name(st()), w.t.trips);
    unsigned before = w.on_ms;
    run(1900);
    CHECK(!on() && w.on_ms == before, "waits before trying again");
    run(10000);
    CHECK(st() == TURRET_PWR_LOCKED && w.t.trips == TURRET_PWR_TRIES, "after %d tries: locked off (%u trips)", TURRET_PWR_TRIES, w.t.trips);
    CHECK(w.on_ms <= TURRET_PWR_TRIES * 20, "on for at most a tick or two per try (%u ms)", w.on_ms);
    run(60000);
    CHECK(!on() && w.t.trips == TURRET_PWR_TRIES, "stays off");
    w.shorted = false;
    w.present = false; run(50);
    CHECK(st() == TURRET_PWR_ABSENT, "taken off: absent");
    w.present = true; run(250);
    CHECK(on(), "put back (short gone): on");

    /* A short that clears by itself (a drop of sweat that dries): on again at the next try. */
    reset();
    w.present = true; w.shorted = true; run(300);
    w.shorted = false; run(2100);
    CHECK(on() && w.t.tries == 1, "a short that clears: on again at the next try");

    /* The battery: the visor gets the last of it. */
    reset();
    w.present = true; run(300);
    w.mv = 3300; run(500);
    w.mv = 3900; run(100);
    CHECK(on(), "half a second under 3.5 V (a servo's dip): still on");
    w.mv = 3450; run(900);
    CHECK(on(), "0.9 s under 3.5 V: still on");
    run(200);
    CHECK(!on() && st() == TURRET_PWR_LOW_BATTERY, "1 s under 3.5 V: off");
    w.mv = 3650; run(60000);
    CHECK(!on(), "the unloaded cell recovers to 3.65 V: stays off (no on-off cycling)");
    w.mv = 3850; run(1900);
    CHECK(!on(), "3.85 V for 1.9 s: not yet");
    run(200);
    CHECK(on(), "3.85 V for 2 s (charged): on again");
    w.mv = 3700; run(5000);
    CHECK(on(), "3.7 V: stays on (only under 3.5 V turns it off)");
    w.mv = 3300; run(1200);
    CHECK(!on(), "weak again: off");
    w.mv = 0; run(20);
    CHECK(on(), "no measurement: on");

    /* Faults far apart are not counted together: one a day never locks it. */
    reset();
    w.present = true;
    for (int i = 0; i < 5; i++) {
        w.shorted = true; run(300);
        w.shorted = false; run(2100 + TURRET_PWR_SETTLED_MS);
        CHECK(on() && w.t.tries == 0, "fault %d cleared and settled: on, count back to 0 (%s, %u)", i + 1,
              turret_pwr_state_name(st()), w.t.tries);
    }
    CHECK(w.t.trips == 5, "all five were seen (%u)", w.t.trips);

    /* Plugged in on a weak cell: it stays off until the cell is charged. */
    reset();
    w.mv = 3400; run(1500);
    w.present = true; run(300);
    CHECK(!on() && st() == TURRET_PWR_LOW_BATTERY, "plugged in on a weak cell: off");

    /* The laser's helmet-side enable. */
    reset();
    w.present = true; run(300);
    CHECK(!turret_pwr_drive_high(&w.t), "no laser asked for: the pin senses");
    w.laser = true; run(10);
    CHECK(turret_pwr_drive_high(&w.t), "laser allowed: the pin is driven high");
    unsigned high = 0, gaps = 0;
    bool prev = true;
    for (int i = 0; i < 500; i++) {                          /* 5 s */
        run(10);
        bool h = turret_pwr_drive_high(&w.t);
        high += h;
        if (!h && prev) gaps++;
        prev = h;
    }
    CHECK(gaps >= 4 && gaps <= 6 && high >= 490, "high but for one tick a second (%u gaps, %u/500 high)", gaps, high);
    CHECK(on(), "still on");
    w.present = false;                                        /* pulled off with the laser allowed */
    run(TURRET_PWR_LASER_SLICE_MS + 60);
    CHECK(!on() && !turret_pwr_drive_high(&w.t), "pulled off with the laser on: noticed within a slice, off");
    w.present = true; w.laser = false; run(300);
    CHECK(on() && !turret_pwr_drive_high(&w.t), "back on, laser not asked for: pin senses");
    w.laser = true; w.shorted = true; run(100);
    CHECK(!on() && !turret_pwr_drive_high(&w.t), "a fault drops the laser enable with the power");

    printf("turret power: %d checks, %d failed\n", checks, fails);
    return fails ? 1 : 0;
}
