#!/usr/bin/env bash
# Install or update offers-bot on a Debian 12 / Ubuntu 24.04+ VM. Run as root ON THE VM:
#   sudo bash /tmp/offers-bot/deploy/vm/install.sh /tmp/offers-bot
# <src> is a copy of the offers-bot folder (deploy.sh ships one as a tarball; no GitHub creds on the VM).
# Idempotent: re-run after every deploy. Never touches /etc/offers-bot/env once it exists.
# Same shape as Meesho/Feedie feed-widget-bot/deploy/vm/install.sh.
set -euo pipefail
SRC="${1:?path to an offers-bot checkout}"
APP_DIR=/opt/offers-bot
STATE_DIR=/var/lib/offers-bot
ENV_DIR=/etc/offers-bot
SVC_USER=offersbot
CLAUDE_CODE_VERSION=2.1.267
NODE_MAJOR=22

say() { printf '\033[1m→ %s\033[0m\n' "$*"; }
[ "$(id -u)" = 0 ] || { echo "run as root (sudo)"; exit 1; }
[ -f "$SRC/main.py" ] || { echo "$SRC is not an offers-bot checkout"; exit 1; }

say "packages"
apt-get update -qq
apt-get install -y -qq --no-install-recommends curl ca-certificates git python3 python3-venv rsync >/dev/null
if ! command -v gh >/dev/null 2>&1; then
  say "github cli (read-only gh api for the agent)"
  curl -fsSL https://cli.github.com/packages/githubcli-archive-keyring.gpg | dd of=/usr/share/keyrings/githubcli-archive-keyring.gpg 2>/dev/null
  echo "deb [signed-by=/usr/share/keyrings/githubcli-archive-keyring.gpg] https://cli.github.com/packages stable main" > /etc/apt/sources.list.d/github-cli.list
  apt-get update -qq && apt-get install -y -qq --no-install-recommends gh >/dev/null
fi
if ! command -v node >/dev/null 2>&1 || [ "$(node -p 'Number(process.versions.node.split(".")[0])')" -lt 20 ]; then
  say "node ${NODE_MAJOR} (nodesource)"
  curl -fsSL "https://deb.nodesource.com/setup_${NODE_MAJOR}.x" | bash - >/dev/null
  apt-get install -y -qq --no-install-recommends nodejs >/dev/null
fi
if [ "$(npm ls -g --depth=0 2>/dev/null | grep -c "@anthropic-ai/claude-code@${CLAUDE_CODE_VERSION}")" = 0 ]; then
  say "claude code cli ${CLAUDE_CODE_VERSION} (the agent runtime the Python SDK drives)"
  npm install -g "@anthropic-ai/claude-code@${CLAUDE_CODE_VERSION}" >/dev/null
fi

say "service user + dirs"
id -u "$SVC_USER" >/dev/null 2>&1 || useradd --system --home-dir "$STATE_DIR" --shell /usr/sbin/nologin "$SVC_USER"
mkdir -p "$STATE_DIR/work" "$ENV_DIR"
chown -R "$SVC_USER:$SVC_USER" "$STATE_DIR"

say "code → $APP_DIR"
mkdir -p "$APP_DIR"
rsync -a --delete --exclude .venv --exclude __pycache__ --exclude '*.log' --exclude .env --exclude .env.vm "$SRC/" "$APP_DIR/"
[ -d "$APP_DIR/.venv" ] || python3 -m venv "$APP_DIR/.venv"
"$APP_DIR/.venv/bin/pip" install -q --only-binary=:all: -r "$APP_DIR/requirements.txt"   # never compile on the VM (no gcc); bump pins to wheel-bearing releases
chown -R "$SVC_USER:$SVC_USER" "$APP_DIR"

if [ ! -f "$ENV_DIR/env" ]; then
  say "env file: writing the template to $ENV_DIR/env — fill it (or run deploy/vm/push-secrets.sh from your laptop)"
  install -m 0600 -o root -g root "$APP_DIR/.env.example" "$ENV_DIR/env"
fi

say "systemd units (offers-bot = the Slack bot; offers-mcp = the same debug tools over MCP HTTP on :8091 for Khoj/others)"
install -m 0644 "$APP_DIR/deploy/vm/offers-bot.service" /etc/systemd/system/offers-bot.service
install -m 0644 "$APP_DIR/deploy/vm/offers-mcp.service" /etc/systemd/system/offers-mcp.service
install -m 0644 "$APP_DIR/deploy/vm/offers-bot-sync.service" /etc/systemd/system/offers-bot-sync.service
install -m 0644 "$APP_DIR/deploy/vm/offers-bot-sync.timer" /etc/systemd/system/offers-bot-sync.timer
chmod 0755 "$APP_DIR/deploy/vm/sync.sh"
[ -f "$ENV_DIR/sync.env" ] || printf '# OFFERS_BOT_GIT_URL=git@github.com:<owner>/<repo>.git\n# OFFERS_BOT_GIT_REF=main\n# OFFERS_BOT_GIT_SUBDIR=\n' > "$ENV_DIR/sync.env"
if [ ! -f "$ENV_DIR/deploy_key" ]; then
  ssh-keygen -q -t ed25519 -N "" -C "offers-bot-vm-readonly" -f "$ENV_DIR/deploy_key"
  say "git sync: new read-only deploy key — add $ENV_DIR/deploy_key.pub to the repo as a Deploy key (read-only), set OFFERS_BOT_GIT_URL in $ENV_DIR/sync.env"
fi
systemctl daemon-reload
systemctl enable --now offers-bot-sync.timer >/dev/null 2>&1 || true
systemctl enable offers-bot offers-mcp >/dev/null 2>&1 || true
if grep -q "REPLACE" "$ENV_DIR/env"; then
  say "env file still has REPLACE placeholders — not starting. Fill $ENV_DIR/env, then: systemctl restart offers-bot offers-mcp"
else
  systemctl restart offers-bot offers-mcp
  sleep 3
  systemctl --no-pager --lines=4 status offers-bot || true
  systemctl --no-pager --lines=4 status offers-mcp || true
fi

say "self-check (imports + MCP hosts reachable; no secrets printed)"
# runs as root (the env file is 0600 root, like the unit reads it); no bytecode so /opt stays owned by the service user
( set -a; . "$ENV_DIR/env"; set +a; export HOME="$STATE_DIR" PATH=/usr/local/bin:/usr/bin:/bin PYTHONDONTWRITEBYTECODE=1
  cd "$APP_DIR" && .venv/bin/python - <<'PY'
import sys, urllib.request
sys.path.insert(0, '.')
import main
print('imports ok; model', main.MODEL, '; group', main.ONCALL_GROUP_ID, '; mcps', sorted(main.mcp_servers()))
for name, cfg in main.mcp_servers().items():
    if cfg.get('type') != 'http':
        continue
    try:
        urllib.request.urlopen(urllib.request.Request(cfg['url'], method='GET'), timeout=5)
        print(f'{name}: reachable')
    except Exception as e:
        code = getattr(e, 'code', None)
        print(f'{name}: {"reachable (HTTP %s)" % code if code else "UNREACHABLE: %s" % e}')
PY
) || say "self-check failed — see the error above (missing node, egress, or env)"
command -v claude >/dev/null && say "claude cli: $(claude --version 2>/dev/null | head -1)"
say "done. logs: journalctl -u offers-bot -f · health: curl -s localhost:8090/health · mcp: curl -s -X POST localhost:8091/mcp"
