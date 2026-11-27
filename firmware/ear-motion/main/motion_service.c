/* See motion_service.h. SPDX-License-Identifier: Apache-2.0 */
#include "motion_service.h"

#include <math.h>
#include <string.h>

#include "esp_log.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "sdkconfig.h"
#include "sdgoods_nvs.h"
#include "sugarat_imu.h"

#include "motion_fusion.h"
#include "motion_packet.h"

static const char *TAG = "motion";

#if CONFIG_EAR_MOTION_MOUNT_LEFT
#define MOUNT MOTION_MOUNT_LEFT_EAR
#define BLE_NAME "Helmet Motion L"
#else
#define MOUNT MOTION_MOUNT_RIGHT_EAR
#define BLE_NAME "Helmet Motion R"
#endif

#define R2D 57.29577951308232f

static portMUX_TYPE s_lock = portMUX_INITIALIZER_UNLOCKED;
static motion_snapshot_t s_snap;
static float s_q0[4] = {1, 0, 0, 0};          /* local "straight ahead" for the badge display */
static volatile bool s_recenter;

static void qmul(const float a[4], const float b[4], float o[4])
{
    o[0] = a[0] * b[0] - a[1] * b[1] - a[2] * b[2] - a[3] * b[3];
    o[1] = a[0] * b[1] + a[1] * b[0] + a[2] * b[3] - a[3] * b[2];
    o[2] = a[0] * b[2] - a[1] * b[3] + a[2] * b[0] + a[3] * b[1];
    o[3] = a[0] * b[3] + a[1] * b[2] - a[2] * b[1] + a[3] * b[0];
}

/* Same as headAngles() in extension/inject.js. */
static void head_angles(const float q[4], float *pitch, float *roll, float *yaw)
{
    float w = q[0], x = q[1], y = q[2], z = q[3];
    float r01 = 2 * (x * y - w * z), r11 = 1 - 2 * (x * x + z * z);
    float r20 = 2 * (x * z - w * y), r21 = 2 * (y * z + w * x), r22 = 1 - 2 * (x * x + y * y);
    r21 = r21 > 1 ? 1 : (r21 < -1 ? -1 : r21);
    *pitch = -asinf(r21) * R2D;
    *roll = atan2f(-r20, r22) * R2D;
    *yaw = -atan2f(-r01, r11) * R2D;
}

static void motion_task(void *arg)
{
    motion_fusion_t fusion;
    motion_gesture_detector_t gestures;
    motion_fusion_init(&fusion);
    motion_gesture_init(&gestures);
    const motion_mount_t mount = MOUNT;
    const int send_every = CONFIG_EAR_MOTION_SEND_DIVIDER;  /* IMU 100 Hz / divider = BLE rate */

    uint32_t last_samples = 0, n = 0, sent = 0, sent_window = 0;
    int64_t last_us = 0, window_us = esp_timer_get_time();
    uint16_t seq = 0;
    float send_hz = 0;
    TickType_t wake = xTaskGetTickCount();

    for (;;) {
        vTaskDelayUntil(&wake, 1);                  /* FREERTOS_HZ = 100: one tick = 10 ms */
        sugarat_imu_state_t st;
        if (!sugarat_imu_get_state(&st) || !st.running || st.samples == last_samples) {
            continue;                               /* no new sample (bus back-off) */
        }
        last_samples = st.samples;
        int64_t now_us = esp_timer_get_time();
        float dt = last_us ? (now_us - last_us) / 1e6f : 0.01f;
        last_us = now_us;

        float dev_g[3] = {st.gyro_dps.x, st.gyro_dps.y, st.gyro_dps.z};
        float dev_a[3] = {st.accel_g.x, st.accel_g.y, st.accel_g.z};
        float gyro[3], accel[3];
        motion_mount_apply(mount, dev_g, gyro);
        motion_mount_apply(mount, dev_a, accel);
        /* sugarat_imu judges rest from acceleration alone until it has learned the gyro bias, and a
           pure head turn keeps gravity constant, so also require a small (bias-corrected) rate. */
        bool still = st.still && st.gyro_bias_learned
                     && gyro[0] * gyro[0] + gyro[1] * gyro[1] + gyro[2] * gyro[2] < 9.0f;
        motion_fusion_update(&fusion, gyro, accel, dt, still);

        uint32_t now_ms = (uint32_t)(now_us / 1000);
        motion_gesture_t g = motion_gesture_update(&gestures, gyro, now_ms);
        if (s_recenter) {
            s_recenter = false;
            g = MOTION_GESTURE_RECENTER;
            memcpy(s_q0, fusion.q, sizeof s_q0);
        }
        if (g != MOTION_GESTURE_NONE) {
            motion_ble_send_gesture((uint8_t)g);
            ESP_LOGI(TAG, "gesture %d", g);
        }

        if (++n % send_every == 0) {
            uint8_t pkt[MOTION_POSE_PACKET_LEN];
            motion_pose_pack(pkt, seq++, fusion.q, gyro, accel);
            if (motion_ble_send_pose(pkt, sizeof pkt)) {
                sent++;
            }
        }
        if (now_us - window_us >= 1000000) {
            send_hz = (sent - sent_window) * 1e6f / (now_us - window_us);
            sent_window = sent;
            window_us = now_us;
        }

        /* Badge display copy, relative to the badge's own recenter. */
        float c[4] = {s_q0[0], -s_q0[1], -s_q0[2], -s_q0[3]}, rel[4];
        qmul(c, fusion.q, rel);
        float p, r, y;
        head_angles(rel, &p, &r, &y);
        taskENTER_CRITICAL(&s_lock);
        s_snap.imu_ok = st.sensor_ok;
        s_snap.gyro_bias_learned = st.gyro_bias_learned;
        s_snap.still = still;
        s_snap.pitch = p;
        s_snap.roll = r;
        s_snap.yaw = y;
        s_snap.imu_hz = st.sample_hz;
        s_snap.send_hz = send_hz;
        s_snap.read_errors = st.read_errors;
        if (g != MOTION_GESTURE_NONE) {
            s_snap.last_gesture = g;
            s_snap.gesture_count++;
        }
        taskEXIT_CRITICAL(&s_lock);
    }
}

esp_err_t motion_service_start(void)
{
    sugarat_imu_config_t cfg = sugarat_imu_default_config();
    cfg.sample_hz = 100;
    cfg.step_detection = false;
    esp_err_t err = sugarat_imu_start(&cfg);
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "IMU start failed: %s", esp_err_to_name(err));
        return err;
    }
    sdgoods_nvs_ensure();                       /* the BT controller keeps PHY calibration in NVS */
    err = motion_ble_start(BLE_NAME);
    if (err != ESP_OK) {
        return err;
    }
    if (xTaskCreatePinnedToCore(motion_task, "motion", 4096, NULL, 6, NULL, 1) != pdPASS) {
        return ESP_ERR_NO_MEM;
    }
    return ESP_OK;
}

void motion_service_snapshot(motion_snapshot_t *out)
{
    taskENTER_CRITICAL(&s_lock);
    *out = s_snap;
    taskEXIT_CRITICAL(&s_lock);
    out->ble = motion_ble_state();
    out->ble_interval_ms = motion_ble_interval_ms();
}

void motion_service_recenter(void)
{
    s_recenter = true;
}
