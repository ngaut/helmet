/* See motion_packet.h. SPDX-License-Identifier: Apache-2.0 */
#include "motion_packet.h"

#include <math.h>

static int16_t sat16(float v)
{
    if (!(v == v)) {               /* NaN */
        return 0;
    }
    v = roundf(v);
    if (v > 32767.0f) return 32767;
    if (v < -32768.0f) return -32768;
    return (int16_t)v;
}

static uint8_t *put16(uint8_t *p, uint16_t v)
{
    p[0] = (uint8_t)(v & 0xff);
    p[1] = (uint8_t)(v >> 8);
    return p + 2;
}

void motion_pose_pack(uint8_t out[MOTION_POSE_PACKET_LEN], uint16_t seq, const float q[4],
                      const float gyro_dps[3], const float accel_g[3])
{
    uint8_t *p = put16(out, seq);
    for (int i = 0; i < 4; i++) {
        p = put16(p, (uint16_t)sat16(q[i] * 16384.0f));
    }
    for (int i = 0; i < 3; i++) {
        p = put16(p, (uint16_t)sat16(gyro_dps[i] * 10.0f));
    }
    for (int i = 0; i < 3; i++) {
        p = put16(p, (uint16_t)sat16(accel_g[i] * 1000.0f));
    }
}
