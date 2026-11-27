#!/usr/bin/env bash
# Start the vision model service: mlx-vlm (OpenAI-compatible API, port 8002, localhost only).
# The first start downloads the model from Hugging Face (Qwen3.5-9B 4-bit, about 6 GB).
set -e
cd "$(dirname "$0")/.."
source scripts/_venv.sh
MODEL="${VISION_MODEL:-mlx-community/Qwen3.5-9B-4bit}"
make_venv .venv-vision "mlx-vlm==0.8.1"     # pinned: the API was checked against this version
exec .venv-vision/bin/mlx_vlm.server --host 127.0.0.1 --port 8002 --model "$MODEL" "$@"
