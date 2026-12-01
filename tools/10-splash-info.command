#!/bin/bash
# Read-only: how Splash (the Inkling LLM server) was started, its options for vision, and whether
# it currently accepts images. Writes logs/splash_info.log. Changes nothing.
cd "$(dirname "$0")/.."
export PATH="$HOME/.local/bin:$HOME/.homebrew/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
mkdir -p logs
{
  echo "== splash version"; splash --version 2>&1
  echo; echo "== running splash processes (command lines)"
  ps -axo pid=,args= | grep -i "[s]plash" | grep -v splash_info | cut -c1-1200
  echo; echo "== splash serve --help (vision related lines)"
  splash serve --help 2>&1 | grep -i -n -B1 -A3 "mmproj\|vision\|language-only\|image\|model-dir" | head -80
  echo; echo "== /v1/models"
  curl -s --max-time 5 http://127.0.0.1:8000/v1/models | head -c 2000; echo
  echo; echo "== vision projector files in the Hugging Face cache"
  find "$HOME/.cache/huggingface/hub" -maxdepth 6 -iname "*mmproj*" 2>/dev/null | head
  echo; echo "== free disk"; df -h "$HOME" | tail -1
} 2>&1 | tee logs/splash_info.log
echo; echo "(saved to logs/splash_info.log; you can close this window)"
