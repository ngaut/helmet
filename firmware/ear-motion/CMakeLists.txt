# Copyright (c) 2026 SDGOODS. SPDX-License-Identifier: Apache-2.0
# Modified by Sugarat: a named, version-pinned product application.
cmake_minimum_required(VERSION 3.16)
# Shared with the left-ear badge (firmware/common): the platform (sdgoods_board, LVGL, the launcher,
# the IMU), the face, the data store and the reactor side lighting.
set(_C "${CMAKE_CURRENT_LIST_DIR}/../common")
set(EXTRA_COMPONENT_DIRS "${_C}/sdgoods_board" "${_C}/sdgoods_launcher" "${_C}/lvgl" "${_C}/jpegenc" "${_C}/sugarat_imu"
    "${_C}/badge_face" "${_C}/app_data_store" "${_C}/helmet_light" "${_C}/motion")
include($ENV{IDF_PATH}/tools/cmake/project.cmake)
project(helmet_ear_motion)
