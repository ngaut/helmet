#!/bin/bash
# Host tests for the visor status broadcast (the turret's interlock) and the head pose broadcast, with the badge's visor
# client and the helmet controller as the web simulator runs it.
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"; FW="$HERE/../.."; SIM="$HERE/../../../../sim/web/badges"
cc -O1 -g -Wall -Wextra -Werror -fsanitize=address,undefined -I"$FW/main/jarvis" -I"$SIM" -I"$FW/../helmet-controller/core" \
  "$FW/main/jarvis/jv_visor.c" "$FW/main/jarvis/jv_visor_status.c" "$FW/main/jarvis/jv_head_pose.c" "$SIM/sim_controller.c" "$FW/../helmet-controller/core/visor_ctl.c" "$FW/../helmet-controller/core/turret_pwr.c" "$HERE/test_visor_status.c" \
  -lm -o /tmp/test_visor_status
/tmp/test_visor_status
