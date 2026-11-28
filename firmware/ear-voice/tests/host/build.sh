#!/bin/bash
# Builds the badge's Jarvis client for a PC: /tmp/badge_sim (cJSON from ESP-IDF, or a system copy).
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"; FW="$HERE/../.."
CJSON="${IDF_PATH:-$HOME/esp/esp-idf}/components/json/cJSON"
cc -O1 -g -Wall -Wextra -Wno-unused-parameter -fsanitize=address,undefined -pthread \
  -I"$FW/main/jarvis" -I"$CJSON" "$FW/main/jarvis/jv_ws.c" "$FW/main/jarvis/jv_client.c" "$FW/main/jarvis/jv_crypto.c" \
  "$FW/main/jarvis/jv_visor.c" "$FW/main/jarvis/jv_visor_link.c" "$FW/main/jarvis/jv_visor_status.c" "$HERE/fake_receiver.c" \
  "$CJSON/cJSON.c" "$HERE/jv_port_host.c" "$HERE/badge_sim.c" -o /tmp/badge_sim
