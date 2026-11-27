#!/bin/bash
# Builds the two badge film programs from the firmware sources: /tmp/left_film, /tmp/right_film.
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"; FW="$HERE/../../../firmware"; HL="$FW/common/helmet_light"
WORK=$(mktemp -d)
(cd "$HL/assets" && for f in *.rgb565 *.bin; do ld -r -b binary -o "$WORK/${f%.*}_${f##*.}.o" "$f"; done)
LIGHT="$HL/helmet_light_draw.c $HL/lighting_art.c $HL/light_pixels.c $WORK/*.o"
build() {  # <name> <firmware> <stub dir> <film.c>
  local SRC; SRC=$(find "$FW/$2/components/lvgl/src" -name '*.c')
  cc -O2 -w -DLV_CONF_KCONFIG_EXTERNAL_INCLUDE='"host_lv_conf_ext.h"' -DLV_CONF_SKIP \
    -I"$HERE/$3" -I"$FW/$2/components/lvgl" -I"$FW/$2/main" -I"$FW/$2/main/apps" -I"$FW/$2/main/jarvis" -I"$HL/include" \
    $SRC "$FW/$2/components/sdgoods_board/fonts/si_yuan_black_icon_16.c" \
    "$FW/$2/main/apps/ui_helloapp.c" "$FW/$2/main/apps/ui_face.c" $LIGHT "$HERE/$4" -lm -o "/tmp/$1"
}
build left_film ear-voice stub_left left_film.c &
build right_film ear-motion stub_right right_film.c &
wait
echo built /tmp/left_film /tmp/right_film
