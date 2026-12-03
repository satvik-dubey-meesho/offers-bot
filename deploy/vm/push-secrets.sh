#!/usr/bin/env bash
# From your laptop: build /etc/offers-bot/env for the VM and copy it over with mode 0600, then restart both services.
#   deploy/vm/push-secrets.sh <ssh-host> [ssh-opts...]
# Secrets come from local secrets files (OFFERS_BOT_SECRETS, default ./.env then ./.env.vm), else a hidden prompt;
# the calling shell's SLACK_*/ANTHROPIC_* are ignored on purpose. Nothing is printed and nothing is left on disk locally.
# Any OFFERS_* / *_MCP_URL / *_DEBUG_* value already in the environment overrides the defaults below.
set -euo pipefail
HOST="${1:?ssh host, e.g. user@10.x.x.x}"; shift || true
SSH_OPTS=("$@")
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
# never inherit these from the calling shell: Claude Code / IDE shells export ANTHROPIC_BASE_URL=https://api.anthropic.com
unset SLACK_BOT_TOKEN SLACK_APP_TOKEN ANTHROPIC_AUTH_TOKEN ANTHROPIC_BASE_URL GH_TOKEN CLAUDE_CODE_OAUTH_TOKEN
for f in ${OFFERS_BOT_SECRETS:-"$ROOT/.env" "$ROOT/.env.vm"}; do
  [ -f "$f" ] || continue
  # only secret-ish keys are picked up from local files; everything else stays explicit below
  while IFS='=' read -r k v; do
    case "$k" in SLACK_BOT_TOKEN|SLACK_APP_TOKEN|ANTHROPIC_AUTH_TOKEN|ANTHROPIC_BASE_URL|GH_TOKEN|CLAUDE_CODE_OAUTH_TOKEN)
      [ -n "${!k:-}" ] || export "$k=$v";;
    esac
  done < <(grep -E '^[A-Z_]+=' "$f" | sed -E 's/[[:space:]]+#.*$//')
done
ask() { local v; printf '%s: ' "$1" >&2; IFS= read -rs v; printf '\n' >&2; [ -n "$v" ] || { echo "$1 is empty" >&2; exit 1; }; printf '%s' "$v"; }
need() { local k="$1" label="$2"; if [ -z "${!k:-}" ]; then export "$k=$(ask "$label")"; fi; }
need SLACK_BOT_TOKEN 'SLACK_BOT_TOKEN (xoxb-…)'
need SLACK_APP_TOKEN 'SLACK_APP_TOKEN (xapp-…)'
# LLM backend — one of: CLAUDE_CODE_OAUTH_TOKEN (your own Claude login, from `claude setup-token`; model claude-opus-4-6)
#                       or ANTHROPIC_AUTH_TOKEN via the Bifrost gateway (model vertex/claude-opus-4-6)
if [ -z "${CLAUDE_CODE_OAUTH_TOKEN:-}" ]; then need ANTHROPIC_AUTH_TOKEN 'ANTHROPIC_AUTH_TOKEN (Bifrost sk-bf-…) — or Ctrl-C and put CLAUDE_CODE_OAUTH_TOKEN in .env.vm'; fi
TMP="$(mktemp -t offers-bot-env.XXXXXX)"; chmod 600 "$TMP"
cleanup() { [ -n "${TMP:-}" ] && [ -f "$TMP" ] && shred -u "$TMP" 2>/dev/null || : ; }
trap cleanup EXIT
{
  echo "SLACK_BOT_TOKEN=$SLACK_BOT_TOKEN"
  echo "SLACK_APP_TOKEN=$SLACK_APP_TOKEN"
  if [ -n "${CLAUDE_CODE_OAUTH_TOKEN:-}" ]; then
    echo "CLAUDE_CODE_OAUTH_TOKEN=$CLAUDE_CODE_OAUTH_TOKEN"
    echo "OFFERS_BOT_MODEL=${OFFERS_BOT_MODEL:-claude-opus-4-6}"
  else
    echo "ANTHROPIC_BASE_URL=${ANTHROPIC_BASE_URL:-http://llm-gateway.prd.meesho.int/anthropic}"
    echo "ANTHROPIC_AUTH_TOKEN=$ANTHROPIC_AUTH_TOKEN"
    echo "OFFERS_BOT_MODEL=${OFFERS_BOT_MODEL:-vertex/claude-opus-4-6}"
  fi
  echo "CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS=1"
  echo "OFFERS_ONCALL_GROUP_ID=${OFFERS_ONCALL_GROUP_ID:-S07RQRFRW02}"
  echo "OFFERS_BOT_CHANNELS=${OFFERS_BOT_CHANNELS:-}"
  echo "UCL_MCP_URL=${UCL_MCP_URL:-http://ucl.prd.meesho.int/mcp}"
  echo "KHOJ_MCP_URL=${KHOJ_MCP_URL:-}"
  echo "SMARAN_MCP_URL=${SMARAN_MCP_URL:-http://smaran.prd.meesho.int/mcp}"
  echo "OFFERS_DEBUG_BASE_URL=${OFFERS_DEBUG_BASE_URL:-http://offer-platform-go-http.prd.meesho.int}"
  echo "OPTIN_DEBUG_BASE_URL=${OPTIN_DEBUG_BASE_URL:-http://supplier-optin-panel.prd.meesho.int}"
  echo "OFFERS_BOT_MAX_TURNS=${OFFERS_BOT_MAX_TURNS:-40}"
  echo "OFFERS_BOT_MAX_BUDGET_USD=${OFFERS_BOT_MAX_BUDGET_USD:-5}"
  echo "OFFERS_BOT_TIMEOUT_S=${OFFERS_BOT_TIMEOUT_S:-600}"
  echo "OFFERS_BOT_EFFORT=${OFFERS_BOT_EFFORT:-medium}"
  echo "OFFERS_BOT_THINKING_TOKENS=${OFFERS_BOT_THINKING_TOKENS:-4000}"
  [ -n "${GH_TOKEN:-}" ] && echo "GH_TOKEN=$GH_TOKEN"
  true
} > "$TMP"
scp -q "${SSH_OPTS[@]}" "$TMP" "$HOST:/tmp/offers-bot-env"
ssh "${SSH_OPTS[@]}" "$HOST" 'sudo install -m 0600 -o root -g root /tmp/offers-bot-env /etc/offers-bot/env && shred -u /tmp/offers-bot-env 2>/dev/null; sudo systemctl restart offers-bot offers-mcp && sleep 4 && sudo systemctl --no-pager --lines=6 status offers-bot offers-mcp; true'
