#!/bin/bash
# Updates this folder from GitHub (ngaut/helmet, public): fast-forward only, so local commits or
# edits stop it instead of being overwritten; untracked and ignored files (config.toml,
# devices.json, local/, logs...) are never touched. The first run adds the GitHub remote; GitHub then asks
# you to sign in once (with the GitHub CLI: gh auth login; otherwise a personal access token as the
# password, which macOS keeps in the keychain). If server Python changed, restart
# 3-jarvis-server.command afterwards.
cd "$(dirname "$0")"
export PATH="$HOME/.local/bin:$HOME/.homebrew/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
REPO=https://github.com/ngaut/helmet.git
git remote get-url origin >/dev/null 2>&1 || git remote add origin "$REPO"
if command -v gh >/dev/null && gh auth status >/dev/null 2>&1; then gh auth setup-git >/dev/null 2>&1; fi
git diff --quiet && git diff --cached --quiet || { echo "Uncommitted changes here: nothing was updated."; exit 1; }
git fetch origin main || { echo "Could not fetch from GitHub. Sign in (gh auth login) and run this again."; exit 1; }
BEFORE=$(git rev-parse HEAD)
git merge --ff-only origin/main || { echo "This folder has commits or edits GitHub does not: nothing was updated."; exit 1; }
git branch --set-upstream-to=origin/main main >/dev/null 2>&1
git log --oneline "$BEFORE"..HEAD
echo "Up to date: $(git log -1 --format='%h %s')"
