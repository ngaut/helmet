#!/bin/bash
# Compare a candidate LLM with Jarvis's current one on Jarvis's own requests (python -m jarvis.llm_ab):
# English and Chinese commands and questions with Jarvis's prompt and tools, the simulator rooms'
# pictures, and thinking-on answers. Candidate: Inkling-2-Mini-Prime (nokeepai; the original model
# plus a small LoRA against thinking loops), Q4_K_M.
# Starts a second Splash for it on port 8010 (8000 is Jarvis's LLM, 8001 speech, 8002 the optional
# vision service; the first run downloads about 18 GB, plus its vision projector), runs the comparison (about 20 minutes), then stops that Splash; its files stay in
# Splash's model folder. Jarvis keeps using port 8000 meanwhile and config.toml is not changed.
# Results: logs/llm_ab.log (summary) and logs/llm_ab.json (every answer).
cd "$(dirname "$0")/.."
export PATH="$HOME/.local/bin:$HOME/.homebrew/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
mkdir -p logs
MODEL_B="${MODEL_B:-nokeepai/Inkling-2-Mini-Prime-GGUF:Q4_K_M}"
LABEL_B="${LABEL_B:-Prime}"
PORT_B=8010
TEMPLATE="$PWD/server/jarvis/templates/inkling2_jarvis.jinja"

if curl -s --max-time 2 "http://127.0.0.1:$PORT_B/health" >/dev/null; then
  echo "Something already answers on port $PORT_B; stop it first."; exit 1
fi
curl -s --max-time 3 http://127.0.0.1:8000/health >/dev/null || { echo "Jarvis's Splash (port 8000) is not running."; exit 1; }

echo "Starting Splash for $MODEL_B on port $PORT_B (log: logs/splash_b.log)..."
splash serve --model "$MODEL_B" --chat-template-file "$TEMPLATE" --idle-release off --port $PORT_B \
  > logs/splash_b.log 2>&1 &
PID=$!
trap 'echo "Stopping the candidate Splash..."; kill -INT $PID 2>/dev/null; wait $PID 2>/dev/null' EXIT

for i in $(seq 1 1440); do                     # up to 2 hours: the first run downloads the model
  curl -s --max-time 2 "http://127.0.0.1:$PORT_B/health" >/dev/null && break
  kill -0 $PID 2>/dev/null || { echo "Splash stopped:"; tail -20 logs/splash_b.log; exit 1; }
  [ $((i % 6)) -eq 0 ] && { printf '%s  ' "$(date +%H:%M:%S)"; strings logs/splash_b.log | tail -1 | cut -c1-150; }
  sleep 5
done
curl -s --max-time 2 "http://127.0.0.1:$PORT_B/health" >/dev/null || { echo "Splash did not become ready."; exit 1; }

source scripts/_venv.sh
make_venv .venv -r requirements.txt
export PYTHONPATH="$PWD/server"
.venv/bin/python -m jarvis.llm_ab --b-url "http://127.0.0.1:$PORT_B/v1" --b-model "$MODEL_B" --b-label "$LABEL_B" "$@" \
  2>&1 | tee logs/llm_ab.log
echo; echo "(saved to logs/llm_ab.log and logs/llm_ab.json; you can close this window)"
