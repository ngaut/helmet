/* Host tests for turret_ctl: cc -O1 -Wall -Wextra -Iinclude turret_ctl.c tests/test_turret_ctl.c -lm
   SPDX-License-Identifier: Apache-2.0 */
#include <math.h>
#include <stdio.h>
#include <string.h>

#include "turret_ctl.h"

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

static uint32_t now;
static turret_event_t last;

/* Runs ticks of 10 ms until an event or `ms`; returns the time taken. */
static uint32_t run(turret_t *t, uint32_t ms, float hy, float hp, bool visor)
{
    uint32_t t0 = now;
    memset(&last, 0, sizeof last);
    for (uint32_t end = now + ms; now < end;) {
        now += 10;
        turret_event_t ev;
        turret_tick(t, now, hy, hp, visor, &ev);
        if (ev.result) {
            last = ev;
            break;
        }
    }
    return now - t0;
}

int main(void)
{
    turret_t t;
    turret_event_t ev;
    const char *err = NULL;
    float y, p;
    char js[160];

    now = 1000;
    turret_init(&t, now);
    CHECK(!turret_aim(&t, 1, 10, 0, now, &ev, &err) && strstr(err, "no turret"), "aim without a turret refused");
    CHECK(turret_state_json(&t, js, sizeof js) == 0, "no state while detached");
    turret_attach(&t, true, now, &ev);

    CHECK(!turret_aim(&t, 1, 0, 70, now, &ev, &err) && strstr(err, "pitch"), "pitch above 60 refused");
    CHECK(!turret_aim(&t, 1, 0, -40, now, &ev, &err), "pitch below -35 refused");
    CHECK(!turret_aim(&t, 1, 175, 0, now, &ev, &err) && strstr(err, "yaw"), "yaw beyond the 170 deg stop refused");

    /* a 90 degree turn: done when it arrives, in a believable time for the STS3032 */
    CHECK(turret_aim(&t, 7, 90, 20, now, &ev, &err), "aim accepted");
    uint32_t took = run(&t, 3000, 0, 0, false);
    turret_pose(&t, &y, &p);
    CHECK(last.result == TURRET_DONE && last.tag == 7, "aim confirmed (result %d tag %u)", last.result, (unsigned)last.tag);
    CHECK(fabsf(y - 90) < 0.1f && fabsf(p - 20) < 0.3f, "arrived at 90/20 (%.2f %.2f)", y, p);
    CHECK(took >= 450 && took <= 800, "90 deg in %u ms (240 deg/s with acceleration)", (unsigned)took);
    turret_state_json(&t, js, sizeof js);
    CHECK(strstr(js, "\"yaw\":90.0") && strstr(js, "\"moving\":false") && strstr(js, "\"laser\":false"), "state %s", js);

    /* no slip ring: 170 -> -170 goes the long way round (340 deg), never through the back */
    turret_aim(&t, 8, 170, 0, now, &ev, &err);
    run(&t, 3000, 0, 0, false);
    turret_aim(&t, 9, -170, 0, now, &ev, &err);
    float far = 0;
    took = 0;
    memset(&last, 0, sizeof last);
    for (int i = 0; i < 300 && last.result == TURRET_NONE; i++) {
        now += 10;
        took += 10;
        turret_tick(&t, now, 0, 0, false, &last);
        turret_pose(&t, &y, &p);
        if (fabsf(y) > far) far = fabsf(y);
        if (fabsf(y) < 100) far = 0;            /* only the overshoot at either end counts */
    }
    turret_pose(&t, &y, &p);
    CHECK(last.result == TURRET_DONE && fabsf(y + 170) < 0.1f && took > 1300, "170 to -170 the long way: %.1f in %u ms",
          y, (unsigned)took);
    CHECK(far <= 170.01f, "never past the stop (%.2f)", far);
    turret_aim(&t, 10, 0, 0, now, &ev, &err);
    run(&t, 3000, 0, 0, false);

    /* servo steps */
    turret_aim(&t, 10, 12.34f, 7.77f, now, &ev, &err);
    run(&t, 3000, 0, 0, false);
    turret_pose(&t, &y, &p);
    CHECK(fabsf(y / TURRET_YAW_STEP - roundf(y / TURRET_YAW_STEP)) < 1e-3f &&
          fabsf(p / TURRET_PITCH_STEP - roundf(p / TURRET_PITCH_STEP)) < 1e-3f, "positions on servo steps (%.4f %.4f)", y, p);

    /* a newer command replaces one in flight */
    turret_aim(&t, 11, -90, 0, now, &ev, &err);
    run(&t, 100, 0, 0, false);
    turret_aim(&t, 12, 0, 0, now, &ev, &err);
    CHECK(ev.result == TURRET_FAILED && ev.tag == 11, "replaced command 11 failed");
    run(&t, 3000, 0, 0, false);
    CHECK(last.result == TURRET_DONE && last.tag == 12, "command 12 done");

    /* interlock: while the visor moves the turret stands still and the command waits */
    turret_aim(&t, 13, 60, 0, now, &ev, &err);
    run(&t, 500, 0, 0, true);
    turret_pose(&t, &y, &p);
    CHECK(last.result == TURRET_NONE && fabsf(y) < 0.01f, "held still while the visor moves (yaw %.2f)", y);
    run(&t, 6000, 0, 0, true);
    CHECK(last.result == TURRET_NONE, "no timeout while held");
    took = run(&t, 3000, 0, 0, false);
    CHECK(last.result == TURRET_DONE && last.tag == 13, "continues after the visor stops");

    /* breakaway fails the command in flight */
    turret_aim(&t, 14, -60, 30, now, &ev, &err);
    run(&t, 50, 0, 0, false);
    turret_attach(&t, false, now, &ev);
    CHECK(ev.result == TURRET_FAILED && ev.tag == 14 && strstr(ev.error, "came off"), "breakaway fails command 14");
    CHECK(!turret_light(&t, now), "no light when detached");
    turret_attach(&t, true, now, &ev);
    turret_pose(&t, &y, &p);
    CHECK(fabsf(y) < 0.01f && fabsf(p) < 0.01f, "re-attached at straight ahead");

    /* tracking: a target 30 deg right, 10 up; then the wearer turns 40 deg right: feed-forward */
    turret_track(&t, true, now, &ev);
    CHECK(turret_light(&t, now), "status light on while tracking (camera in use)");
    turret_detection(&t, 30, 10, 0, 0, 0, 0, now, now);
    run(&t, 1000, 0, 0, false);
    turret_pose(&t, &y, &p);
    CHECK(fabsf(y - 30) < 0.2f && fabsf(p - 10) < 0.3f, "turned to the target (%.1f %.1f)", y, p);
    for (int i = 0; i < 20; i++) {               /* the head turns 40 deg right over 0.4 s; detections keep coming */
        float hy = 2.0f * (i + 1);
        now += 20;
        turret_tick(&t, now, hy, 0, false, &ev);
        if (i % 8 == 0) {
            float py, pp;
            turret_pose(&t, &py, &pp);
            turret_detection(&t, 30 - (hy + py), 10 - pp, py, pp, hy, 0, now, now);
        }
    }
    run(&t, 600, 40, 0, false);
    turret_pose(&t, &y, &p);
    CHECK(fabsf(y - (30 - 40)) < 0.5f, "the head turned 40 right: the turret is at %.1f (target stays put in the world)", y);
    run(&t, 1600, 40, 0, false);
    CHECK(t.mode == TURRET_LOST, "no detections for 1.5 s: target lost (mode %s)", turret_mode_name(t.mode));
    turret_track(&t, false, now, &ev);
    CHECK(t.mode == TURRET_IDLE, "tracking off");

    /* a target moving at 20 deg/s in the world, seen 6 times a second, each picture delivered
       120 ms late: the prediction keeps the camera on it (without the prediction it trails by about 6 deg) */
    turret_track(&t, true, now, &ev);
    float worst = 0;
    uint32_t start = now;
    struct { uint32_t due, taken; float by, bp, py, pp; } q[8];
    int nq = 0;
    for (uint32_t k = 0; k < 400; k++) {         /* 4 s */
        now += 10;
        float target = -20 + 20.0f * (float)(now - start) / 1000.0f;
        turret_tick(&t, now, 40, 0, false, &ev);
        float py, pp;
        turret_pose(&t, &py, &pp);
        if (k % 17 == 0 && nq < 8) {                 /* a picture, delivered 120 ms later */
            q[nq].due = now + 120;
            q[nq].taken = now;
            q[nq].by = target - (40 + py);
            q[nq].bp = 0 - pp;
            q[nq].py = py;
            q[nq].pp = pp;
            nq++;
        }
        while (nq && q[0].due <= now) {
            turret_detection(&t, q[0].by, q[0].bp, q[0].py, q[0].pp, 40, 0, q[0].taken, now);
            memmove(&q[0], &q[1], sizeof q[0] * (size_t)--nq);
        }
        if (now - start > 2000) {
            float err = fabsf(target - (40 + py));
            if (err > worst) worst = err;
        }
    }
    CHECK(t.mode == TURRET_TRACKING && worst < 1.5f, "moving target: camera within %.2f deg after 2 s (mode %s)", worst,
          turret_mode_name(t.mode));

    /* a false detection 25 deg off (another sticker, a reflection): held back, the turret stays */
    {
        float py, pp, y0, y1;
        turret_pose(&t, &y0, &pp);
        float target = -20 + 20.0f * (float)(now - start) / 1000.0f;
        unsigned o = t.outliers;
        turret_detection(&t, target + 25 - (40 + y0), 0 - pp, y0, pp, 40, 0, now, now);
        for (int k = 0; k < 15; k++) {
            now += 10;
            turret_tick(&t, now, 40, 0, false, &ev);
        }
        turret_pose(&t, &y1, &py);
        CHECK(t.outliers == o + 1 && fabsf(y1 - y0) < 4.0f && t.mode == TURRET_TRACKING,
              "a single false detection 25 deg off is ignored (turret moved %.1f deg)", y1 - y0);
        /* two in a row at a new place: the target really is there; the turret goes */
        float there = target + 40;
        for (int k = 0; k < 2; k++) {
            turret_pose(&t, &py, &pp);
            now += 170;
            turret_tick(&t, now, 40, 0, false, &ev);
            turret_detection(&t, there - (40 + py), 0 - pp, py, pp, 40, 0, now, now);
        }
        run(&t, 800, 40, 0, false);
        turret_pose(&t, &py, &pp);
        CHECK(fabsf(40 + py - there) < 1.5f, "two agreeing detections: re-acquired at the new place (off by %.1f)",
              40 + py - there);
    }
    turret_track(&t, false, now, &ev);

    /* the wearer turns away until the target is behind them: the turret waits at its stop and
       does not swing round to the other one when the target crosses behind */
    turret_track(&t, true, now, &ev);
    for (int i = 0; i <= 250; i++) {                  /* the head turns 25 deg left over 2.5 s */
        float hy = -(float)i / 10.0f, py, pp;
        now += 10;
        turret_tick(&t, now, hy, 0, false, &ev);
        turret_pose(&t, &py, &pp);
        if (i % 17 == 0) turret_detection(&t, 160 - hy - py, 0 - pp, py, pp, hy, 0, now, now);
        if (i == 150) {
            CHECK(fabsf(py - 170) < 0.1f, "the target 175 deg right: the turret waits at the stop (%.1f)", py);
        }
    }
    turret_pose(&t, &y, &p);
    CHECK(fabsf(y - 170) < 0.1f && t.mode == TURRET_TRACKING, "the target crossed behind (185 deg right): still at "
          "the right stop (%.1f, %s)", y, turret_mode_name(t.mode));
    turret_track(&t, false, now, &ev);

    turret_camera_used(&t, now);
    CHECK(turret_light(&t, now + 500) && !turret_light(&t, now + 1500), "light on for a moment after a picture");

    /* A command to a stop goes to that stop, from either side. */
    for (int side = -1; side <= 1; side += 2) {
        for (int from = -1; from <= 1; from += 2) {
            turret_event_t ev;
            const char *e = NULL;
            turret_init(&t, now);
            turret_attach(&t, true, now, &ev);
            turret_aim(&t, 1, (float)from * 20.0f, 0, now, &ev, &e);
            run(&t, 3000, 0, 0, false);
            CHECK(turret_aim(&t, 2, (float)side * TURRET_YAW_LIMIT, 0, now, &ev, &e), "aim at the %s stop accepted", side < 0 ? "left" : "right");
            run(&t, 6000, 0, 0, false);
            float y, p;
            turret_pose(&t, &y, &p);
            CHECK(fabsf(y - (float)side * TURRET_YAW_LIMIT) < 0.1f, "from %d to the stop at %d: there (%.2f)", from * 20, side * 170, (double)y);
        }
    }

    printf("%d/%d checks passed\n", checks - fails, checks);
    return fails != 0;
}
