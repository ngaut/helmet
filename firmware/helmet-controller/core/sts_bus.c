/* See sts_bus.h. SPDX-License-Identifier: Apache-2.0 */
#include "sts_bus.h"

#include <string.h>

static size_t packet(uint8_t out[STS_PACKET_MAX], uint8_t id, uint8_t instr, const uint8_t *params, size_t n)
{
    out[0] = out[1] = 0xFF;
    out[2] = id;
    out[3] = (uint8_t)(n + 2);
    out[4] = instr;
    unsigned sum = id + out[3] + instr;
    for (size_t i = 0; i < n; i++) {
        out[5 + i] = params[i];
        sum += params[i];
    }
    out[5 + n] = (uint8_t)~sum;
    return 6 + n;
}

size_t sts_write_goal(uint8_t out[STS_PACKET_MAX], uint8_t id, uint16_t pos, uint16_t steps_s)
{
    uint8_t p[7] = {STS_ADDR_GOAL, (uint8_t)pos, (uint8_t)(pos >> 8), 0, 0, (uint8_t)steps_s, (uint8_t)(steps_s >> 8)};
    return packet(out, id, STS_WRITE, p, sizeof p);
}

size_t sts_read_present(uint8_t out[STS_PACKET_MAX], uint8_t id)
{
    uint8_t p[2] = {STS_ADDR_PRESENT, STS_PRESENT_LEN};
    return packet(out, id, STS_READ, p, sizeof p);
}

size_t sts_write_byte(uint8_t out[STS_PACKET_MAX], uint8_t id, uint8_t addr, uint8_t value)
{
    uint8_t p[2] = {addr, value};
    return packet(out, id, STS_WRITE, p, sizeof p);
}

bool sts_parse_status(const uint8_t *in, size_t len, uint8_t id, uint8_t *params, size_t nparams)
{
    /* skip anything before the header (an echo of our own request on the half-duplex line) */
    for (size_t i = 0; i + 6 + nparams <= len; i++) {
        const uint8_t *p = in + i;
        if (p[0] != 0xFF || p[1] != 0xFF || p[2] != id || p[3] != nparams + 2) continue;
        unsigned sum = p[2] + p[3] + p[4];
        for (size_t k = 0; k < nparams; k++) sum += p[5 + k];
        if ((uint8_t)~sum != p[5 + nparams] || p[4] != 0) return false;
        memcpy(params, p + 5, nparams);
        return true;
    }
    return false;
}

visor_servo_reading_t sts_reading(const uint8_t b[STS_PRESENT_LEN])
{
    uint16_t pos = (uint16_t)(b[0] | b[1] << 8);
    uint16_t load = (uint16_t)(b[4] | b[5] << 8);
    visor_servo_reading_t r = {.ok = true, .pos = (uint16_t)(pos & 0x7FFF), .moving = b[10] != 0};
    r.load = (int16_t)(load & 0x3FF);
    if (load & 0x400) r.load = (int16_t)-r.load;
    return r;
}
