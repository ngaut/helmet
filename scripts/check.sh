#!/usr/bin/env bash
# Self-check: LLM (incl. tool calling), TTS, ASR and their latencies. --vision: only the camera and the test picture.
set -e
cd "$(dirname "$0")/.."
source scripts/_venv.sh
make_venv .venv -r requirements.txt
ensure_config
export PYTHONPATH="$PWD/server"
exec .venv/bin/python -m jarvis.check "$@"
