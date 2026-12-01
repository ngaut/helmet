#!/bin/bash
# Records the product film's conversation: a simulated helmet talking to the real assistant
# (its own server on port 8775, named Vega). Needs the speech service and Splash running.
# Takes about 5 minutes; results in sim/studio_out/<time>/. Keep the Mac awake meanwhile.
cd "$(dirname "$0")/.."
export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$HOME/.homebrew/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
source scripts/_venv.sh
make_venv .venv -r requirements.txt
ensure_config
mkdir -p logs
.venv/bin/python sim/studio/record.py --takes 3 2>&1 | tee logs/studio.log
echo; echo "(you can close this window)"
