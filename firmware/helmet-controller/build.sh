#!/bin/bash
# Build the helmet controller (ESP32-C5) so it obeys this helmet's left ear badge.
#   firmware/helmet-controller/build.sh <left badge Wi-Fi STA MAC>
# The MAC goes into this build only (sdkconfig is not in git). Needs ESP-IDF 5.5.4 (export.sh
# sourced). Then: idf.py -C firmware/helmet-controller -p <port> flash monitor
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"
MAC="${1:?usage: build.sh <left badge MAC>}"
[[ "$MAC" =~ ^([0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}$ ]] || { echo "not a MAC: $MAC"; exit 1; }
MAC="$(echo "$MAC" | tr a-f A-F)"
cd "$HERE"
[ -f sdkconfig ] || idf.py set-target esp32c5
python3 - "$MAC" <<'PY'
import re, sys
s = open('sdkconfig').read()
s = re.sub(r'^CONFIG_HC_BADGE_MAC=.*$', 'CONFIG_HC_BADGE_MAC="%s"' % sys.argv[1], s, flags=re.M)
open('sdkconfig', 'w').write(s)
PY
idf.py build
