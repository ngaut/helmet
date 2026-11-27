#!/bin/bash
# Rebuild the reactor controller app with the helmet patch (follow the ear badges' channel; play
# its cue when the visor is moved by Jarvis). Needs ESP-IDF 5.5.4 (export.sh sourced) and git.
# Output: dist/sugarat_reactor.bin (an app image for a launcher slot, like the original).
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"
WORK="$(mktemp -d)"
git clone -q --single-branch --branch codex/reactor-standalone \
  https://github.com/suoyousheng-bot/sugarat-hardware-kit.git "$WORK/src"
git -C "$WORK/src" checkout -q fc1ac17
git -C "$WORK/src" apply "$HERE/helmet-follow-channel.patch"
idf.py -C "$WORK/src/firmware-plays/stage1/sugarat-reactor" build
mkdir -p "$HERE/dist"
cp "$WORK/src/firmware-plays/stage1/sugarat-reactor/build/sugarat_reactor.bin" "$HERE/dist/"
(cd "$HERE/dist" && { shasum -a 256 sugarat_reactor.bin 2>/dev/null || sha256sum sugarat_reactor.bin; } > SHA256SUMS)
echo "dist/sugarat_reactor.bin rebuilt"
