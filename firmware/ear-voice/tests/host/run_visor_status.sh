#!/bin/bash
# Host tests for the visor status broadcast (the turret's interlock), with the real visor controller
# and the web simulator's receiver model.
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"; FW="$HERE/../.."; SIM="$HERE/../../../../sim/web/badges"
cc -O1 -g -Wall -Wextra -Werror -fsanitize=address,undefined -I"$FW/main/jarvis" -I"$SIM" \
  "$FW/main/jarvis/jv_visor.c" "$FW/main/jarvis/jv_visor_status.c" "$SIM/sim_receiver.c" "$HERE/test_visor_status.c" \
  -o /tmp/test_visor_status
/tmp/test_visor_status
