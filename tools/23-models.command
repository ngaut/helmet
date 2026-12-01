#!/bin/bash
# Read-only: the models on this Mac and their sizes (Splash's models, the Hugging Face cache,
# Ollama and LM Studio if present), and which ones Jarvis uses now. -> logs/models.log
cd "$(dirname "$0")/.."
export PATH="$HOME/.local/bin:$HOME/.homebrew/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
mkdir -p logs
exec > >(tee logs/models.log) 2>&1
echo "=== $(date '+%Y-%m-%d %H:%M:%S') models"
echo "--- in use (config.toml)"
grep -E '^\[(llm|asr|tts|vision)\]|^model *=' config.toml
echo "--- Splash: $(splash --version 2>&1)"
splash --help 2>&1 | grep -iE "^ +(list|ls|rm|remove|delete|models|prune|gc)\b" || true
for d in "$HOME/Library/Application Support/Splash/models"/*/*; do [ -e "$d" ] && du -sh "$d"; done
for d in "$HOME/Library/Application Support/Splash/models"/*/*; do
  [ -d "$d" ] && { echo "  $d:"; find "$d" -maxdepth 2 \( -name "*.gguf" -o -name "*.safetensors" \) -exec ls -lh {} \; | awk '{print "    " $5, $NF}'; }
done
echo "--- Hugging Face cache"
for d in "$HOME/.cache/huggingface/hub"/models--*; do [ -e "$d" ] && du -sh "$d"; done
echo "--- other"
for d in "$HOME/.ollama/models" "$HOME/.lmstudio/models" "$HOME/.cache/lm-studio/models"; do [ -e "$d" ] && du -sh "$d"; done
df -h "$HOME" | tail -1
echo "Done. You can close this window."
