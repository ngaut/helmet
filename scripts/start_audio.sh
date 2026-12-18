#!/usr/bin/env bash
# Start the ASR + TTS service: mlx-audio (OpenAI-compatible API, port 8001, localhost only).
# The first use of a model downloads it from Hugging Face (ASR ~1 GB, TTS ~2 GB).
set -e
cd "$(dirname "$0")/.."
source scripts/_venv.sh
make_venv .venv-audio "mlx-audio[server,stt,tts]==0.6.8"   # pinned: the API was checked against this version
exec .venv-audio/bin/mlx_audio.server --host 127.0.0.1 --port 8001 "$@"
