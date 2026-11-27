#!/bin/bash
# Brings this checkout up to a bundle made by Claude's workspace (git bundle create ... main):
# fast-forward only, so local edits or a diverged history stop it instead of being overwritten.
#   bash scripts/sync_from_bundle.sh <file.bundle>
set -e
cd "$(dirname "$0")/.."
git diff --quiet && git diff --cached --quiet || { echo "uncommitted changes here: commit or stash them first"; exit 1; }
git bundle verify -q "$1"
git pull --ff-only "$1" main
git log --oneline -1
