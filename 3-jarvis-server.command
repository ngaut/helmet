#!/bin/bash
# Double-click to run (opens Terminal). Output is also written to logs/.
cd "$(dirname "$0")"
export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$HOME/.homebrew/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
mkdir -p logs
scripts/start_jarvis.sh 2>&1 | tee logs/jarvis.log
