/* See imu.h. As ear-motion's motion_service.c, without BLE. SPDX-License-Identifier: Apache-2.0 */
#include "imu.h"

#include "esp_log.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/idf_additions.h"
#include "freertos/task.h"
#include "sugarat_imu.h"

#include "head.h"
#include "motion_fusion.h"

static const char *TAG = "imu";

static void imu_task(void *arg)
{
    const motion_mount_t mount = MOTION_MOUNT_LEFT_EAR;
    uint32_t last_samples = 0;
    int64_t last_us = 0;
    TickType_t wake = xTaskGetTickCount();
    for (;;) {
        vTaskDelayUntil(&wake, 1);                  /* FREERTOS_HZ = 100: one tick = 10 ms */
        sugarat_imu_state_t st;
        if (!sugarat_imu_get_state(&st) || !st.running || st.samples == last_samples) continue;
        last_samples = st.samples;
        int64_t now_us = esp_timer_get_time();
        float dt = last_us ? (now_us - last_us) / 1e6f : 0.01f;
        last_us = now_us;
        float dev_g[3] = {st.gyro_dps.x, st.gyro_dps.y, st.gyro_dps.z};
        float dev_a[3] = {st.accel_g.x, st.accel_g.y, st.accel_g.z};
        float gyro[3], accel[3];
        motion_mount_apply(mount, dev_g, gyro);
        motion_mount_apply(mount, dev_a, accel);
        bool still = st.still && st.gyro_bias_learned
                     && gyro[0] * gyro[0] + gyro[1] * gyro[1] + gyro[2] * gyro[2] < 9.0f;
        head_sample(gyro, accel, dt, still, (uint32_t)(now_us / 1000));
    }
}

esp_err_t imu_start(void)
{
    head_init();
    sugarat_imu_config_t cfg = sugarat_imu_default_config();
    cfg.sample_hz = 100;
    cfg.step_detection = false;
    esp_err_t err = sugarat_imu_start(&cfg);
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "IMU start failed: %s", esp_err_to_name(err));
        return err;
    }
    /* The fusion's task never touches flash: its stack can be in PSRAM (internal RAM is the
       display's). Priority as ear-motion's motion task, above the script and the screen. */
    if (xTaskCreatePinnedToCoreWithCaps(imu_task, "head", 4096, NULL, 6, NULL, tskNO_AFFINITY,
                                        MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT) != pdPASS)
        return ESP_ERR_NO_MEM;
    return ESP_OK;
}
