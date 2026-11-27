/* See sim_receiver.c. SPDX-License-Identifier: Apache-2.0 */
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "jv_visor.h"

void sim_receiver_power(bool on, uint32_t now);
bool sim_receiver_powered(void);
uint8_t sim_receiver_channel(void);
float sim_receiver_travel(void);          /* where the visor physically is, 0 closed .. 1 open */
void sim_receiver_block(bool on);         /* a fault: the visor is blocked where it is */
bool sim_receiver_moving(void);
void sim_receiver_tick(uint32_t now);
/* One packet from the badge, sent on `channel`; true and a reply in `out` when the receiver answers. */
bool sim_receiver_handle(const uint8_t *in, size_t len, uint8_t channel, uint32_t now, uint8_t out[JV_SERVO_BYTES]);
