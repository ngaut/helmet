#!/bin/bash
# Builds the host preview: LVGL 8.3 (the project's copy) + the badge UI. Output: /tmp/badge_preview
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"; FW="$HERE/../.."
SRC=$(find "$FW/components/lvgl/src" -name '*.c')
cc -O2 -w -DLV_CONF_KCONFIG_EXTERNAL_INCLUDE='"host_lv_conf_ext.h"' -DLV_CONF_SKIP \
  -I"$HERE" -I"$HERE/stub" -I"$FW/components/lvgl" -I"$FW/main" -I"$FW/main/apps" -I"$FW/../common/helmet_light/include" \
  $SRC "$FW/components/sdgoods_board/fonts/si_yuan_black_icon_16.c" \
  "$FW/main/apps/ui_helloapp.c" "$FW/main/apps/ui_face.c" "$HERE/preview.c" -lm -o /tmp/badge_preview
