#!/bin/bash
# Give Inkling-2-Mini its eyes: Splash 1.7.2 serves Inkling as text only; 1.7.3 adds its vision
# tower and downloads the 0.64 GB projector at the next start. This script asks before each step:
#   1. (optional) remove the half-downloaded Qwen3.5-9B vision model and its venv from earlier today
#   2. stop the running Splash (like Ctrl+C), brew upgrade splash to 1.7.3, start it again with
#      the same model ([llm] model in config.toml) and port as before
# Splash then keeps running in this window (log: logs/splash.log), started as 15-splash-fast.command
# starts it. Close the window to stop it.
cd "$(dirname "$0")/.."
export PATH="$HOME/.local/bin:$HOME/.homebrew/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
mkdir -p logs
MODEL=$(sed -n '/^\[llm\]/,/^\[/s/^model *= *"\([^"]*\)".*/\1/p' config.toml 2>/dev/null | head -1)
MODEL="${MODEL:-nokeepai/Inkling-2-Mini-Prime-GGUF:Q4_K_M}"
ask() { read -r -p "$1 [y/N] " a; [[ "$a" == "y" || "$a" == "Y" ]]; }

echo "Splash now: $(splash --version 2>&1)"
echo "Free disk:  $(df -h "$HOME" | awk 'NR==2 {print $4}')"
echo

QWEN="$HOME/.cache/huggingface/hub/models--mlx-community--Qwen3.5-9B-4bit"
if [ -e "$QWEN" ] || [ -e .venv-vision ]; then
  echo "Left over from the separate vision model (not needed any more):"
  [ -e "$QWEN" ] && du -sh "$QWEN"
  [ -e .venv-vision ] && du -sh .venv-vision
  if ask "Remove them?"; then rm -rf "$QWEN" .venv-vision && echo "removed"; fi
  echo "Free disk:  $(df -h "$HOME" | awk 'NR==2 {print $4}')"
  echo
fi

echo "Next: stop Splash on port 8000, upgrade it with Homebrew, start it again:"
echo "  splash serve --model $MODEL"
echo "Inkling is unavailable for a few minutes. The first start downloads the 0.64 GB projector."
ask "Go ahead?" || { echo "Nothing changed."; exit 0; }

PIDS=$(ps -axo pid=,args= | grep "[s]erver.server" | grep -- "--port 8000" | awk '{print $1}')
if [ -n "$PIDS" ]; then
  echo "Stopping Splash ($PIDS)..."
  kill -INT $PIDS
  for i in $(seq 1 60); do
    sleep 1
    ps -p $PIDS >/dev/null 2>&1 || break
  done
  ps -p $PIDS >/dev/null 2>&1 && { echo "Splash did not stop; stop it with Ctrl+C in its window and run this again."; exit 1; }
fi

echo "Upgrading Splash..."
if brew update && brew upgrade splash; then
  brew cleanup splash >/dev/null 2>&1
else
  echo "The upgrade failed; starting the version that is installed so Inkling is back."
fi
echo "Splash now: $(splash --version 2>&1)"
echo
echo "Starting Inkling. Look for the start banner: it must not say \"language only\"."
# Same options as 15-splash-fast.command: Jarvis's chat template and no idle release.
splash serve --model "$MODEL" --chat-template-file "$PWD/server/jarvis/templates/inkling2_jarvis.jinja" \
  --idle-release off 2>&1 | tee -a logs/splash.log
