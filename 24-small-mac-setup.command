#!/bin/bash
# Set up this folder on a Mac with 16 GB of memory to run its own Jarvis with a smaller Inkling:
# IQ2_M (11.2 GB) instead of Q4_K_M (17.8 GB, too big for 16 GB). It is lossy: its model page says
# it solved all its debugging tasks but wrote no code in 5.6% of turns (Q4_K_M: 0%).
# Asks before each change:
#   1. config.toml: [llm] model -> Inkling-2-Mini-Prime IQ2_M, history_tokens 8000 (less memory for
#      the conversation). The old file is kept as config.toml.bak.
#   2. let the GPU use up to 13 GB of the 16 (macOS allows about 10.7 GB by default, less than the
#      model): sudo sysctl iogpu.wired_limit_mb=13312. Until the Mac restarts: run this again then.
# Then start, each in its own window: 15-splash-fast.command (downloads 11.2 GB the first time),
# 1-speech-service.command (downloads ~3 GB the first time), 3-jarvis-server.command.
cd "$(dirname "$0")"
export PATH="$HOME/.local/bin:$HOME/.homebrew/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
MODEL="nokeepai/Inkling-2-Mini-Prime-GGUF:IQ2_M"
ask() { read -r -p "$1 [y/N] " a; [[ "$a" == "y" || "$a" == "Y" ]]; }

MEM_GB=$(( $(sysctl -n hw.memsize) / 1073741824 ))
echo "This Mac: $(sysctl -n machdep.cpu.brand_string), ${MEM_GB} GB, $(df -h "$HOME" | awk 'NR==2 {print $4}') free on disk"
[ "$(uname -m)" = "arm64" ] || { echo "Jarvis needs an Apple silicon Mac (M1 or later). Stopping."; exit 1; }
command -v splash >/dev/null || echo "Splash is not installed yet: brew install incoai/tap/splash"
command -v uv >/dev/null || command -v python3.12 >/dev/null || echo "Python 3.11+ is not installed yet: brew install python@3.12 uv"
echo

if [ ! -f config.toml ]; then
  KEY=$(python3 -c 'import secrets; print(secrets.token_urlsafe(12))')
  sed "s/device_key = \"change-me\"/device_key = \"$KEY\"/" config.example.toml > config.toml
  echo "Created config.toml (device key: $KEY)"
fi
NOW=$(sed -n '/^\[llm\]/,/^\[/s/^model *= *"\([^"]*\)".*/\1/p' config.toml | head -1)
echo "Inkling in config.toml now: $NOW"
if [ "$NOW" = "$MODEL" ]; then
  echo "Already the small one."
elif ask "1. Use $MODEL (11.2 GB) and remember 8000 tokens of the conversation?"; then
  cp config.toml config.toml.bak
  python3 - "$MODEL" <<'EOF'
import re, sys
model = sys.argv[1]
text = open("config.toml").read()
head, sep, rest = text.partition("[llm]")
body, nxt, tail = rest.partition("\n[")
body = re.sub(r'(?m)^model *= *"[^"]*"', f'model = "{model}"   # 16 GB Mac: 24-small-mac-setup.command', body, count=1)
body = re.sub(r'(?m)^history_tokens *= *\d+', 'history_tokens = 8000', body, count=1)
open("config.toml", "w").write(head + sep + body + nxt + tail)
EOF
  sed -n '/^\[llm\]/,/^\[/p' config.toml | grep -E '^(model|history_tokens) *='
fi
echo

LIMIT=$(sysctl -n iogpu.wired_limit_mb 2>/dev/null)
echo "GPU memory limit now: ${LIMIT:-0} MB (0 = the macOS default, about 2/3 of the memory)"
if [ "$MEM_GB" -le 24 ] && [ "${LIMIT:-0}" -lt 13312 ]; then
  if ask "2. Let the GPU use up to 13 GB until the next restart (asks for your password)?"; then
    sudo sysctl iogpu.wired_limit_mb=13312
  fi
fi
echo
echo "Next, each in its own window: 15-splash-fast.command, 1-speech-service.command, 3-jarvis-server.command."
echo "Close other apps (browsers especially): the model, speech and macOS share the 16 GB."
read -n 1 -s -r -p "Press any key to close."
