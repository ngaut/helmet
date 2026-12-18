/* See fake_receiver.c. SPDX-License-Identifier: Apache-2.0 */
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "jv_visor.h"

void fake_receiver_init(void);
bool fake_receiver_present(void);
uint8_t fake_receiver_channel(void);
/* One packet from the badge; true and a reply in `out` when the receiver answers. */
bool fake_receiver_handle(const uint8_t *in, size_t len, uint8_t out[JV_SERVO_BYTES]);
