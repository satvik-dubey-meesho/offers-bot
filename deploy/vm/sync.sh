#!/usr/bin/env bash
# Pull the bot's source from git and apply changes on the VM. Run by offers-bot-sync.timer every 5 minutes as root.
#   OFFERS_BOT_GIT_URL   e.g. git@github.com:<owner>/offers-bot.git   (read in /etc/offers-bot/sync.env)
#   OFFERS_BOT_GIT_REF   default main
#   OFFERS_BOT_GIT_SUBDIR  default "" — set when the bot lives in a sub-folder of the repo (e.g. tools/offers-bot in offer-platform-go)
# Auth: the read-only deploy key at /etc/offers-bot/deploy_key (ssh). Nothing here ever pushes.
set -euo pipefail
ENV=/etc/offers-bot/sync.env
[ -f "$ENV" ] && { set -a; . "$ENV"; set +a; }
URL="${OFFERS_BOT_GIT_URL:-}"; REF="${OFFERS_BOT_GIT_REF:-main}"; SUB="${OFFERS_BOT_GIT_SUBDIR:-}"
SRC=/opt/offers-bot-src; APP=/opt/offers-bot; KEY=/etc/offers-bot/deploy_key
[ -n "$URL" ] || { echo "sync: OFFERS_BOT_GIT_URL not set in $ENV — nothing to do"; exit 0; }
export GIT_SSH_COMMAND="ssh -i $KEY -o IdentitiesOnly=yes -o StrictHostKeyChecking=accept-new -o BatchMode=yes"
if [ ! -d "$SRC/.git" ]; then
  git clone -q --branch "$REF" "$URL" "$SRC"
  echo "sync: cloned $URL@$REF"
fi
cd "$SRC"
git fetch -q origin "$REF"
LOCAL=$(git rev-parse HEAD); REMOTE=$(git rev-parse "origin/$REF")
STAMP=/var/lib/offers-bot/.synced-rev
if [ "$LOCAL" = "$REMOTE" ] && [ "$(cat "$STAMP" 2>/dev/null || true)" = "$REMOTE" ]; then
  exit 0   # nothing new
fi
git reset -q --hard "origin/$REF"
FROM="$SRC/${SUB:+$SUB/}"
[ -f "${FROM}main.py" ] || { echo "sync: ${FROM}main.py missing — is OFFERS_BOT_GIT_SUBDIR right?"; exit 1; }
CHANGED=$(git diff --name-only "$LOCAL" "$REMOTE" -- "${SUB:-.}" 2>/dev/null || echo all)
echo "sync: $LOCAL -> $REMOTE; changed: $(echo "$CHANGED" | head -c 400)"
rsync -a --delete --exclude .venv --exclude __pycache__ --exclude '*.log' --exclude .env --exclude .env.vm --exclude logs --exclude eval/out --exclude .git "$FROM" "$APP/"
chown -R offersbot:offersbot "$APP"
if echo "$CHANGED" | grep -qE 'requirements\.txt|^all$'; then
  "$APP/.venv/bin/pip" install -q --only-binary=:all: -r "$APP/requirements.txt"
fi
systemctl restart offers-bot offers-mcp
echo "$REMOTE" > "$STAMP"
echo "sync: applied $REMOTE and restarted offers-bot offers-mcp"
