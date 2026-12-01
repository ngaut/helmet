#!/bin/bash
# Read-only: how busy the GPU is while Splash answers, alone and with four answers at once.
# Sends 6 short test questions to Splash (about one minute). Writes logs/gpu_usage.log.
cd "$(dirname "$0")/.."
export PATH="$HOME/.local/bin:$HOME/.homebrew/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
mkdir -p logs
{
  echo "== $(date)"
  sysctl -n machdep.cpu.brand_string
  python3 -u scripts/gpu_probe.py
  echo; echo "== Splash decode/prefill totals after the probe"
  curl -s --max-time 5 http://127.0.0.1:8000/status | python3 -c '
import json, sys
s = json.load(sys.stdin)
print(json.dumps(s.get("model_timing"), indent=1))
print("batch width:", s.get("memory_plan", {}).get("budget", {}).get("maximum_batch_width"))'
} 2>&1 | tee logs/gpu_usage.log
echo; echo "(saved to logs/gpu_usage.log; you can close this window)"
