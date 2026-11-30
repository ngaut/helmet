#!/bin/bash
# Jarvis's LLM on a Mac with 16 GB, in place of Splash (15-splash-fast.command): llama.cpp's
# llama-server with the small model in config.toml's [llm] model (24-small-mac-setup.command sets it;
# default Qwen3.5-4B, unsloth UD-Q4_K_XL, about 3 GB with its vision projector), on port 8000.
# Installs llama.cpp with Homebrew if missing; the first run downloads the model. Its thinking is
# turned off per request ([llm] extra), so other apps may still use it with thinking.
# Keeps running in this window (log: logs/llama.log). Close the window to stop it.
cd "$(dirname "$0")"
export PATH="$HOME/.local/bin:$HOME/.homebrew/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
mkdir -p logs
MODEL=$(sed -n '/^\[llm\]/,/^\[/s/^model *= *"\([^"]*\)".*/\1/p' config.toml 2>/dev/null | head -1)
MODEL="${MODEL:-unsloth/Qwen3.5-4B-GGUF:UD-Q4_K_XL}"
case "$MODEL" in *Inkling*) echo "config.toml's model is $MODEL: that one runs on Splash (15-splash-fast.command)."; exit 1 ;; esac
if curl -s --max-time 2 http://127.0.0.1:8000/health >/dev/null; then
  echo "Something already answers on port 8000 (Splash?). Stop it first."; exit 1
fi
command -v llama-server >/dev/null || { echo "Installing llama.cpp (Homebrew)..."; brew install llama.cpp || exit 1; }
echo "Model: $MODEL (the first start downloads it)"
llama-server -hf "$MODEL" --host 127.0.0.1 --port 8000 --jinja -c 32768 2>&1 | tee -a logs/llama.log
