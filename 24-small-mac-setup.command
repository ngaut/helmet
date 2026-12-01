#!/bin/bash
# Set up this folder on a Mac with 16 GB of memory to run its own Jarvis with a smaller model
# (Inkling Q4_K_M, 17.8 GB, is too big for 16 GB). Choices:
#   0. Qwen3.5-4B (unsloth UD-Q4_K_XL, about 3 GB with its vision projector), on llama.cpp's
#      llama-server (26-small-model-server.command) with its thinking off: a different, much smaller
#      model that leaves room for everything else (25-small-model-ab-test.command compares it)
# Smaller Inklings, all lossy (sizes and numbers from the model pages; "same top token": how often
# it picks the full model's next word):
#   1. unsloth Inkling-2-Mini UD-Q2_K_XL   9.1 GB  same top token 91.6% (Q4: 97.9%)  fits macOS's
#      default GPU limit; the original Inkling, without Prime's fix against thinking loops
#   2. unsloth Inkling-2-Mini UD-IQ3_XXS  11.7 GB  94.7%; needs step 2
#   3. Inkling-2-Mini-Prime IQ2_M          11.2 GB  no code written in 5.6% of its test turns; step 2
#   4. unsloth Inkling-2-Mini UD-IQ1_M     8.0 GB  90.2%: the smallest that is still usable
#   5. no local model: a cloud service (any OpenAI-compatible one; [llm] provider = "cloud"). Its key
#      goes in the environment (JARVIS_LLM_API_KEY, e.g. in ~/.zprofile), never in a file here.
# Asks before each change:
#   1. config.toml: [llm] model -> the choice, history_tokens 8000 (less memory for the
#      conversation). The old file is kept as config.toml.bak.
#   2. let the GPU use up to 13 GB of the 16 (macOS allows about 10.7 GB by default, less than the
#      model): sudo sysctl iogpu.wired_limit_mb=13312. Until the Mac restarts: run this again then.
# Then start, each in its own window: 15-splash-fast.command (downloads the model the first time),
# 1-speech-service.command (downloads ~3 GB the first time), 3-jarvis-server.command.
cd "$(dirname "$0")"
export PATH="$HOME/.local/bin:$HOME/.homebrew/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
ask() { read -r -p "$1 [y/N] " a; [[ "$a" == "y" || "$a" == "Y" ]]; }

MEM_GB=$(( $(sysctl -n hw.memsize) / 1073741824 ))
echo "This Mac: $(sysctl -n machdep.cpu.brand_string), ${MEM_GB} GB, $(df -h "$HOME" | awk 'NR==2 {print $4}') free on disk"
[ "$(uname -m)" = "arm64" ] || { echo "Jarvis needs an Apple silicon Mac (M1 or later). Stopping."; exit 1; }
CHIP=$(sysctl -n machdep.cpu.brand_string)
OLD_CHIP=""                                  # Splash needs an M3 or newer (and macOS 26.4+)
case "$CHIP" in *" M1"*|*" M2"*) OLD_CHIP=1 ;; esac
command -v uv >/dev/null || command -v python3.12 >/dev/null || echo "Python 3.11+ is not installed yet: brew install python@3.12 uv"
echo

if [ ! -f config.toml ]; then
  KEY=$(python3 -c 'import secrets; print(secrets.token_urlsafe(12))')
  sed "s/device_key = \"change-me\"/device_key = \"$KEY\"/" config.example.toml > config.toml
  echo "Created config.toml (device key: $KEY)"
fi
echo "Models for 16 GB (Inkling Q4_K_M, 17.8 GB, does not fit):"
echo "  0. Qwen3.5-4B (llama.cpp)  3 GB  recommended: room for speech and apps; no GPU limit change"
if [ -n "$OLD_CHIP" ]; then
  echo "  (1-4, smaller Inklings: not on this Mac: they run on Splash, which needs an M3 or newer)"
else
echo "  smaller Inklings (Splash):"
echo "  1. unsloth UD-Q2_K_XL   9.1 GB  same top token 91.6%  (recommended: fits without step 2)"
echo "  2. unsloth UD-IQ3_XXS  11.7 GB  94.7%  (needs step 2; tight with speech running)"
echo "  3. Prime IQ2_M         11.2 GB  lossy, with Prime's fix against loops (needs step 2)"
echo "  4. unsloth UD-IQ1_M     8.0 GB  90.2%  (the smallest)"
fi
echo "  5. no local model: a cloud service (OpenAI-compatible; needs its key)"
read -r -p "Which one [0]? " C
case "${C:-0}" in
  1|2|3|4) [ -n "$OLD_CHIP" ] && { echo "Splash does not run on $CHIP: choose 0 or 5."; exit 1; }
           command -v splash >/dev/null || echo "Splash is not installed yet: brew install incoai/tap/splash" ;;
esac
KIND=inkling
case "${C:-0}" in
  0) MODEL="unsloth/Qwen3.5-4B-GGUF:UD-Q4_K_XL"; KIND=small ;;
  1) MODEL="unsloth/Inkling-2-Mini-GGUF:UD-Q2_K_XL" ;;
  2) MODEL="unsloth/Inkling-2-Mini-GGUF:UD-IQ3_XXS" ;;
  3) MODEL="nokeepai/Inkling-2-Mini-Prime-GGUF:IQ2_M" ;;
  4) MODEL="unsloth/Inkling-2-Mini-GGUF:UD-IQ1_M" ;;
  5) KIND=cloud
     read -r -p "The service's URL (ending in /v1, e.g. https://api.openai.com/v1): " URL
     read -r -p "The model's name there: " MODEL
     [ -n "$URL" ] && [ -n "$MODEL" ] || { echo "Both are needed."; exit 1; } ;;
  *) echo "No such choice."; exit 1 ;;
esac
NOW=$(sed -n '/^\[llm\]/,/^\[/s/^model *= *"\([^"]*\)".*/\1/p' config.toml | head -1)
echo "Inkling in config.toml now: $NOW"
if [ "$NOW" = "$MODEL" ]; then
  echo "Already the small one."
elif ask "1. Use $MODEL${URL:+ at $URL} and remember 8000 tokens of the conversation?"; then
  cp config.toml config.toml.bak
  python3 - "$MODEL" "${URL:-}" "$KIND" <<'EOF'
import re, sys
model, url, kind = sys.argv[1], sys.argv[2], sys.argv[3]
text = open("config.toml").read()
head, sep, rest = text.partition("[llm]")
body, nxt, tail = rest.partition("\n[")
body = re.sub(r'(?m)^model *= *"[^"]*"', f'model = "{model}"   # 16 GB Mac: 24-small-mac-setup.command', body, count=1)
body = re.sub(r'(?m)^history_tokens *= *\d+', 'history_tokens = 8000', body, count=1)
provider = "cloud" if url else "local"
if re.search(r'(?m)^provider *=', body):
    body = re.sub(r'(?m)^provider *= *"[^"]*"', f'provider = "{provider}"', body, count=1)
else:
    body = f'\nprovider = "{provider}"' + body
if url:
    body = re.sub(r'(?m)^url *= *"[^"]*"', f'url = "{url}"', body, count=1)
else:
    body = re.sub(r'(?m)^url *= *"[^"]*"', 'url = "http://127.0.0.1:8000/v1"', body, count=1)
if kind == "small":       # llama-server: Inkling's finished thought and Splash's fields do not apply
    for key, val in (("thought", '""'), ("thought_zh", '""'), ("priority", '""'), ("late_system", '"user"'),
                     ("extra", '{ chat_template_kwargs = { enable_thinking = false } }')):
        if re.search(rf'(?m)^{key} *=', body):
            body = re.sub(rf'(?m)^{key} *=.*$', f'{key} = {val}   # (24-small-mac-setup: {model.split(":")[0]})', body, count=1)
        else:
            body = f'\n{key} = {val}' + body
open("config.toml", "w").write(head + sep + body + nxt + tail)
EOF
  sed -n '/^\[llm\]/,/^\[/p' config.toml | grep -E '^(provider|url|model|history_tokens|thought|thought_zh|priority|late_system|extra) *='
fi
echo

if [ -n "${URL:-}" ]; then
  echo "Put the service's key in the environment (not in a file in this folder), for example:"
  echo "  echo 'export JARVIS_LLM_API_KEY=your-key' >> ~/.zprofile   (then open a new Terminal window)"
  echo "No Splash needed: start 1-speech-service.command, then 3-jarvis-server.command."
  read -n 1 -s -r -p "Press any key to close."
  exit 0
fi
if [ "$KIND" = "small" ]; then
  echo "Next, each in its own window: 26-small-model-server.command (instead of 15-splash-fast),"
  echo "1-speech-service.command, 3-jarvis-server.command."
  read -n 1 -s -r -p "Press any key to close."
  exit 0
fi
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
