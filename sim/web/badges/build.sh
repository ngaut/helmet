#!/bin/bash
# Builds the two badges for the web simulator from the firmware sources:
#   server/jarvis/sim_web/left.wasm, right.wasm (badges), turret.wasm (the crown turret's own
#   Jarvis node: firmware/turret/core)
# Needs Zig's C compiler (pip install ziglang): wasm32-wasi libc, reactor modules with no imports
# other than the page's "sim" functions and a few WASI ones the page stubs; and Binaryen's
# wasm-opt (npm install binaryen, or WASM_OPT=...) for the left badge's Asyncify pass.
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"; ROOT="$HERE/../../.."; FW="$ROOT/firmware"; HL="$FW/common/helmet_light"
OUT="$ROOT/server/jarvis/sim_web"
CJSON="${IDF_PATH:-$HOME/esp/esp-idf}/components/json/cJSON"
CC="${ZIGCC:-python3 -m ziglang cc}"
WASM_OPT="${WASM_OPT:-npx --prefix /tmp/wopt wasm-opt}"
WORK=$(mktemp -d); trap 'rm -rf "$WORK"' EXIT

# The lighting art: the same .rgb565/.bin assets the badge links, as C arrays with the symbol
# names `ld -r -b binary` gives them (wasm-ld has no binary input).
for f in "$HL"/assets/*.rgb565 "$HL"/assets/*.bin; do
  b=$(basename "$f"); sym="_binary_${b//[^A-Za-z0-9]/_}"
  python3 - "$f" "$sym" > "$WORK/${b//./_}.c" <<'PY'
import sys
data = open(sys.argv[1], "rb").read(); s = sys.argv[2]
print("#include <stddef.h>")
print(f"const unsigned char {s}_start[{len(data) + 1}] __attribute__((aligned(4))) = {{")
for i in range(0, len(data), 24):
    print(",".join(str(b) for b in data[i:i + 24]) + ",")
print("0};")
PY
done
ASSETS=$(ls "$WORK"/*.c)
LIGHT="$HL/helmet_light.c $HL/helmet_light_draw.c $HL/lighting_art.c $HL/light_pixels.c $HL/lighting_sync.c $HL/reactor_transition.c"

build() {  # <name> <firmware> <stub dir> <glue.c> <out.wasm> <extra sources...>
  local name=$1 fwd=$2 stub=$3 glue=$4 out=$5; shift 5
  local SRC; SRC=$(find "$FW/$fwd/components/lvgl/src" -name '*.c')
  $CC -target wasm32-wasi -mexec-model=reactor -O2 ${STRIP--s} -w -Wl,-z,stack-size=1048576 \
    -DLV_CONF_KCONFIG_EXTERNAL_INCLUDE='"host_lv_conf_ext.h"' -DLV_CONF_SKIP \
    -I"$HERE/$stub" -I"$HERE" -I"$FW/$fwd/components/lvgl" -I"$FW/$fwd/main" -I"$FW/$fwd/main/apps" \
    -I"$FW/$fwd/main/jarvis" -I"$FW/ear-voice/main/jarvis" -I"$HL/include" -I"$CJSON" \
    $SRC "$FW/$fwd/components/sdgoods_board/fonts/si_yuan_black_icon_16.c" \
    "$FW/$fwd/main/apps/ui_helloapp.c" "$FW/$fwd/main/apps/ui_face.c" $LIGHT $ASSETS \
    "$HERE/sim_port.c" "$HERE/$glue" "$@" -o "$out"
}
mkdir -p "$OUT"
VJ="$FW/ear-voice/main/jarvis"
# The firmware's Jarvis client (left badge and turret): jv_client.c unchanged, its UDP
# discovery calls pointed at sim_net.c by a forced include (only in that file). Both modules then
# get Asyncify, so their blocking waits (sleep, WebSocket open and receive, the key from the page)
# return to the page.
$CC -target wasm32-wasi -O2 -w -c -include "$HERE/sim_net.h" -I"$VJ" -I"$HERE/stub_left" -I"$CJSON" \
  "$VJ/jv_client.c" -o "$WORK/jv_client.o"
asyncify() {  # <in.wasm> <out.wasm> <entry export>
  $WASM_OPT "$1" --enable-bulk-memory --enable-sign-ext --enable-mutable-globals \
    --enable-nontrapping-float-to-int --asyncify \
    --pass-arg=asyncify-imports@sim.sleep_ms,sim.ws_wait,sim.ws_wait_open,sim.key_load \
    --pass-arg=asyncify-ignore-indirect --pass-arg=asyncify-addlist@"$3" \
    -O2 --strip-debug --strip-producers -o "$2"
}
left() {
  STRIP= build left ear-voice stub_left left_badge.c "$WORK/left.wasm" "$FW/ear-voice/main/voice.c" "$WORK/jv_client.o" \
    "$VJ/jv_crypto.c" "$VJ/jv_visor.c" "$VJ/jv_visor_link.c" "$VJ/jv_visor_status.c" "$HERE/sim_jv_port.c" "$HERE/sim_ws.c" "$HERE/sim_net.c" \
    "$HERE/sim_receiver.c" "$CJSON/cJSON.c"
  asyncify "$WORK/left.wasm" "$OUT/left.wasm" left_net_start
}
TC="$FW/common/turret_ctl"
TN="$FW/turret/core"
MO="$FW/ear-motion/main"
turret() {  # firmware/turret/core + turret_ctl + the IMU fusion + the firmware's Jarvis client
  $CC -target wasm32-wasi -mexec-model=reactor -O2 -Wall -Wextra -Wno-unused-parameter -Wl,-z,stack-size=1048576 \
    -I"$HERE" -I"$HERE/stub_left" -I"$VJ" -I"$TN/include" -I"$TC/include" -I"$MO" -I"$CJSON" \
    "$TN/turret_node.c" "$TN/turret_imu.c" "$TC/turret_ctl.c" "$MO/motion_fusion.c" "$VJ/jv_visor_status.c" "$WORK/jv_client.o" \
    "$VJ/jv_crypto.c" "$HERE/sim_jv_port.c" "$HERE/sim_ws.c" "$HERE/sim_net.c" "$HERE/sim_port.c" \
    "$HERE/turret_wasm.c" "$CJSON/cJSON.c" -o "$WORK/turret.wasm"
  asyncify "$WORK/turret.wasm" "$OUT/turret.wasm" tn_net_start
}
left &
build right ear-motion stub_right right_badge.c "$OUT/right.wasm" "$FW/ear-motion/main/motion_fusion.c" "$FW/ear-motion/main/motion_gesture.c" &
turret &
wait %1 && wait %2 && wait %3
rm -f "$OUT/mainboard.wasm"
ls -la "$OUT"/left.wasm "$OUT"/right.wasm "$OUT"/turret.wasm
