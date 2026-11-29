/* The left badge's IMU (QMI8658 through sugarat_imu, 100 Hz) feeding head.c. After
   sdgoods_touch_init() and sdgoods_hw_info_init(). SPDX-License-Identifier: Apache-2.0 */
#pragma once
#include "esp_err.h"
esp_err_t imu_start(void);
