#!/bin/bash
# Host tests for the turret's IMU calibration (turret_imu.c).
set -e
cd "$(dirname "$0")/.."
cc -O1 -g -Wall -Wextra -Werror -fsanitize=address,undefined -Iinclude turret_imu.c tests/test_turret_imu.c -lm \
  -o /tmp/test_turret_imu
/tmp/test_turret_imu
