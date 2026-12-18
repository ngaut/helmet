#!/bin/bash
# Host tests for the helmet controller's visor drive, with the left badge's visor client.
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"; CORE="$HERE/../core"; VJ="$HERE/../../ear-voice/main/jarvis"
cc -O1 -g -Wall -Wextra -Werror -fsanitize=address,undefined -I"$CORE" -I"$VJ" \
  "$CORE/visor_ctl.c" "$CORE/sts_bus.c" "$VJ/jv_visor.c" "$HERE/test_visor_ctl.c" -lm -o /tmp/test_visor_ctl
/tmp/test_visor_ctl
