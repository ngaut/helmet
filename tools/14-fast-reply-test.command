#!/bin/bash
# Read-only experiment: can Inkling answer Jarvis well when it skips its own reasoning?
# Sends about 120 short test requests to Splash (2-3 minutes). Writes logs/fast_reply.log.
cd "$(dirname "$0")/.."
export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$HOME/.homebrew/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
mkdir -p logs
source scripts/_venv.sh
make_venv .venv -r requirements.txt
ensure_config
PYTHONPATH="$PWD/server" .venv/bin/python -u -m jarvis.fastprobe --runs 4 2>&1 | tee logs/fast_reply.log
echo; echo "(saved to logs/fast_reply.log; you can close this window)"
