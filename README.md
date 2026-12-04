# offers-bot

Slack bot for `@offers-oncall`. Same shape as `Meesho/dbe-agent-service` and `Meesho/Feedie/feed-widget-bot`:
slack_bolt in **Socket Mode** (outbound WebSocket, no ingress) + the **Claude Agent SDK**, with Claude reached
through the **Bifrost** LLM gateway and grounding from read-only MCPs (UCL, Khoj, Smaran) + `skills/offers-oncall`.

| File | Purpose |
|---|---|
| `main.py` | the bot — triggers (`@Offers Bot`, `@offers-oncall` tag, DM), thread context, read-only tool gate, `/health` |
| `offers_tools.py` | read-only tools over offer-platform-go (`/debug/code/*`) and supplier-optin-go (`/debug/*`) debug endpoints; served in-process to the bot (`mcp__offers__*`, `mcp__optin__*`) and, via `mcp_http.py`, as a network MCP on `:8081/mcp` (`:8091/mcp` on the VM) for Khoj/Cipher, other bots or Claude Code |
| `mcp_http.py` | runs the same tools as a standalone streamable-HTTP MCP server (VM unit `offers-mcp.service`) |
| `skills/offers-oncall/SKILL.md` + `references/` | the playbook the agent follows: voice, output contract, dashboards + PromQL, service internals (offer-platform, supplier-optin), MQ, datastores, offer read-flow remapping |
| `skills/offers-oncall/references/business-glossary.md` | PM / BizOps / seller-support vocabulary → event ids, programs, panel terms (WDRP, additional discount, deals, pre-caching, scrap tables, debug tool) |
| `skills/offers-oncall/references/known-cases.md` | real #offers-product-tech cases (Jun–Oct 2026) distilled by question shape: rule, proof, action, owner — the bot matches a question to a case before investigating |
| `docs/channel-cases/*.md` | the raw per-thread extracts behind known-cases (with permalinks); not shipped to the bot. Refresh: re-run the mining prompt in `docs/channel-cases/README.md` for a new date range, distill, append |
| `eval/run_eval.py` + `eval/questions.json` | offline question set + runner (`must` / `must_not` regex checks); questions tagged `"env": "stg"` run against staging, the rest against prd; answers (Slack card, Details, raw) land in `eval/out/<ts>/`; exit 1 on any flag — run after every skill change |
| `config/dashboards.yml` | the REAL dashboards and channels the bot cites: Grafana (uid, variables per deployable, what each shows), Superset, Metabase, Slack channels and how each is read; feeds the `mcp__sources__*` tools `dashboard_links` / `dashboard_catalog` / `slack_recent` / `kibana_errors` / `kibana_logs` |
| `event_tools.py` | event-centred diagnostics: `mcp__offers__event_snapshot` (how offer-platform sees an event + admin-panel audit + remap failures + verdict), `mcp__sources__event_audit` (#event-update-channel trail: who created / disabled what, when), `mcp__sources__remap_failures` (`offer_remap_outcome_count_value` by event_id — the 3 Dec 2026 event-1020 serving-5xx mechanism) |
| `log_tools.py` | the Kibana reader behind `mcp__sources__kibana_errors` / `kibana_logs`: reads the real error lines through UCL's elasticsearch tools (direct MCP calls), classifies each with the rules in `config/dashboards.yml` `kibana:` (dependency, failure, fallback, noise), compares with the same window yesterday, finds the source line (Smaran) and returns a Kibana link per pattern |
| `eval/corpus/` | the REAL question set: `cases.json` (518 #offers-product-tech threads, Jun–Oct 2026), `threads.json` + `heldout.json` (verbatim asks, human answer, time-to-resolve), `build_questions.py` → `questions.json`; run with `eval/run_eval.py --questions eval/corpus/questions.json` |
| `eval/rate.py` | the independent rater: scores each answer 1–10 against the human resolution (correctness · proof · actionability · clarity · speed), writes `ratings.md` + `improve.md` (backlog ranked by frequency); exit 3 when the average is below 8 |
| `eval/export_sheet.py` | rated runs → `rating-sheet.csv` with columns for a human's own 1–10 rating (the Google Sheet) |
| `eval/collect_feedback.py` | reads the 👍 / 👎 the bot puts on every card (and human replies in the thread) back into `feedback.jsonl` |
| `EVENT_SERVICE_HEADERS` | optional: `{"Authentication": "<event-service client key>"}` in `/etc/offers-bot/env` enables the `mcp__events__*` tools (event-service's own event / program records, disabled ones included); `EVENT_SERVICE_BASE_URL` overrides the prd host |
| `OFFERS_API_HEADERS` | optional: `{"client-id": "<id>", "client-token": "<token>"}` (a read-only client registered in offer-platform-go's auth table) enables `mcp__offers_api__*`: the debug-panel BFF routes under `/admin/debug/panel` and `/v2/debug/panel/offer` — opt-ins per event with **type / window / min discount / consent / leadlist file**, a supplier's state in an opt-in, FILE upload status, offer upload jobs, per-pair events with `optin_window`. Until set the tools are declared, not enabled, and the prompt tells the model so |
| `OPTIN_API_HEADERS` | optional: `{"client-id": "<id>", "client-token": "<token>"}` (supplier-optin-go's auth table) enables `mcp__optin_api__*`: the supplier panel's own GET routes (`/v2/supplier/optins/{event}`, `/optin/{id}`, `/eligibility`, sale insight — the bot sends `entity-type: SUPPLIER` + `supplier-id` per call), the admin-panel opt-in API (`/admin/api/v2/optin`), excel download / upload status, deal-offer disable status |
| Audiences | `config/models.yml` `audiences`: the bot answers as **tech**, **product** (PM) or **ops** (KAM / category ops / seller support) — picked from the channel (`by_channel`), then the wording (`signals`), or forced with `[ops]` / `[product]` / `[tech]` / "answer for KAM" in the message. Every *Do:* line carries an escalation level (L0 by design · L1 ops action · L2 @offers-oncall only with proof · L3 another team) so questions that need no engineer stop before the on-call. Persona eval set: `eval/corpus/personas.json` (`run_eval.py --questions`, `card_must_not` keeps internals out of a PM / KAM card) |
| Shadow mode | on by default: every new top-level post in #offers-product-tech (`OFFERS_BOT_SHADOW_FROM`) is mirrored into #offers-test (`OFFERS_BOT_SHADOW_TO`) with a permalink, answered there, and every human reply in the original thread is copied into the shadow thread — bot vs on-call side by side. The bot must be a member of the source channel (`/invite @Offers Bot`); in that channel it never answers in place unless @mentioned. `OFFERS_BOT_SHADOW=0` turns it off; state in `$OFFERS_BOT_WORK_DIR/shadow.json` |
| Slack scopes | `channels:history`, `chat:write`, `reactions:read`, `reactions:write`, `incoming-webhook` today; **`files:read` is needed for the bot to read screenshots** attached to questions (without it Slack returns a login page and the card says the screenshot could not be read) |
| `eval/test_shaper.py` | offline card-shaper checks (verdict line, bullet cap, Do routing, no stub fragments); no model calls — run after any change to `_clip` / `_shape_card` |
| `slack-app-manifest.yaml` | scopes + events for app `A09L32JR7J5` (paste before IT installs) |
| `.env.example` | every variable; becomes `/etc/offers-bot/env` on a VM |
| `deploy/vm/` | VM install (`install.sh`), ship-from-laptop (`deploy.sh`), secrets (`push-secrets.sh`), systemd unit |
| `Dockerfile` | the same bot as a container, for the Ringmaster `worker` deployable |

## Run on a laptop (dev)

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
npm i -g @anthropic-ai/claude-code
cp .env.example .env     # fill SLACK_BOT_TOKEN / SLACK_APP_TOKEN; delete ANTHROPIC_* lines to use your own Claude login
set -a && . .env && set +a && .venv/bin/python main.py
```

## Run on a VM (the Feed Widget way)

**Where it runs today:** the shared demand/pfeed box `vm-demand-pfeed-pfeed-flink-1-prd-ase1`
(GCP project `meesho-demand-prd-0622`, zone `asia-southeast1-a`, Ubuntu 26.04, e2-standard-4, internal IP
`10.138.1.42`, VPN only). It is shared: Vivek's `paimon-probe.jar` holds **8080**, so the bot's health is on
**8090** and the standalone MCP on **8091** (`http://10.138.1.42:8091/mcp`); 8081 stays free for Flink REST.
Code `/opt/offers-bot`, env `/etc/offers-bot/env` (0600 root), state `/var/lib/offers-bot`, units
`offers-bot.service` + `offers-mcp.service`, service user `offersbot`.

SSH (first time per laptop, pushes your key to the instance metadata; needs `gcloud auth login` in a terminal):
```bash
gcloud compute ssh vm-demand-pfeed-pfeed-flink-1-prd-ase1 --zone asia-southeast1-a --project meesho-demand-prd-0622 --internal-ip
```
After that plain ssh works: `ssh -i ~/.ssh/google_compute_engine <you>@10.138.1.42`.

1. **Slack app** — api.slack.com/apps → Offers Bot → App Manifest → paste `slack-app-manifest.yaml`.
   Basic Information → App-Level Tokens → token with `connections:write` (`xapp-…`). Install → Bot User OAuth
   Token (`xoxb-…`). `/invite @Offers Bot` into the channels.
2. **LLM backend** — pick one and put it in `.env.vm` next to `main.py` (0600):
   - *Your own Claude login (testing):* run `claude setup-token` on the laptop, approve in the browser, and save the
     printed token as `CLAUDE_CODE_OAUTH_TOKEN=…`. The bot then uses model `claude-opus-4-6` directly against
     api.anthropic.com; usage counts against your seat and anyone with root on the VM can read the token.
   - *Bifrost key (team / prod):* `ai-gateway-portal.meeshogcp.in` (service `offers-bot`, team offers, env prd). The key must
   have provider **vertex** enabled with model `claude-opus-4-6`; the bot addresses the model as
   `vertex/claude-opus-4-6` (same as Feedie). Verify before deploying — a key without the provider answers
   `Provider 'vertex' is not allowed for this virtual key`:
   ```bash
   curl -s http://llm-gateway.prd.meesho.int/anthropic/v1/messages -H "Authorization: Bearer $VK" -H "anthropic-version: 2023-06-01" -H "content-type: application/json" -d '{"model":"vertex/claude-opus-4-6","max_tokens":5,"messages":[{"role":"user","content":"ping"}]}'
   ```
3. **Code** — from your laptop, VPN on:
   ```bash
   deploy/vm/deploy.sh satvik.dubey@10.138.1.42 -i ~/.ssh/google_compute_engine
   ```
   Tars this folder (minus `.env*`, `logs`, `eval/out`), copies it, runs `install.sh` as root: apt deps, node 22 +
   Claude Code CLI + `gh`, the `offersbot` user, code to `/opt/offers-bot`, venv, both systemd units. Idempotent —
   re-run for every update; `/etc/offers-bot/env` is never overwritten.
4. **Secrets** — from your laptop. Non-interactive when `.env` (Slack tokens) and `.env.vm`
   (`ANTHROPIC_BASE_URL` + `ANTHROPIC_AUTH_TOKEN`) exist next to `main.py`; otherwise it prompts (hidden):
   ```bash
   deploy/vm/push-secrets.sh satvik.dubey@10.138.1.42 -i ~/.ssh/google_compute_engine
   ```
   Writes `/etc/offers-bot/env` (0600 root) with Khoj disabled and the prd debug endpoints, restarts both units.
5. **Check**
   ```bash
   ssh -i ~/.ssh/google_compute_engine satvik.dubey@10.138.1.42 'curl -s localhost:8090/health; sudo journalctl -u offers-bot -n 30 --no-pager'
   ```
   Expect `Bolt app is running!` and `mcps=['ucl', 'smaran', 'offers', 'optin']`, then ask
   `@Offers Bot is offer-platform healthy?` in `#offers-test`. Stop the laptop copy first — two Socket Mode
   connections on one app token split the questions between them.

## Configuration files (edit → push → the VM pulls them)

| File | What it declares |
|---|---|
| `config/endpoints.yml` | every debug endpoint the bot may call (service base URL env, tool name, description, params with types/validation, route template or `by:`-switched routes, query mapping, `any_of`, `post` hooks, `composite` functions). `offers_tools.py` builds BOTH the in-process MCP tools and the `:8091/mcp` server from it. Add a GET route = add a block here; never add DELETE/POST. |
| `config/models.yml` | `pipeline` (`single` or `planner-reader`), the persona, and per-role model / effort / thinking budget / max turns for `main` (Opus: plans + writes) and `reader` (Sonnet: runs the checks, returns `[observed]` findings), plus caps. Env vars override single fields. |
| `skills/offers-oncall/` | the playbook (in the system prompt) and its references (read on demand). |

**Transports, for the record.** Bot ↔ Claude Code CLI: stdio (newline-delimited JSON, the SDK's bundled CLI). In-process
MCP tools: in-memory, no transport. `offers-mcp` on `:8091/mcp` and the UCL/Smaran MCPs: MCP streamable-HTTP over
HTTP/1.1 (uvicorn; no HTTP/2, no gRPC). Debug endpoints: plain HTTP/1.1 GET (aiohttp). Slack: Socket Mode WebSocket over
TLS. Anthropic API: HTTPS/1.1.

**Git sync on the VM.** `deploy/vm/sync.sh` runs every 5 min (`offers-bot-sync.timer`): it fetches `OFFERS_BOT_GIT_URL`
(`/etc/offers-bot/sync.env`; `OFFERS_BOT_GIT_SUBDIR` when the bot lives in a sub-folder such as `tools/offers-bot` in
offer-platform-go), and on a new commit rsyncs code/config/skills into `/opt/offers-bot`, re-installs requirements if they
changed and restarts both services. Auth is the read-only deploy key the installer generates at
`/etc/offers-bot/deploy_key` — add its `.pub` to the repo's Deploy keys. Secrets never come from git.

**Latency knobs** (`/etc/offers-bot/env`): `OFFERS_BOT_EFFORT` (medium; high = slower, more thorough),
`OFFERS_BOT_THINKING_TOKENS` (4000; the thinking budget between tool calls, 0 disables), `OFFERS_BOT_TIMEOUT_S` (600).
The playbook rides inside the system prompt (one cached prefix, no Read turn per question); `pom_snapshot` answers a
pid+sid question in one tool call instead of 8–12; the prompt tells the model to batch independent calls in one turn.

While it works, the "looking into it" line is edited every 60 s (`OFFERS_BOT_PROGRESS_S`) with the number of checks
done and the elapsed time, and becomes "answered in N min" at the end. Escalation-style questions take 4–7 min; the
wall-clock cap is 10 min (`OFFERS_BOT_TIMEOUT_S`), after which partial findings are posted.

Updates: edit → `deploy/vm/deploy.sh` again. Rotate a token → `push-secrets.sh` again.
Logs: `sudo journalctl -u offers-bot -f` / `-u offers-mcp`.

**Limits of the VM approach:** one Socket Mode connection per app token → exactly one instance; no autoscaling,
no ArgoCD history, no PD alerts unless you add them; the VM is a pet shared with another team's probe job. It is the
fastest way to get a bot in front of the team; when it sticks, move to the `Dockerfile` as a Ringmaster `worker`
(1 replica) like dbe-agent-service.

## Security notes
- Read-only by construction: `can_use_tool` allows only `mcp__*` tools and `gh api <GET>`; Write/Edit/WebFetch/
  Agent are disallowed. The system prompt also says so.
- Socket Mode = no public endpoint, no signing secret needed (`request_verification_enabled=False`).
- Secrets live only in `/etc/offers-bot/env` (0600 root); the unit runs as an unprivileged user with
  `ProtectSystem=strict`, writable only under `/var/lib/offers-bot`.
- Bifrost logs every request/response: keep supplier phone/email out of prompts; ids as opaque numbers are fine.
- Caps: `OFFERS_BOT_MAX_BUDGET_USD` (5) and `OFFERS_BOT_MAX_TURNS` (40) per question.
