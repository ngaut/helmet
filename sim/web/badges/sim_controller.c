/*
 * The helmet controller (ESP32-C5, firmware/helmet-controller) for the web simulator: its real core
 * (core/visor_ctl.c) with the two STS3032 visor servos simulated around it, plus what the page shows.
 *   - Powered off: silent. Powered on: it scans channels 1-13 (1 s each) until it hears the left
 *     badge on the channel it is listening to, then stays there while packets keep coming.
 *   - The servos follow the goal the core writes at the speed it writes (steps/s, at most
 *     3400), and report position, moving and load every 10 ms, as the bus read-back does.
 *   - Blocked (a fault in the page): the visor cannot move from where it is; a servo pushing
 *     against it reports a high load, and the core backs a close off to open (or stops an open).
 *   - Its speed survives a power cycle (NVS); the servos hold their position without power.
 *   - The crown turret's 5 V goes through its switch (core/turret_pwr.c): the page says whether a
 *     turret sits on the mount (the presence pin) and powers the turret as the switch says.
 * The page reads the travel to turn the 3D visor.
 * SPDX-License-Identifier: Apache-2.0
 */
#include "sim_controller.h"

#include <math.h>
#include <string.h>

#include "turret_pwr.h"
#include "visor_ctl.h"

/* the firmware's menuconfig defaults (main/Kconfig.projbuild) */
static const float CLOSED[2] = {1000, 3096}, OPEN[2] = {4083, 13};

static struct {
    bool powered, blocked, turret_on_mount;
    visor_ctl_t ctl;
    turret_pwr_t turret;
    uint8_t saved_speed;
    float pos[2], goal[2], sps[2];   /* the servos */
    float stuck;                     /* where the blocked visor is held (travel) */
    uint32_t last;
} c = {.pos = {1000, 3096}, .goal = {1000, 3096}};

static float tr(int s, float p) { return (p - CLOSED[s]) / (OPEN[s] - CLOSED[s]); }
static float at(int s, float t) { return CLOSED[s] + (OPEN[s] - CLOSED[s]) * t; }

static void servo_goal(int side, uint16_t pos, uint16_t steps_s, void *user)
{
    (void)user;
    c.goal[side] = pos;
    c.sps[side] = steps_s;
}

void sim_controller_power(bool on, uint32_t now)
{
    if (on == c.powered) return;
    c.powered = on;
    if (!on) {
        c.saved_speed = c.ctl.speed;
        for (int s = 0; s < 2; s++) c.goal[s] = c.pos[s];      /* no torque: they stay put */
        return;
    }
    visor_ctl_config_t cfg = {.closed = {(uint16_t)CLOSED[0], (uint16_t)CLOSED[1]},
                              .open = {(uint16_t)OPEN[0], (uint16_t)OPEN[1]},
                              .speed = c.saved_speed, .servo_goal = servo_goal};
    visor_ctl_init(&c.ctl, &cfg, now);
    turret_pwr_init(&c.turret, now);
    c.ctl.channel = (uint8_t)(1 + (now / 7) % 13);             /* wherever its scan happens to be */
    c.last = now;
}

void sim_controller_block(bool on)
{
    c.blocked = on;
    c.stuck = sim_controller_travel();
}

bool sim_controller_powered(void) { return c.powered; }
uint8_t sim_controller_channel(void) { return c.ctl.channel; }
float sim_controller_travel(void) { return (tr(0, c.pos[0]) + tr(1, c.pos[1])) / 2; }
bool sim_controller_moving(void) { return c.powered && visor_ctl_moving(&c.ctl); }

void sim_controller_tick(uint32_t now)
{
    if (!c.powered) return;
    while ((int32_t)(now - c.last) >= 10) {
        c.last += 10;
        visor_servo_reading_t r[2];
        for (int s = 0; s < 2; s++) {
            float d = c.goal[s] - c.pos[s], step = c.sps[s] * 0.01f;
            c.pos[s] = fabsf(d) <= step ? c.goal[s] : c.pos[s] + (d > 0 ? step : -step);
            bool pushing = false;
            if (c.blocked) {
                pushing = fabsf(tr(s, c.goal[s]) - c.stuck) > 0.005f;
                c.pos[s] = at(s, c.stuck);
            }
            r[s] = (visor_servo_reading_t){.ok = true, .pos = (uint16_t)lroundf(c.pos[s]),
                                           .moving = c.pos[s] != c.goal[s] && !pushing, .load = pushing ? 900 : 130};
        }
        visor_ctl_tick(&c.ctl, c.last, r, 3900);
        /* the presence pin: pulled low by a turret on the mount unless the controller drives it */
        bool low = c.turret_on_mount && !turret_pwr_drive_high(&c.turret);
        turret_pwr_tick(&c.turret, c.last, low, false, 3900, false);
        (void)visor_ctl_speed_dirty(&c.ctl, c.last);           /* "saved": kept across power */
    }
}

void sim_controller_turret(bool on_mount) { c.turret_on_mount = on_mount; }

int sim_controller_turret_state(void) { return c.powered ? (int)c.turret.state : -1; }

bool sim_controller_handle(const uint8_t *in, size_t len, uint8_t channel, uint32_t now, uint8_t out[JV_SERVO_BYTES])
{
    if (!c.powered) return false;
    sim_controller_tick(now);
    return visor_ctl_packet(&c.ctl, in, len, channel, now, out);
}
