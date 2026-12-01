#!/bin/bash
# Builds the two badge film programs from the firmware sources: /tmp/left_film, /tmp/right_film.
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"; FW="$HERE/../../../firmware"; HL="$FW/common/helmet_light"
WORK=$(mktemp -d)
(cd "$HL/assets" && for f in *.rgb565 *.bin; do ld -r -b binary -o "$WORK/${f%.*}_${f##*.}.o" "$f"; done)
LIGHT="$HL/helmet_light_draw.c $HL/lighting_art.c $HL/light_pixels.c $WORK/*.o"
build() {  # <name> <firmware> <stub dir> <film.c>
  local SRC; SRC=$(find "$FW/common/lvgl/src" -name '*.c')
  cc -O2 -w -DLV_CONF_KCONFIG_EXTERNAL_INCLUDE='"host_lv_conf_ext.h"' -DLV_CONF_SKIP \
    -I"$HERE/$3" -I"$FW/common/lvgl" -I"$FW/common/badge_face" -I"$FW/common/app_data_store" -I"$FW/$2/main" -I"$FW/$2/main/apps" -I"$FW/$2/main/jarvis" -I"$HL/include" -I"$FW/common/motion" -I"${IDF_PATH:-$HOME/esp/esp-idf}/components/json/cJSON" \
    $SRC "$FW/common/sdgoods_board/fonts/si_yuan_black_icon_16.c" \
    "$FW/$2/main/apps/ui_helloapp.c" "$FW/common/badge_face/ui_face.c" $LIGHT "$HERE/$4" -lm -o "/tmp/$1"
}
build left_film ear-voice stub_left left_film.c & P1=$!
build right_film ear-motion stub_right right_film.c & P2=$!
wait $P1; wait $P2
echo built /tmp/left_film /tmp/right_film
