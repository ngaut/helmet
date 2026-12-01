#!/bin/bash
# Read-only: where Jarvis's next prompt stops matching the previous one (Splash's cache). ~10 s.
# Writes logs/cache_diag.log.
cd "$(dirname "$0")/.."
export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$HOME/.homebrew/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
mkdir -p logs
source scripts/_venv.sh
make_venv .venv -r requirements.txt
ensure_config
PYTHONPATH="$PWD/server" .venv/bin/python -u -m jarvis.cachediag 2>&1 | tee logs/cache_diag.log
echo; echo "(saved to logs/cache_diag.log; you can close this window)"
