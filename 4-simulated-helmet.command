#!/bin/bash
# Double-click to run (opens Terminal). Output is also written to logs/.
cd "$(dirname "$0")"
export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$HOME/.homebrew/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
mkdir -p logs
{ for t in "Hi, introduce yourself." "Close the visor." "What is the battery level?" "Open the visor halfway." "你好，现在几点？" "What do you see?" "我身后有什么？"; do scripts/sim.sh --text "$t"; echo; done
  # A spoken question (macOS voice -> real ASR): the camera should start before the sentence ends.
  say -o /tmp/helmet_q.wav --data-format=LEI16@16000 "Jarvis, take a look and tell me what you see in front of you."
  scripts/sim.sh --wav /tmp/helmet_q.wav; rm -f /tmp/helmet_q.wav; } 2>&1 | tee logs/sim.log; echo; echo "(you can close this window)"
