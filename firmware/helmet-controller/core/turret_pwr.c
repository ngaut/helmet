/* The crown turret's power: see turret_pwr.h. SPDX-License-Identifier: Apache-2.0 */
#include "turret_pwr.h"

#include <string.h>

void turret_pwr_init(turret_pwr_t *t, uint32_t now)
{
    memset(t, 0, sizeof *t);
    t->state = TURRET_PWR_ABSENT;
    t->sensing = true;
    t->high_since = now;
    t->last = now;
}

static bool since(uint32_t now, uint32_t t0, uint32_t ms) { return (uint32_t)(now - t0) >= ms; }

static void battery(turret_pwr_t *t, uint32_t now, uint16_t mv)
{
    if (mv == 0) {                                     /* not measured: nothing to go by */
        t->weak = t->weak_timing = t->strong_timing = false;
        return;
    }
    if (mv < TURRET_PWR_LOW_MV) {
        t->strong_timing = false;
        if (!t->weak_timing) {
            t->weak_timing = true;
            t->weak_since = now;
        }
        if (since(now, t->weak_since, TURRET_PWR_LOW_HOLD_MS)) t->weak = true;      /* not a servo's dip */
    } else if (mv >= TURRET_PWR_OK_MV) {
        t->weak_timing = false;
        if (!t->strong_timing) {
            t->strong_timing = true;
            t->strong_since = now;
        }
        if (since(now, t->strong_since, TURRET_PWR_OK_HOLD_MS)) t->weak = false;    /* not the charger being plugged in and out */
    } else {                                            /* in between: as it was */
        t->weak_timing = t->strong_timing = false;
    }
}

void turret_pwr_tick(turret_pwr_t *t, uint32_t now, bool line_low, bool fault, uint16_t battery_mv, bool laser)
{
    if (t->sensing && line_low != t->line_low) {      /* only a reading taken with the pin an input counts */
        t->line_low = line_low;
        if (line_low) t->low_since = now;
        else t->high_since = now;
    }
    battery(t, now, battery_mv);
    bool seated = t->line_low && since(now, t->low_since, TURRET_PWR_PRESENT_MS);
    bool gone = !t->line_low && since(now, t->high_since, TURRET_PWR_ABSENT_MS);

    turret_pwr_state_t was = t->state;
    switch (t->state) {
    case TURRET_PWR_ABSENT:
    case TURRET_PWR_SEATING:
        if (!t->line_low) t->state = TURRET_PWR_ABSENT;
        else if (!seated) t->state = TURRET_PWR_SEATING;
        else {
            t->tries = 0;
            t->state = t->weak ? TURRET_PWR_LOW_BATTERY : TURRET_PWR_ON;
        }
        break;
    case TURRET_PWR_ON:
        if (gone) t->state = TURRET_PWR_ABSENT;
        else if (fault) {
            t->trips++;
            t->tries++;
            t->fault_at = now;
            t->state = t->tries >= TURRET_PWR_TRIES ? TURRET_PWR_LOCKED : TURRET_PWR_FAULT;
        } else if (t->weak) t->state = TURRET_PWR_LOW_BATTERY;
        else if (since(now, t->on_since, TURRET_PWR_SETTLED_MS)) t->tries = 0;
        break;
    case TURRET_PWR_FAULT:
        if (gone) t->state = TURRET_PWR_ABSENT;
        else if (since(now, t->fault_at, TURRET_PWR_RETRY_MS)) t->state = t->weak ? TURRET_PWR_LOW_BATTERY : TURRET_PWR_ON;
        break;
    case TURRET_PWR_LOCKED:
        if (gone) t->state = TURRET_PWR_ABSENT;
        break;
    case TURRET_PWR_LOW_BATTERY:
        if (gone) t->state = TURRET_PWR_ABSENT;
        else if (!t->weak) t->state = TURRET_PWR_ON;
        break;
    }

    if (t->state == TURRET_PWR_ON && was != TURRET_PWR_ON) t->on_since = now;

    /* The laser enable: high only while on and asked for, back to sensing one tick in each slice. */
    bool drive = false;
    if (t->state == TURRET_PWR_ON && laser) {
        if (t->sensing) {
            drive = t->line_low;                       /* just read: still there */
            if (drive) t->slice_at = now;
        } else {
            drive = !since(now, t->slice_at, TURRET_PWR_LASER_SLICE_MS);
        }
    }
    t->sensing = !drive;
    t->last = now;
}

bool turret_pwr_switch_on(const turret_pwr_t *t) { return t->state == TURRET_PWR_ON; }

bool turret_pwr_drive_high(const turret_pwr_t *t) { return !t->sensing; }

const char *turret_pwr_state_name(turret_pwr_state_t s)
{
    switch (s) {
    case TURRET_PWR_ABSENT: return "absent";
    case TURRET_PWR_SEATING: return "seating";
    case TURRET_PWR_ON: return "on";
    case TURRET_PWR_FAULT: return "fault";
    case TURRET_PWR_LOCKED: return "locked off";
    case TURRET_PWR_LOW_BATTERY: return "off (battery)";
    }
    return "?";
}
