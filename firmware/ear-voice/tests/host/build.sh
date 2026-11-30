#!/bin/bash
# Builds the badge's Jarvis client for a PC: /tmp/badge_sim (cJSON from ESP-IDF, or a system copy),
# with the badge's Lua scripting (script.c, firmware/common/badge_script, firmware/common/lua).
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"; FW="$HERE/../.."; COMMON="$FW/../common"
CJSON="${IDF_PATH:-$HOME/esp/esp-idf}/components/json/cJSON"
SAN="-fsanitize=address,undefined"
O=/tmp/badge_sim_lua_b; mkdir -p "$O"
for f in "$COMMON"/lua/*.c; do                       # Lua itself: built once, its warnings are not ours
  o="$O/$(basename "$f" .c).o"; [ "$o" -nt "$f" ] || cc -O1 -g -w $SAN -DLUAI_MAXCCALLS=40 -DLUA_BADGE -I"$COMMON/lua" -c "$f" -o "$o"
done
cc -O1 -g -Wall -Wextra -Wno-unused-parameter $SAN -pthread -DLUAI_MAXCCALLS=40 -DLUA_BADGE \
  -I"$FW/main/jarvis" -I"$FW/main" -I"$CJSON" -I"$COMMON/badge_script/include" -I"$COMMON/lua" -I"$COMMON/motion" -I"$COMMON/media" \
  "$FW/main/jarvis/jv_ws.c" "$FW/main/jarvis/jv_client.c" "$FW/main/jarvis/jv_crypto.c" \
  "$FW/main/jarvis/jv_visor.c" "$FW/main/jarvis/jv_visor_link.c" "$FW/main/jarvis/jv_visor_status.c" "$HERE/fake_receiver.c" \
  "$FW/main/script.c" "$FW/main/apps.c" "$FW/main/jarvis/jv_app_fs.c" "$COMMON/badge_script/badge_script.c" \
  "$COMMON/media/media_image.c" "$COMMON/media/media_sound.c" "$COMMON/media/media_video.c" "$COMMON/media/tjpgd.c" \
  "$FW/main/head.c" "$COMMON/motion/motion_fusion.c" "$COMMON/motion/motion_gesture.c" \
  "$CJSON/cJSON.c" "$HERE/jv_port_host.c" "$HERE/badge_sim.c" "$O"/*.o -lm -o /tmp/badge_sim
