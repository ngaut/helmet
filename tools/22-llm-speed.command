#!/bin/bash
# Measure how fast Jarvis's LLM (the Splash on port 8000) is, on Jarvis's own requests
# (python -m jarvis.llm_speed: turns, cold prefill, decode, vision; about 4 minutes), and compare
# with the earlier measurements in logs/llm_speed_*.json. Label: Splash's version and the time.
cd "$(dirname "$0")/.."
export PATH="$HOME/.local/bin:$HOME/.homebrew/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
mkdir -p logs
curl -s --max-time 3 http://127.0.0.1:8000/health >/dev/null || { echo "Splash (port 8000) is not running."; exit 1; }
source scripts/_venv.sh
make_venv .venv -r requirements.txt
export PYTHONPATH="$PWD/server"
LABEL="${LABEL:-$(splash --version 2>&1 | awk '{print $NF}')-$(date +%H%M)}"
.venv/bin/python -m jarvis.llm_speed --label "$LABEL" 2>&1 | tee -a logs/llm_speed.log
echo
.venv/bin/python -m jarvis.llm_speed --compare $(ls -tr logs/llm_speed_*.json | tail -4) 2>&1 | tee -a logs/llm_speed.log
echo; echo "(logs/llm_speed.log; you can close this window)"
