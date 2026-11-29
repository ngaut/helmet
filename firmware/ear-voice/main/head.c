/* See head.h. SPDX-License-Identifier: Apache-2.0 */
#include "head.h"

#include <math.h>
#include <string.h>

#include "jv_port.h"
#include "motion_fusion.h"
#include "motion_gesture.h"

#define R2D 57.29577951308232f

static motion_fusion_t s_fusion;
static motion_gesture_detector_t s_gestures;
static head_state_t s_state;
static bool s_have;
static jv_mutex_t *s_mu;
static void (*s_cb)(const char *name);

void head_init(void)
{
    if (!s_mu) s_mu = jv_mutex_new();
    motion_fusion_init(&s_fusion);
    motion_gesture_init(&s_gestures);
    s_have = false;
}

void head_on_gesture(void (*cb)(const char *name)) { s_cb = cb; }

/* As motion_service.c's head_angles() (and extension/inject.js headAngles()). */
static void angles(const float q[4], float *pitch, float *roll, float *yaw)
{
    float w = q[0], x = q[1], y = q[2], z = q[3];
    float r01 = 2 * (x * y - w * z), r11 = 1 - 2 * (x * x + z * z);
    float r20 = 2 * (x * z - w * y), r21 = 2 * (y * z + w * x), r22 = 1 - 2 * (x * x + y * y);
    r21 = r21 > 1 ? 1 : (r21 < -1 ? -1 : r21);
    *pitch = -asinf(r21) * R2D;
    *roll = atan2f(-r20, r22) * R2D;
    *yaw = -atan2f(-r01, r11) * R2D;
}

void head_sample(const float gyro[3], const float accel[3], float dt, bool still, uint32_t now)
{
    if (!s_mu) head_init();
    motion_fusion_update(&s_fusion, gyro, accel, dt, still);
    motion_gesture_t g = motion_gesture_update(&s_gestures, gyro, now);
    head_state_t st;
    angles(s_fusion.q, &st.pitch, &st.roll, &st.yaw);
    memcpy(st.gyro, gyro, sizeof st.gyro);
    memcpy(st.accel, accel, sizeof st.accel);
    st.still = still;
    st.at_ms = now;
    jv_lock(s_mu);
    s_state = st;
    s_have = true;
    jv_unlock(s_mu);
    if (s_cb && (g == MOTION_GESTURE_NOD || g == MOTION_GESTURE_SHAKE)) s_cb(g == MOTION_GESTURE_NOD ? "nod" : "shake");
}

bool head_get(head_state_t *out)
{
    if (!s_mu) return false;
    jv_lock(s_mu);
    bool have = s_have;
    if (have) *out = s_state;
    jv_unlock(s_mu);
    return have;
}
