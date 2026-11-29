# Copyright (c) 2026 SDGOODS. SPDX-License-Identifier: Apache-2.0
# Modified by Sugarat: a named, version-pinned product application.
cmake_minimum_required(VERSION 3.16)
# The reactor side lighting shared with the left-ear badge.
set(EXTRA_COMPONENT_DIRS "${CMAKE_CURRENT_LIST_DIR}/../common/helmet_light" "${CMAKE_CURRENT_LIST_DIR}/../common/motion")
include($ENV{IDF_PATH}/tools/cmake/project.cmake)
project(helmet_ear_motion)
