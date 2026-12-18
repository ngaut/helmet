#!/bin/bash
# Builds and runs the helmet_light host test (portable C, the same files the badges build).
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"; C="$HERE/.."
cc -std=c11 -O1 -g -Wall -Wextra -Werror -fsanitize=address,undefined -I"$C/include" \
  "$HERE/test_helmet_light.c" "$C/helmet_light.c" "$C/lighting_sync.c" "$C/reactor_transition.c" \
  -o /tmp/test_helmet_light
/tmp/test_helmet_light
