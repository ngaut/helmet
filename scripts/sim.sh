#!/usr/bin/env bash
# Helmet simulator. Key and port are read from config.toml. Other arguments are passed on,
# e.g. --text "Close the visor.", --turret, --block-visor
set -e
cd "$(dirname "$0")/.."
source scripts/_venv.sh
make_venv .venv -r requirements.txt
ensure_config
KEY=$(.venv/bin/python -c 'import tomllib;print(tomllib.load(open("config.toml","rb"))["server"]["device_key"])')
PORT=$(.venv/bin/python -c 'import tomllib;print(tomllib.load(open("config.toml","rb"))["server"].get("port",8765))')
exec .venv/bin/python sim/helmet_sim.py --server "ws://127.0.0.1:$PORT/helmet" --key "$KEY" "$@"
