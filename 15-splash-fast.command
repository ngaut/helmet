#!/bin/bash
# Restart Splash (the Inkling LLM server, port 8000) with two options that make Jarvis faster:
#   --chat-template-file server/jarvis/templates/inkling2_jarvis.jinja
#       Inkling's own chat template plus one optional variable, jarvis_thought. Requests that do
#       not set it (any other app) render exactly as before. Jarvis sets it, so Inkling answers
#       without first writing its own reasoning (about 0.4 s less per answer).
#   --idle-release off
#       Splash normally frees the model's memory after 10 minutes without a request, and the next
#       request waits about 1 s (longer if macOS dropped the files from memory) while it loads them
#       again. Off keeps the model loaded; the Mac has 128 GB.
# Same model, port and version as now; no download. Inkling is unavailable for about a minute.
# Splash then keeps running in this window (log: logs/splash.log). Close the window to stop it.
cd "$(dirname "$0")"
export PATH="$HOME/.local/bin:$HOME/.homebrew/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
mkdir -p logs
MODEL="unsloth/Inkling-2-Mini-GGUF:UD-Q4_K_M"
TEMPLATE="$PWD/server/jarvis/templates/inkling2_jarvis.jinja"
[ -f "$TEMPLATE" ] || { echo "missing $TEMPLATE"; exit 1; }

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

if curl -s --max-time 2 http://127.0.0.1:8000/health >/dev/null; then
  echo "Something still answers on port 8000; stop it (Ctrl+C in Splash's window) and run this again."
  exit 1
fi

echo "Splash $(splash --version 2>&1 | awk '{print $NF}'), starting $MODEL"
echo "  with --chat-template-file $TEMPLATE --idle-release off"
splash serve --model "$MODEL" --chat-template-file "$TEMPLATE" --idle-release off 2>&1 | tee -a logs/splash.log
