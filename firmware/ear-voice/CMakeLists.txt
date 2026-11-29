# Copyright (c) 2026 SDGOODS. SPDX-License-Identifier: Apache-2.0
# Modified by Sugarat: a named, version-pinned product application.
cmake_minimum_required(VERSION 3.16)
# The reactor side lighting shared with the right-ear badge.
set(EXTRA_COMPONENT_DIRS "${CMAKE_CURRENT_LIST_DIR}/../common/helmet_light" "${CMAKE_CURRENT_LIST_DIR}/../common/lua"
    "${CMAKE_CURRENT_LIST_DIR}/../common/badge_script" "${CMAKE_CURRENT_LIST_DIR}/../common/motion" "${CMAKE_CURRENT_LIST_DIR}/../common/media"
    "${CMAKE_CURRENT_LIST_DIR}/../ear-motion/components/sugarat_imu")   # (the platform's IMU component lives with ear-motion)
include($ENV{IDF_PATH}/tools/cmake/project.cmake)
# cJSON recurses about 64 bytes of stack a level (Xtensa, -Og); the default limit of 1000 levels
# would let a deep message overflow the 8 KB network task. Nothing the badge exchanges nests past ~10.
idf_build_set_property(COMPILE_DEFINITIONS "CJSON_NESTING_LIMIT=32" APPEND)
project(helmet_ear_voice)
