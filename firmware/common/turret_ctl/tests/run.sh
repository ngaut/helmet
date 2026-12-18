#!/bin/bash
# Host tests for turret_ctl.
set -e
cd "$(dirname "$0")/.."
cc -O1 -g -Wall -Wextra -Werror -fsanitize=address,undefined -Iinclude turret_ctl.c tests/test_turret_ctl.c -lm -o /tmp/test_turret_ctl
/tmp/test_turret_ctl
