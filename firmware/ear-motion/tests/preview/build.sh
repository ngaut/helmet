#!/bin/bash
# Builds the host preview: LVGL 8.3 (the project's copy) + the badge UI. Output: /tmp/badge_preview
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"; FW="$HERE/../.."
C="$FW/../common"; CJSON="${IDF_PATH:-$HOME/esp/esp-idf}/components/json/cJSON"; SRC=$(find "$C/lvgl/src" -name '*.c')
cc -O2 -w -DLV_CONF_KCONFIG_EXTERNAL_INCLUDE='"host_lv_conf_ext.h"' -DLV_CONF_SKIP \
  -I"$HERE" -I"$HERE/stub" -I"$C/lvgl" -I"$C/badge_face" -I"$C/app_data_store" -I"$FW/main" -I"$FW/main/apps" -I"$C/helmet_light/include" -I"$C/motion" -I"$CJSON" \
  $SRC "$C/sdgoods_board/fonts/si_yuan_black_icon_16.c" \
  "$FW/main/apps/ui_helloapp.c" "$C/badge_face/ui_face.c" "$HERE/preview.c" -lm -o /tmp/badge_preview
