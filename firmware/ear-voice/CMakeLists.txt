# Copyright (c) 2026 SDGOODS. SPDX-License-Identifier: Apache-2.0
# Modified by Sugarat: a named, version-pinned product application.
cmake_minimum_required(VERSION 3.16)
# Shared with the right-ear badge (firmware/common): the platform (sdgoods_board, LVGL, the launcher,
# the IMU), the face, the data store and the reactor side lighting; and the badge's own Lua scripts.
set(_C "${CMAKE_CURRENT_LIST_DIR}/../common")
set(EXTRA_COMPONENT_DIRS "${_C}/sdgoods_board" "${_C}/sdgoods_launcher" "${_C}/lvgl" "${_C}/jpegenc" "${_C}/sugarat_imu"
    "${_C}/badge_face" "${_C}/app_data_store" "${_C}/helmet_light" "${_C}/motion"
    "${_C}/lua" "${_C}/badge_script" "${_C}/media")
include($ENV{IDF_PATH}/tools/cmake/project.cmake)
# cJSON recurses about 64 bytes of stack a level (Xtensa, -Og); the default limit of 1000 levels
# would let a deep message overflow the 8 KB network task. Nothing the badge exchanges nests past ~10.
idf_build_set_property(COMPILE_DEFINITIONS "CJSON_NESTING_LIMIT=32" APPEND)
project(helmet_ear_voice)
