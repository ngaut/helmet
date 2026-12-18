/*
 * Feetech STS serial bus servos (the STS3032): the few packets the helmet controller needs.
 * Packet: FF FF id len instruction params... checksum, where len = params + 2 and checksum =
 * ~(id + len + instruction + params) & 0xFF. Values are little-endian; a position's bit 15 and a
 * load's bit 10 are its sign. One half-duplex line at 1 Mbaud for both visor servos.
 * Portable; the glue does the UART. SPDX-License-Identifier: Apache-2.0
 */
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "visor_ctl.h"

#ifdef __cplusplus
extern "C" {
#endif

enum {
    STS_PING = 0x01, STS_READ = 0x02, STS_WRITE = 0x03,
    STS_ADDR_ACC = 41,              /* acceleration, 100 steps/s^2 a unit */
    STS_ADDR_GOAL = 42,             /* goal position (2), goal time (2), goal speed (2) */
    STS_ADDR_TORQUE = 40,           /* torque enable */
    STS_ADDR_PRESENT = 56,          /* position (2), speed (2), load (2), volts, temp, ... moving at 66 */
    STS_PRESENT_LEN = 11,
    STS_PACKET_MAX = 32,
};

/* Build a packet; returns its length. */
size_t sts_write_goal(uint8_t out[STS_PACKET_MAX], uint8_t id, uint16_t pos, uint16_t steps_s);
size_t sts_read_present(uint8_t out[STS_PACKET_MAX], uint8_t id);
size_t sts_write_byte(uint8_t out[STS_PACKET_MAX], uint8_t id, uint8_t addr, uint8_t value);

/* A status packet from `id` (the reply to a read): true and its params copied when it is whole,
   its checksum right and its error byte clear. */
bool sts_parse_status(const uint8_t *in, size_t len, uint8_t id, uint8_t *params, size_t nparams);

/* The present-state block (STS_PRESENT_LEN bytes from address 56) as a reading. */
visor_servo_reading_t sts_reading(const uint8_t present[STS_PRESENT_LEN]);

#ifdef __cplusplus
}
#endif
