#!/bin/bash
# Opens the web simulator in Chrome: both badges running their firmware (WebAssembly), the helmet
# in 3D and a live conversation with Jarvis. Start Jarvis first (3-jarvis-server.command).
cd "$(dirname "$0")"
URL="http://127.0.0.1:8765/sim/"
if ! curl -s -o /dev/null --max-time 2 "$URL"; then
  echo "Jarvis is not running on this Mac. Start 3-jarvis-server.command first."
  read -r -p "Press Enter to close." _
  exit 1
fi
open -a "Google Chrome" "$URL" 2>/dev/null || open "$URL"
