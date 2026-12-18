#!/bin/bash
# Rebuild the visor receiver (ESP32-C3 Super Mini) so the left ear badge may drive the visor.
#   firmware/visor-receiver/build.sh <left badge Wi-Fi STA MAC> [peer|additional|amoled]
# The MAC replaces one of the receiver's three controller slots (default: additional, the second
# Sugarat). The other two come from local/hardware.json ("visor_slots", private: not in git) when it
# has them, else they keep the esp32c3supermini defaults. The new list is kept there too, for
# 7-badge-inspect. Needs ESP-IDF 5.5.4 (export.sh sourced) and git. Output: dist/c3_dual_servo.bin,
# written with `idf.py -p <port> app-flash` from the printed build folder (app-flash keeps the
# receiver's saved angle and speed).
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"
MAC="${1:?usage: build.sh <left badge MAC> [peer|additional|amoled]}"
SLOT="${2:-additional}"
[[ "$MAC" =~ ^([0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}$ ]] || { echo "not a MAC: $MAC"; exit 1; }
MAC="$(echo "$MAC" | tr a-f A-F)"
case "$SLOT" in peer|additional|amoled) ;; *) echo "slot must be peer, additional or amoled"; exit 1 ;; esac
LOCAL="$HERE/../../local/hardware.json"
slot() { python3 -c 'import json,sys
try: print((json.load(open(sys.argv[1])).get("visor_slots") or {}).get(sys.argv[2], ""))
except Exception: print("")' "$LOCAL" "$1"; }
PEER="$(slot peer)"; ADDITIONAL="$(slot additional)"; AMOLED="$(slot amoled)"
case "$SLOT" in peer) PEER="$MAC" ;; additional) ADDITIONAL="$MAC" ;; amoled) AMOLED="$MAC" ;; esac
DEFS=()
[ -n "$PEER" ] && DEFS+=(-D SERVO_PEER_MAC="$PEER")
[ -n "$ADDITIONAL" ] && DEFS+=(-D SERVO_ADDITIONAL_PEER_MAC="$ADDITIONAL")
[ -n "$AMOLED" ] && DEFS+=(-D SERVO_AMOLED_PEER_MAC="$AMOLED")
WORK="$(mktemp -d)"
git clone -q https://github.com/JonahXplorer/esp32c3supermini.git "$WORK/src"
git -C "$WORK/src" checkout -q 28eb327
patch -d "$WORK/src" -p1 < "$HERE/idf-5.5.patch"          # ESP-IDF 5.5: esp_rom_uart.h
patch -d "$WORK/src" -p1 < "$HERE/slow-visor.patch"       # servo speed down to 5 (90 deg in 2 s)
idf.py -C "$WORK/src/esp32c3" "${DEFS[@]}" build
mkdir -p "$HERE/dist"
cp "$WORK/src/esp32c3/build/c3_dual_servo.bin" "$HERE/dist/"
(cd "$HERE/dist" && shasum -a 256 c3_dual_servo.bin > SHA256SUMS 2>/dev/null || sha256sum c3_dual_servo.bin > SHA256SUMS)
python3 - "$LOCAL" "$SLOT" "$MAC" <<'PY'
import json, os, sys
path, slot, mac = sys.argv[1:]
try:
    d = json.load(open(path))
except Exception:
    d = {}
d.setdefault("visor_slots", {})[slot] = mac
d.setdefault("visor_controllers", {})[mac.lower()] = f"left badge ({slot} slot)"
os.makedirs(os.path.dirname(path), exist_ok=True)
json.dump(d, open(path, "w"), indent=1)
PY
echo "Controllers: ${PEER:-default} (peer), ${ADDITIONAL:-default} (additional), ${AMOLED:-default} (amoled); kept in local/hardware.json"
echo "Built in $WORK/src/esp32c3 ; flash with: idf.py -C $WORK/src/esp32c3 -p <port> app-flash"
