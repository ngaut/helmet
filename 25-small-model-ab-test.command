#!/bin/bash
# Compare a small model with Jarvis's current one (Inkling on Splash, port 8000) on Jarvis's own
# requests (python -m jarvis.llm_ab: English and Chinese commands and questions with Jarvis's
# prompt and tools, the simulator rooms' pictures, thinking-on answers). Candidate: Qwen3.5-4B
# (unsloth UD-Q4_K_XL, about 3 GB, with its vision projector), for a Mac with 16 GB.
# It runs on llama.cpp's llama-server on port 8010 (installed with Homebrew if missing; the first run
# downloads the model), with its thinking off, as Jarvis would use it; then that server stops.
# Jarvis keeps using port 8000 meanwhile and config.toml is not changed.
# Results: logs/llm_ab_small.log (summary) and logs/llm_ab_small.json (every answer).
cd "$(dirname "$0")"
export PATH="$HOME/.local/bin:$HOME/.homebrew/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
mkdir -p logs
MODEL_B="${MODEL_B:-unsloth/Qwen3.5-4B-GGUF:UD-Q4_K_XL}"
LABEL_B="${LABEL_B:-Qwen3.5-4B}"
PORT_B=8010

if curl -s --max-time 2 "http://127.0.0.1:$PORT_B/health" >/dev/null; then
  echo "Something already answers on port $PORT_B; stop it first."; exit 1
fi
curl -s --max-time 3 http://127.0.0.1:8000/health >/dev/null || { echo "Jarvis's Splash (port 8000) is not running."; exit 1; }
command -v llama-server >/dev/null || { echo "Installing llama.cpp (Homebrew)..."; brew install llama.cpp || exit 1; }

echo "Starting llama-server for $MODEL_B on port $PORT_B (log: logs/llama_b.log)..."
llama-server -hf "$MODEL_B" --host 127.0.0.1 --port $PORT_B --jinja -c 32768 > logs/llama_b.log 2>&1 &
PID=$!
trap 'echo "Stopping the candidate server..."; kill $PID 2>/dev/null; wait $PID 2>/dev/null' EXIT
for i in $(seq 1 720); do                      # up to an hour: the first run downloads the model
  curl -sf --max-time 2 "http://127.0.0.1:$PORT_B/health" >/dev/null && break
  kill -0 $PID 2>/dev/null || { echo "llama-server stopped:"; tail -20 logs/llama_b.log; exit 1; }
  [ $((i % 6)) -eq 0 ] && { printf '%s  ' "$(date +%H:%M:%S)"; tail -1 logs/llama_b.log | cut -c1-150; }
  sleep 5
done
curl -sf --max-time 2 "http://127.0.0.1:$PORT_B/health" >/dev/null || { echo "llama-server did not become ready."; exit 1; }

source scripts/_venv.sh
make_venv .venv -r requirements.txt
export PYTHONPATH="$PWD/server"
.venv/bin/python -m jarvis.llm_ab --b-url "http://127.0.0.1:$PORT_B/v1" --b-model "$MODEL_B" --b-label "$LABEL_B" \
  --b-no-thought --b-late-system user --b-extra '{"chat_template_kwargs": {"enable_thinking": false}}' \
  --out logs/llm_ab_small.json "$@" 2>&1 | tee logs/llm_ab_small.log
echo; echo "(saved to logs/llm_ab_small.log and logs/llm_ab_small.json; you can close this window)"
