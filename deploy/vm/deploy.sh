#!/usr/bin/env bash
# From your laptop: ship this offers-bot folder to the VM and run the installer there.
#   deploy/vm/deploy.sh <ssh-host> [ssh-opts...]   e.g. user@10.x.x.x -i ~/.ssh/google_compute_engine
# Needs SSH access to the VM with sudo. No GitHub credentials go to the VM — the code travels as a tarball.
set -euo pipefail
HOST="${1:?ssh host, e.g. user@10.x.x.x}"; shift || true
SSH_OPTS=("$@")   # e.g. -i ~/.ssh/google_compute_engine
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
TGZ="$(mktemp -t offers-bot.XXXXXX).tgz"
say() { printf '\033[1m→ %s\033[0m\n' "$*"; }
if git -C "$ROOT" rev-parse --short HEAD >/dev/null 2>&1; then
  say "packing $(git -C "$ROOT" rev-parse --short HEAD) ($(git -C "$ROOT" rev-parse --abbrev-ref HEAD))"
  git -C "$ROOT" archive --format=tar.gz --prefix=offers-bot/ -o "$TGZ" HEAD
else
  say "packing working folder (not a git repo)"
  tar -czf "$TGZ" -C "$(dirname "$ROOT")" --exclude .venv --exclude __pycache__ --exclude .env --exclude .env.vm --exclude logs --exclude eval/out --exclude '*.log' \
    --transform 's,^'"$(basename "$ROOT")"',offers-bot,' "$(basename "$ROOT")" 2>/dev/null \
  || tar -czf "$TGZ" -C "$(dirname "$ROOT")" --exclude .venv --exclude __pycache__ --exclude .env --exclude .env.vm --exclude logs --exclude eval/out --exclude '*.log' \
    -s ',^'"$(basename "$ROOT")"',offers-bot,' "$(basename "$ROOT")"   # macOS bsdtar
fi
say "copying to $HOST"
scp -q "${SSH_OPTS[@]}" "$TGZ" "$HOST:/tmp/offers-bot.tgz"
say "installing on $HOST (sudo)"
ssh "${SSH_OPTS[@]}" "$HOST" 'set -e; rm -rf /tmp/offers-bot && tar -xzf /tmp/offers-bot.tgz -C /tmp && sudo bash /tmp/offers-bot/deploy/vm/install.sh /tmp/offers-bot && rm -rf /tmp/offers-bot /tmp/offers-bot.tgz'
rm -f "$TGZ"
