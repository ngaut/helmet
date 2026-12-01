#!/bin/bash
# Read-only: what Splash reports about itself right now, including whether the Neural Engine
# (ane_ffn) is used for the loaded model. Writes logs/splash_status.log. Changes nothing.
cd "$(dirname "$0")/.."
export PATH="$HOME/.local/bin:$HOME/.homebrew/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
mkdir -p logs
{
  echo "== splash version"; splash --version 2>&1
  echo; echo "== running splash processes (command lines)"
  ps -axo pid=,args= | grep -i "[s]plash serve" | cut -c1-1200
  echo; echo "== splash serve --help (Neural Engine and draft lines)"
  splash serve --help 2>&1 | grep -i -n -B1 -A3 "ane\b\|neural\|draft\|specul" | head -60
  echo; echo "== /status"
  curl -s --max-time 5 http://127.0.0.1:8000/status | python3 -m json.tool 2>&1 | head -400
} 2>&1 | tee logs/splash_status.log
echo; echo "(saved to logs/splash_status.log; you can close this window)"
