/*
 * The crown turret's power, switched by the helmet controller.
 *
 * The turret takes 5 V, ground and the laser's helmet-side enable from three pogo pins on the shell
 * (README, "The turret's power"). The 5 V goes through a current-limited load switch (TPS2553:
 * soft start, about 1.5 A, a FAULT output) that this logic turns on and off, so the contacts on the
 * crown are dead whenever no turret sits on them, and plugging one in does not dip the rail the
 * visor servos and the controller share.
 *
 *   - Presence: the third pin. The turret pulls it to ground (10 kOhm); the helmet pulls it up
 *     weakly (100 kOhm). Low means a turret is on the mount, powered or not; high means the mount
 *     is empty (or the turret came off). It reads the same with the 5 V off, so nothing is switched
 *     on to find out.
 *   - Plugged in: low for TURRET_PWR_PRESENT_MS (the pins settle as the magnets pull it home), then
 *     the switch turns on. Off the mount: high for TURRET_PWR_ABSENT_MS and the switch turns off.
 *   - Fault (the switch reports over-current, e.g. sweat or a short across the contacts): off at
 *     once, on again after TURRET_PWR_RETRY_MS, at most TURRET_PWR_TRIES times in a row; then it
 *     stays off until the turret is taken off and put back. TURRET_PWR_SETTLED_MS on without a
 *     fault and the count starts over.
 *   - Battery: below TURRET_PWR_LOW_MV for TURRET_PWR_LOW_HOLD_MS the turret is switched off (the
 *     rest of the cell is the visor's: it stops at 3.4 V). A cell recovers some 0.1 V once the
 *     load is gone, so it comes back on only at TURRET_PWR_OK_MV held for TURRET_PWR_OK_HOLD_MS,
 *     which an unloaded weak cell does not reach: in practice after charging.
 *   - Laser: the same pin, driven high, is the helmet's half of the laser's two enables. It is
 *     only high while the turret is on and the caller asks for it, and it drops back to sensing for
 *     one tick every TURRET_PWR_LASER_SLICE_MS, so a turret pulled off with the laser allowed is
 *     still noticed (the turret's laser gate rides through the gap with an RC hold). Nothing asks
 *     for the laser yet (no laser is built, and it is not one of Jarvis's tools).
 * Portable: no ESP-IDF; main/main.c reads and sets the pins. Tick it every ~10 ms.
 * SPDX-License-Identifier: Apache-2.0
 */
#pragma once

#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

enum {
    TURRET_PWR_PRESENT_MS = 200,
    TURRET_PWR_ABSENT_MS = 30,
    TURRET_PWR_RETRY_MS = 2000,
    TURRET_PWR_TRIES = 3,
    TURRET_PWR_SETTLED_MS = 10000,
    TURRET_PWR_LOW_MV = 3500,
    TURRET_PWR_OK_MV = 3800,
    TURRET_PWR_LOW_HOLD_MS = 1000,
    TURRET_PWR_OK_HOLD_MS = 2000,
    TURRET_PWR_LASER_SLICE_MS = 1000,
};

typedef enum {
    TURRET_PWR_ABSENT,      /* nothing on the mount: switch off */
    TURRET_PWR_SEATING,     /* a turret is going on: waiting for the pins to settle */
    TURRET_PWR_ON,
    TURRET_PWR_FAULT,       /* the switch tripped: off, trying again later */
    TURRET_PWR_LOCKED,      /* tripped TURRET_PWR_TRIES times: off until it is taken off */
    TURRET_PWR_LOW_BATTERY, /* on the mount, off to save the cell for the visor */
} turret_pwr_state_t;

typedef struct {
    turret_pwr_state_t state;
    bool sensing;           /* the pin is an input now (else driven high: the laser enable) */
    bool line_low;          /* the last valid reading */
    uint32_t low_since, high_since, fault_at, slice_at, weak_since, strong_since, on_since;
    bool weak, weak_timing, strong_timing;
    uint8_t tries;
    unsigned trips;         /* faults seen, for the log */
    uint32_t last;
} turret_pwr_t;

void turret_pwr_init(turret_pwr_t *t, uint32_t now);

/*
 * line_low: the presence pin read low (read before this call; it counts only if the pin was an
 * input since the last call, which the logic knows). fault: the switch's FAULT output is asserted.
 * battery_mv: 0 = not measured. laser: the laser may be enabled (if the turret is on).
 */
void turret_pwr_tick(turret_pwr_t *t, uint32_t now, bool line_low, bool fault, uint16_t battery_mv, bool laser);

/* The load switch's enable. */
bool turret_pwr_switch_on(const turret_pwr_t *t);

/* The presence pin: true = drive it high (laser enabled), false = input (sensing, laser off). */
bool turret_pwr_drive_high(const turret_pwr_t *t);

const char *turret_pwr_state_name(turret_pwr_state_t s);

#ifdef __cplusplus
}
#endif
