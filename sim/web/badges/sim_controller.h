/* See sim_controller.c. SPDX-License-Identifier: Apache-2.0 */
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "jv_visor.h"

void sim_controller_power(bool on, uint32_t now);
bool sim_controller_powered(void);
uint8_t sim_controller_channel(void);
float sim_controller_travel(void);        /* where the visor physically is, 0 closed .. 1 open */
void sim_controller_block(bool on);       /* a fault: the visor is blocked where it is */
bool sim_controller_moving(void);
void sim_controller_tick(uint32_t now);
/* The crown turret: on the mount or not; its power switch's state (turret_pwr_state_t; -1: the
   controller is off, and so is the switch). */
void sim_controller_turret(bool on_mount);
int sim_controller_turret_state(void);
/* One packet from the badge, sent on `channel`; true and a reply in `out` when the controller answers. */
bool sim_controller_handle(const uint8_t *in, size_t len, uint8_t channel, uint32_t now, uint8_t out[JV_SERVO_BYTES]);
