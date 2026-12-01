#!/bin/bash
# Vision check: can the LLM read a test picture, and does the Mac camera work?
# The first run makes macOS ask whether Terminal may use the camera: click Allow.
cd "$(dirname "$0")/.."
export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$HOME/.homebrew/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
mkdir -p logs
scripts/check.sh --vision 2>&1 | tee logs/vision.log; echo; echo "(you can close this window)"
