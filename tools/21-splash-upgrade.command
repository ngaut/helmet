#!/bin/bash
# Upgrade Splash (Homebrew) and measure whether Jarvis got faster (python -m jarvis.llm_speed):
#   1. measure the Splash now on port 8000, as it runs (turns, cold prefill, decode, vision)
#   2. stop it, brew upgrade splash
#   3. start the new version with Jarvis's options and measure again
#   4. once more with --activations auto (1.7.4: up to 16% faster long-prompt prefill on M5 Pro)
#   5. stop it and print the three side by side
# About 15 minutes; Jarvis cannot answer while Splash restarts. Afterwards start Splash for Jarvis
# again with 15-splash-fast.command. Results: logs/splash_upgrade.log, logs/llm_speed_*.json.
cd "$(dirname "$0")/.."
export PATH="$HOME/.local/bin:$HOME/.homebrew/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
mkdir -p logs
LOG=logs/splash_upgrade.log
exec > >(tee -a "$LOG") 2>&1
echo "=== $(date '+%Y-%m-%d %H:%M:%S') Splash upgrade"
MODEL=$(sed -n '/^\[llm\]/,/^\[/s/^model *= *"\([^"]*\)".*/\1/p' config.toml 2>/dev/null | head -1)
MODEL="${MODEL:-nokeepai/Inkling-2-Mini-Prime-GGUF:Q4_K_M}"
TEMPLATE="$PWD/server/jarvis/templates/inkling2_jarvis.jinja"
version() { splash --version 2>&1 | awk '{print $NF}'; }

curl -s --max-time 3 http://127.0.0.1:8000/health >/dev/null || { echo "Splash (port 8000) is not running: start 15-splash-fast.command first."; exit 1; }
source scripts/_venv.sh
make_venv .venv -r requirements.txt
export PYTHONPATH="$PWD/server"
bench() { .venv/bin/python -m jarvis.llm_speed --label "$1" || { echo "measuring failed"; exit 1; }; }

stop_splash() {
  PIDS=$(ps -axo pid=,args= | grep "[s]erver.server" | grep -- "--port 8000" | awk '{print $1}')
  [ -n "$PIDS" ] || return 0
  echo "Stopping Splash ($PIDS)..."
  kill -INT $PIDS
  for i in $(seq 1 60); do sleep 1; ps -p $PIDS >/dev/null 2>&1 || return 0; done
  echo "Splash did not stop."; exit 1
}
start_splash() {           # extra options as arguments
  echo "Starting Splash $(version) with --idle-release off $* ..."
  nohup splash serve --model "$MODEL" --chat-template-file "$TEMPLATE" --idle-release off "$@" >> logs/splash.log 2>&1 &
  SPID=$!
  for i in $(seq 1 240); do
    curl -s --max-time 2 http://127.0.0.1:8000/health >/dev/null && { echo "ready after $((i * 5)) s"; return 0; }
    kill -0 $SPID 2>/dev/null || { echo "Splash stopped:"; strings logs/splash.log | tail -15; exit 1; }
    sleep 5
  done
  echo "Splash did not become ready."; exit 1
}

OLD=$(version)
echo "Splash $OLD now; measuring it first"
bench "$OLD"

stop_splash
echo "Upgrading..."
brew update >/dev/null
brew upgrade splash || brew upgrade incoai/tap/splash
NEW=$(version)
echo "Splash $OLD -> $NEW"
if [ "$NEW" = "$OLD" ]; then
  echo "No newer version installed. Start 15-splash-fast.command again."; exit 0
fi

start_splash
bench "$NEW"
stop_splash
start_splash --activations auto
bench "$NEW-activations-auto"
stop_splash

echo
.venv/bin/python -m jarvis.llm_speed --compare "logs/llm_speed_$OLD.json" "logs/llm_speed_$NEW.json" "logs/llm_speed_$NEW-activations-auto.json"
echo
echo "Done. Splash is stopped: start it for Jarvis with 15-splash-fast.command. You can close this window."
