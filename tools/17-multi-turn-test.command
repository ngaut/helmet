#!/bin/bash
# Read-only experiment: in longer conversations, does Inkling add reasoning of its own after our thought?
# Three thoughts x two 8-turn conversations (about a minute). Writes logs/multi_turn.log.
cd "$(dirname "$0")/.."
export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$HOME/.homebrew/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
mkdir -p logs
source scripts/_venv.sh
make_venv .venv -r requirements.txt
ensure_config
PYTHONPATH="$PWD/server" .venv/bin/python -u -m jarvis.fastprobe --multi 2>&1 | tee logs/multi_turn.log
echo; echo "(saved to logs/multi_turn.log; you can close this window)"
