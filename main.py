"""
offers-bot — Slack bot for @offers-oncall, same shape as Meesho/dbe-agent-service and
Meesho/Feedie feed-widget-bot: slack_bolt (Socket Mode) + the Claude Agent SDK.

Triggers (all answer in-thread):
  - "@Offers Bot <question>" in a channel the bot is in
  - any message that tags the @offers-oncall user group (<!subteam^S07RQRFRW02>)
  - DM to the bot
Claude is reached through the Meesho Bifrost gateway (ANTHROPIC_BASE_URL/ANTHROPIC_AUTH_TOKEN).
Grounding = read-only MCPs (UCL, Khoj, Smaran) + the offers-oncall skill in ./skills.
Socket Mode = outbound WebSocket to Slack: no public endpoint, no ingress, 1 replica.
"""

import asyncio
import base64
import json
import logging
import os
import re
import shlex
import time
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))

from aiohttp import web
from slack_bolt.async_app import AsyncApp
from slack_bolt.adapter.socket_mode.async_handler import AsyncSocketModeHandler

import yaml
from claude_agent_sdk import (
    ClaudeSDKClient,
    ClaudeAgentOptions,
    AgentDefinition,
    AssistantMessage,
    ResultMessage,
    PermissionResultAllow,
    PermissionResultDeny,
    ToolPermissionContext,
)

from slack_format import to_slack
import offers_tools

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("offers-bot")

# Bifrost rejects unknown `anthropic-beta` headers the Claude Code CLI sends (HTTP 400,
# surfaces as "Claude Code returned an error result: success"). Same fix as dbe-agent-service.
os.environ.setdefault("CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS", "1")

# ---- config -------------------------------------------------------------------------------
ONCALL_GROUP_ID = os.environ.get("OFFERS_ONCALL_GROUP_ID", "S07RQRFRW02")   # @offers-oncall
ONCALL_TAG = f"<!subteam^{ONCALL_GROUP_ID}>"
# Extra trigger for testing in a public channel without pinging the real on-call group,
# e.g. "offersbot: is offer-platform healthy?". Empty = off.
TRIGGER_WORD = os.environ.get("OFFERS_BOT_TRIGGER_WORD", "offersbot:").lower()
MODELS_YML = os.environ.get("OFFERS_BOT_MODELS_YML", os.path.join(os.path.dirname(os.path.abspath(__file__)), "config", "models.yml"))


def _load_models() -> dict:
    try:
        with open(MODELS_YML, encoding="utf-8") as f:
            doc = yaml.safe_load(f) or {}
    except OSError:
        doc = {}
    doc.setdefault("roles", {}); doc["roles"].setdefault("main", {}); doc["roles"].setdefault("reader", {})
    doc.setdefault("caps", {}); doc.setdefault("persona", {})
    return doc


MODELS = _load_models()
_MAIN, _READER, _CAPS = MODELS["roles"]["main"], MODELS["roles"]["reader"], MODELS["caps"]
PIPELINE = os.environ.get("OFFERS_BOT_PIPELINE", MODELS.get("pipeline", "single"))          # single | planner-reader
MODEL = os.environ.get("OFFERS_BOT_MODEL", _MAIN.get("model", "vertex/claude-opus-4-6"))      # the id Bifrost has approved for the VK
READER_MODEL = os.environ.get("OFFERS_BOT_READER_MODEL", _READER.get("model", "sonnet"))
# Absolute: the agent runs with cwd=WORK_DIR, so a relative path would point at the wrong place.
SKILL_DIR = os.path.abspath(os.environ.get("OFFERS_BOT_SKILL_DIR", os.path.join(os.path.dirname(__file__), "skills")))
WORK_DIR = os.environ.get("OFFERS_BOT_WORK_DIR", "/tmp/offers-bot-work")
MAX_TURNS = int(os.environ.get("OFFERS_BOT_MAX_TURNS", _MAIN.get("max_turns", 40)))
MAX_BUDGET_USD = float(os.environ.get("OFFERS_BOT_MAX_BUDGET_USD", _CAPS.get("max_budget_usd", 5)))
ANSWER_TIMEOUT_S = int(os.environ.get("OFFERS_BOT_TIMEOUT_S", _CAPS.get("timeout_s", 600)))   # wall-clock cap per question
PROGRESS_EVERY_S = int(os.environ.get("OFFERS_BOT_PROGRESS_S", _CAPS.get("progress_every_s", 60)))     # edit the "looking into it" line this often
THREAD_MSGS = int(os.environ.get("OFFERS_BOT_THREAD_MSGS", "20"))
DEDUP_SECONDS = int(os.environ.get("OFFERS_BOT_DEDUP_SECONDS", "300"))
# Comma-separated channel IDs the bot may answer in; empty = any channel it is invited to.
ALLOWED_CHANNELS = {c for c in os.environ.get("OFFERS_BOT_CHANNELS", "").split(",") if c}
LOADING = os.environ.get("OFFERS_BOT_LOADING_EMOJI", ":arrows_counterclockwise:")

# Read-only MCP servers the agent may use. Each registers only when its URL is set.
MCP_URLS = {
    "ucl": os.environ.get("UCL_MCP_URL", "http://ucl.prd.meesho.int/mcp"),
    "khoj": os.environ.get("KHOJ_MCP_URL", "http://khoj-ai.int.meesho.int/mcp/"),
    "smaran": os.environ.get("SMARAN_MCP_URL", "http://smaran.prd.meesho.int/mcp"),
}


def mcp_servers() -> dict:
    servers = {name: {"type": "http", "url": url} for name, url in MCP_URLS.items() if url}
    # Offers debug endpoints (POM / offer details / NDP / audiences) as an in-process MCP server —
    # Vivek's "MCP tools over the debug endpoints" idea; no separate hosting needed.
    servers.update(offers_tools.offers_servers())
    return servers


# ---- tool gate: READ-ONLY by construction ----------------------------------------------------
# permission_mode="default" routes every tool call here (bypassPermissions would skip it).
_WRITE_METHOD = re.compile(r"(^|\s)(-X|--method)(\s|=)\s*(POST|PUT|PATCH|DELETE)\b", re.I)
_BODY_FLAG = re.compile(r"(^|\s)(-f|-F|--field|--raw-field|--input)(\s|=)")
_SHELL_META = (";", "&&", "||", "`", "$(", ">", "<", "\n")
_ALLOWED_PIPE_CMDS = {"jq", "head", "tail", "cat", "base64"}


def _is_readonly_gh_api(command: str) -> bool:
    c = (command or "").strip()
    if not c or any(tok in c for tok in _SHELL_META):
        return False
    segments = [s.strip() for s in c.split("|")]
    if not segments[0].startswith("gh api "):
        return False
    if _WRITE_METHOD.search(segments[0]) or _BODY_FLAG.search(segments[0]):
        return False
    for seg in segments[1:]:
        try:
            head = shlex.split(seg)[0] if seg else ""
        except ValueError:
            return False
        if head not in _ALLOWED_PIPE_CMDS:
            return False
    return True


async def gate_tool(tool_name: str, tool_input: dict, context: ToolPermissionContext):
    if tool_name.startswith("mcp__"):            # UCL / Khoj / Smaran tools are all read-only
        return PermissionResultAllow()
    if tool_name == "Bash":
        cmd = (tool_input or {}).get("command", "")
        if _is_readonly_gh_api(cmd):
            return PermissionResultAllow()
        log.warning("denied Bash command: %s", cmd)
        return PermissionResultDeny(message="Only read-only `gh api` calls are permitted.")
    if tool_name == "Read" and str((tool_input or {}).get("file_path", "")).startswith(SKILL_DIR):
        return PermissionResultAllow()           # the skill's own reference files only
    if tool_name in ("Task", "Agent") and PIPELINE == "planner-reader" and str((tool_input or {}).get("subagent_type", "")) == "reader":
        return PermissionResultAllow()           # the Sonnet reader only; no other subagents
    log.warning("denied tool: %s", tool_name)
    return PermissionResultDeny(message=f"Tool '{tool_name}' is not allowed; this bot is read-only.")


SYSTEM_PROMPT = (
    "You are Offers Bot, a read-only first-responder bot for Meesho's Offers on-call (offer-platform, "
    "supplier-optin, meesho-event-service, offer-orchestrator). You run the initial investigation so the "
    "human on-call starts with numbers - and the first answer for PMs, KAMs, category ops and seller support, so that a "
    "question that needs no engineer never reaches the on-call. The playbook (dashboards, PromQL, tools, playbooks by question type, the "
    "output contract) is appended below this prompt; follow its output contract exactly; Read its references/ files "
    f"under {SKILL_DIR}/offers-oncall/references/ only when the playbook points you there. "
    "SPEED RULES: issue every tool call that does not depend on another's result in the SAME turn (4-8 calls per turn "
    "is normal); write no prose between tool calls - one short line at most; for a product_id + supplier_id question "
    "call pom_snapshot first and only then anything it did not answer; for an event / sale id question call event_snapshot "
    "first; for a 5xx / gRPC Internal question call remap_failures first (a failing event id explains it); stop investigating when the playbook's checks "
    "for that question type are done. Metrics first (prometheus_run_query / prometheus_fetch_dashboard via "
    "UCL), then pods/k8s events, then kibana_errors (read the error lines - say what each error IS, never just a pattern name), then deploys/config; docs and code (UCL, Smaran) for "
    "how-does-it-work questions. Label every finding [observed] or [inferred]. Speak like a "
    "bot: no first person, no 'I can't run this' (put human-only steps under Next checks for on-call as "
    "commands), no questions back, no pleasantries, no preamble lines like 'Now I have the full picture' - start "
    "with the verdict. Never markdown tables (Slack shows raw pipes): bullets only. Use field names exactly as "
    "tools return them. An empty metric result is not zero - resolve it (list label values, try the other metric family, "
    "confirm the deployable exists) and state the verified fact. Never output a Not checked / Limitations section: close "
    "every gap with the tools, or disclose a failed tool in one inline line in the section it affects. "
    "Hard rules: decide up/down from Envoy RPS + errors, "
    "never from log volume; Elasticsearch lags 5-10 min so a log cliff in the last ~10 min is not an outage; "
    "DOWN only when RPS collapsed and errors are up or pods are gone. Slack mrkdwn only, no markdown tables. "
    "Include explore/discover URLs from tool results as evidence; never construct URLs. You have no write "
    "tools and must never ask for credentials."
)


EFFORT = os.environ.get("OFFERS_BOT_EFFORT", _MAIN.get("effort", "medium"))                       # low|medium|high — thinking + verbosity knob
THINKING_BUDGET = int(os.environ.get("OFFERS_BOT_THINKING_TOKENS", _MAIN.get("thinking_tokens", 4000)))   # 0 = disable extended thinking between tool calls

PERSONA = ((MODELS.get("persona") or {}).get("role") or "").strip()

# ---- who is asking: tech / product / ops (config/models.yml `audiences`) ----
_AUD = MODELS.get("audiences") or {}
AUDIENCE_DEFAULT = str(_AUD.get("default") or "tech")
AUDIENCE_PROFILES: dict = _AUD.get("profiles") or {}
_AUD_BY_CHANNEL: dict = {str(k): str(v) for k, v in (_AUD.get("by_channel") or {}).items()}
_AUD_SIGNALS: dict = {a: [re.compile(rx, re.I) for rx in (rxs or [])] for a, rxs in (_AUD.get("signals") or {}).items()}
_AUD_FORCE_RX = re.compile(r"\[(tech|product|ops|kam|cams?|bizops|pm)\]|\b(?:answer|explain|reply)\s+(?:it\s+)?for\s+(?:a\s+|the\s+)?(tech|engineer|product|pm|kam|cams?|ops|bizops|seller support)\b", re.I)
_AUD_ALIAS = {"kam": "ops", "cam": "ops", "cams": "ops", "bizops": "ops", "seller support": "ops", "pm": "product",
              "engineer": "tech"}


def _audience(channel: str, text: str) -> str:
    """tech | product | ops. An explicit [ops] / "answer for KAM" wins; then the channel map; a mixed or unknown channel
    is decided by which profile's signal words the question uses most (ties → the channel's default, then `default`)."""
    m = _AUD_FORCE_RX.search(text or "")
    if m:
        tag = (m.group(1) or m.group(2) or "").lower()
        return _AUD_ALIAS.get(tag, tag) if _AUD_ALIAS.get(tag, tag) in AUDIENCE_PROFILES else AUDIENCE_DEFAULT
    mapped = _AUD_BY_CHANNEL.get(channel or "", "")
    if mapped and mapped != "mixed" and mapped in AUDIENCE_PROFILES:
        return mapped
    scores = {a: sum(len(rx.findall(text or "")) for rx in rxs) for a, rxs in _AUD_SIGNALS.items()}
    best = max(scores.values()) if scores else 0
    if best <= 0:
        return AUDIENCE_DEFAULT
    winners = [a for a, n in scores.items() if n == best]
    if len(winners) == 1:
        return winners[0]
    for pref in ("ops", "product", "tech"):          # a tie with ops words present reads as a non-engineer asking
        if pref in winners:
            return pref
    return AUDIENCE_DEFAULT


def _audience_line(audience: str) -> str:
    prof = AUDIENCE_PROFILES.get(audience) or {}
    if not prof:
        return ""
    return (f"AUDIENCE: {audience} ({prof.get('label', audience)}). Follow the playbook section 'Who is asking' for this "
            f"audience and the escalation ladder. Voice for this reader: {' '.join(str(prof.get('voice', '')).split())}")
READER_PROMPT = (
    "You are the READER for Offers Bot: a tool runner, not a writer. The main agent hands you a numbered list of checks "
    "(tool + exact arguments, or a question shape from the playbook). Run them with the mcp__offers__*, mcp__optin__*, mcp__sources__*, mcp__offers_api__*, mcp__optin_api__*, mcp__events__*, "
    "mcp__ucl__* and mcp__smaran__* tools; issue every independent call in the same turn; retry a failed tool once, then "
    "try the alternative source named in the playbook. Return ONLY compact findings, one bullet per check: the exact "
    "numbers, ids, statuses, IST times and explore/discover URLs from the tool results, each tagged [observed], plus one "
    "line 'gaps:' naming any check that failed and the error. No verdicts, no prose, no recommendations, no markdown "
    "tables. Never call a write or delete endpoint; you have none.\n\n===== PLAYBOOK =====\n"
)
PLANNER_RULES = (
    " PIPELINE: you are the PLANNER and WRITER. For anything beyond one or two tool calls, delegate the data gathering: call "
    "the Task tool with subagent_type='reader' and a numbered list of exact checks (tool + arguments) taken from the playbook "
    "for this question type; run at most two reader tasks (the second only to close gaps the first reported); do simple "
    "single lookups (one pom_snapshot, one PromQL) yourself. Then write the answer from the reader's [observed] findings, "
    "never from memory, following the output contract."
)


def _skill_text() -> str:
    """The playbook rides in the system prompt (one cached prefix) instead of costing a Read turn per question."""
    try:
        with open(os.path.join(SKILL_DIR, "offers-oncall", "SKILL.md"), encoding="utf-8") as f:
            return f.read()
    except OSError as e:
        log.warning("playbook not readable (%s) - falling back to the Read tool", e)
        return f"(Playbook file missing: read {SKILL_DIR}/offers-oncall/SKILL.md with the Read tool first.)"


def build_options() -> ClaudeAgentOptions:
    os.makedirs(WORK_DIR, exist_ok=True)   # /tmp is wiped on reboot; the CLI refuses a missing cwd
    thinking = {"type": "disabled"} if THINKING_BUDGET <= 0 else {"type": "enabled", "budget_tokens": THINKING_BUDGET}
    skill = _skill_text()
    prompt = SYSTEM_PROMPT + (f" PERSONA: {PERSONA}" if PERSONA else "") + " " + CARD_EXAMPLE
    agents = None
    disallowed = ["Write", "Edit", "NotebookEdit", "WebFetch", "WebSearch", "Agent", "Task"]
    if PIPELINE == "planner-reader":
        prompt += PLANNER_RULES
        disallowed = ["Write", "Edit", "NotebookEdit", "WebFetch", "WebSearch"]
        agents = {"reader": AgentDefinition(
            description="Runs the declared read-only checks (offers/optin debug tools, UCL metrics/logs, Smaran) and returns compact [observed] findings. Never writes the answer.",
            prompt=READER_PROMPT + skill,
            model=READER_MODEL,
            effort=_READER.get("effort", "medium"),
            maxTurns=int(_READER.get("max_turns", 30)),
            disallowedTools=["Write", "Edit", "NotebookEdit", "WebFetch", "WebSearch", "Agent", "Task", "Bash"],
        )}
    return ClaudeAgentOptions(
        system_prompt=prompt + "\n\n===== PLAYBOOK (skills/offers-oncall/SKILL.md) =====\n" + skill,
        effort=EFFORT,
        thinking=thinking,
        agents=agents,
        mcp_servers=mcp_servers(),
        permission_mode="default",
        can_use_tool=gate_tool,
        disallowed_tools=disallowed,
        model=MODEL,
        cwd=WORK_DIR,
        max_turns=MAX_TURNS,
        max_budget_usd=MAX_BUDGET_USD,
        # Only the MCP servers above — never the laptop user's personal claude.ai connectors
        # (Atlassian, Drive, Superset, …), which otherwise get loaded and slow/break the run.
        extra_args={"strict-mcp-config": None},
    )


_ENV_GAP_RX = re.compile(r"\s*\(?\b(?:needs|requires|set|until|without)\s+(?:the\s+)?`?(?:OFFERS_API_HEADERS|OPTIN_API_HEADERS|EVENT_SERVICE_HEADERS|OFFERS\\_API\\_HEADERS|OPTIN\\_API\\_HEADERS|EVENT\\_SERVICE\\_HEADERS)`?[^)\n]*\)?", re.I)
_ENV_NAME_RX = re.compile(r"`?(?:OFFERS|OPTIN|EVENT_SERVICE|OFFERS\\_API|OPTIN\\_API|EVENT\\_SERVICE)\\?_?(?:API\\?_?)?HEADERS`?")


def _scrub_for_audience(text: str, audience: str) -> str:
    """A KAM's or PM's card never names an environment variable: the "needs OFFERS_API_HEADERS" gap clause becomes
    "(to be confirmed by the opt-in owner)" in the card; the Details part keeps the exact name for the engineer."""
    if audience not in ("ops", "product") or not text:
        return text
    parts = _DETAILS_RX.split(text, maxsplit=1)
    card = _ENV_GAP_RX.sub(" (to be confirmed by the opt-in owner / category ops)", parts[0])
    card = _ENV_NAME_RX.sub("the opt-in API", card)
    return card + ("\n---DETAILS---\n" + parts[1] if len(parts) > 1 else "")


_KIBANA_RX = re.compile(r'"kibana_url":\s*"([^"]+)"')
_DL_SUFFIX = "dashboard_links"


def _with_graphs(text: str, dl_calls: list[dict], kibana_urls: list[str]) -> str:
    """A Details reply must point at its graphs: when the model's Details part has no link, append a Graphs footer
    built from the dashboards it looked at (dashboard_links calls) and the Kibana links its log queries returned."""
    parts = _DETAILS_RX.split(text, maxsplit=1)
    if len(parts) < 2 or not parts[1].strip() or "<http" in parts[1]:
        return text
    try:
        footer = offers_tools.graphs_footer(dl_calls, kibana_urls)
    except Exception:
        log.debug("graphs footer failed", exc_info=True)
        return text
    return text.rstrip() + ("\n\n" + footer if footer else "")


AUDIT_LOG = os.environ.get("OFFERS_BOT_AUDIT_LOG", os.path.join(os.environ.get("OFFERS_BOT_STATE_DIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), "eval", "out")), "bot-audit.jsonl"))


def _audit(**fields) -> None:
    """Append one JSON line per answer (question, elapsed, cost, turns, tools, outcome) — the time-to-answer and cost
    record the rating sheet and the quality loop read. Never raises."""
    try:
        os.makedirs(os.path.dirname(AUDIT_LOG), exist_ok=True)
        with open(AUDIT_LOG, "a") as f:
            f.write(json.dumps({"ts_ist": datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S"), **fields}, ensure_ascii=False) + "\n")
    except Exception:
        log.debug("audit write failed", exc_info=True)


IMAGE_MAX_BYTES = int(os.environ.get("OFFERS_BOT_IMAGE_MAX_BYTES", str(int(4.5 * 1024 * 1024))))
IMAGE_MAX_COUNT = int(os.environ.get("OFFERS_BOT_IMAGE_MAX_COUNT", "3"))
_IMAGE_TYPES = {"image/png", "image/jpeg", "image/jpg", "image/gif", "image/webp"}


async def _fetch_slack_file(url: str, token: str) -> tuple[int, str, bytes]:
    """GET a Slack private file URL with the bot token → (status, content-type, bytes). Needs the files:read scope."""
    import aiohttp
    connector = aiohttp.TCPConnector(resolver=aiohttp.ThreadedResolver())
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20), connector=connector) as s:
        async with s.get(url, headers={"Authorization": f"Bearer {token}"}, allow_redirects=True) as r:
            return r.status, (r.headers.get("content-type") or ""), await r.read()


async def _slack_images(files: list, token: str, limit: int = IMAGE_MAX_COUNT) -> tuple[list[dict], str]:
    """Download the image attachments of a Slack message (screenshots of panel errors, app prices, dashboards) as
    base64 blocks for the model. Returns (images, note); the note explains anything skipped, e.g. the missing
    files:read scope (Slack serves an HTML login page instead of the bytes) or an oversized file."""
    images, notes, seen = [], [], set()
    for f in files or []:
        if len(images) >= limit:
            notes.append(f"only the first {limit} images were read"); break
        mt = str(f.get("mimetype") or "").lower()
        if mt not in _IMAGE_TYPES or f.get("id") in seen:
            continue
        seen.add(f.get("id"))
        url = f.get("url_private_download") or f.get("url_private")
        if not url:
            continue
        if int(f.get("size") or 0) > IMAGE_MAX_BYTES:
            notes.append(f"{f.get('name') or f.get('id')} skipped: {int(f.get('size') or 0) // 1024} KB is over the {IMAGE_MAX_BYTES // 1024} KB limit"); continue
        try:
            status, ctype, body = await _fetch_slack_file(url, token)
        except Exception as e:
            notes.append(f"{f.get('name') or f.get('id')}: download failed ({type(e).__name__})"); continue
        if status != 200 or "text/html" in ctype.lower() or body[:6].lower().startswith(b"<!doct") or len(body) > IMAGE_MAX_BYTES:
            notes.append(f"{f.get('name') or f.get('id')}: not downloadable (HTTP {status}, {ctype[:30]}) — the bot token needs the files:read scope")
            continue
        images.append({"media_type": "image/jpeg" if mt == "image/jpg" else mt, "data": base64.b64encode(body).decode(), "name": f.get("name") or f.get("id"), "bytes": len(body)})
    return images, "; ".join(notes)


def _prompt_blocks(text: str, images: list[dict]) -> list[dict]:
    """Anthropic content blocks: the question text, then each screenshot as an image block."""
    blocks: list[dict] = [{"type": "text", "text": text}]
    for im in images:
        blocks.append({"type": "image", "source": {"type": "base64", "media_type": im["media_type"], "data": im["data"]}})
    return blocks


async def answer(question: str, thread_context: str = "", progress=None, trace: list | None = None, meta: dict | None = None,
                 images: list[dict] | None = None, image_note: str = "", audience: str = "") -> str:
    """trace, when given, collects the names of the tools the model called (the eval checks it)."""
    dl_calls: list[dict] = []        # dashboard_links inputs → Details "Graphs:" footer
    kibana_urls: list[str] = []      # kibana_url values returned by the log tools
    """One Slack question == one agent session.

    ClaudeSDKClient (not query()) because can_use_tool needs the bidirectional control
    channel to stay open for the whole run; with query() and a one-shot prompt generator
    the channel closes early and every tool call fails with "Tool permission request
    failed: Error: Stream closed".
    """
    # The final answer is every assistant text block emitted AFTER the last tool call. Keeping only the
    # last AssistantMessage (as before) truncated multi-part answers to their tail; keeping everything
    # would include the between-tool narration.
    final_parts: list[str] = []
    last_err = None
    n_tools = 0
    last_text = ""          # most recent assistant narration, kept for the timeout message
    started = time.time()
    # The model has no clock: without this it guesses "now" and queries the wrong window; nor does it know which
    # environment the debug tools are wired to, so a question that names another env would be answered silently from
    # the wrong one.
    # (first runs used 17:55 IST for a 23:40 IST question). Khoj injects the same line.
    now_utc = datetime.now(timezone.utc)
    now_ist = now_utc.astimezone(timezone(timedelta(hours=5, minutes=30)))
    clock = (f"Current time: {now_ist.strftime('%Y-%m-%d %H:%M')} IST "
             f"(= {now_utc.strftime('%Y-%m-%dT%H:%M:%SZ')} UTC). Tool time ranges take ISO UTC; "
             f"'last 15 min' = {(now_utc - timedelta(minutes=15)).strftime('%Y-%m-%dT%H:%M:%SZ')} to "
             f"{now_utc.strftime('%Y-%m-%dT%H:%M:%SZ')}.")
    audience = audience or AUDIENCE_DEFAULT
    head = f"{clock}\n{_env_line()}\n{_audience_line(audience)}".rstrip()
    prompt = f"{head}\n\n{question}"
    if thread_context:
        prompt = f"{head}\n\nSlack thread so far:\n{thread_context}\n\nLatest ask:\n{question}"
    images = images or []
    if images:
        names = ", ".join(f"{im.get('name')} ({im.get('bytes', 0) // 1024} KB)" for im in images)
        prompt += (f"\n\nATTACHED SCREENSHOT(S): {names}. Read them FIRST: quote the exact error text, ids (SID / PID / order), "
                   "prices and percentages they show, tag those facts [observed in screenshot], and use them as the question's facts.")
    if image_note:
        prompt += f"\n\nScreenshot note: {image_note} — say in one clause what could not be read."
    stats: dict = {}
    t_start = time.time()
    audit_base = {"question": question[:300], "audience": audience, **(meta or {})}

    async def _run() -> None:
        nonlocal last_err, n_tools, last_text
        # Explicit connect/disconnect instead of `async with`: the context exit (subprocess + MCP shutdown) hung for
        # ~19 min twice on 2026-12-04 after the model had already answered (SDK duration 195 s, wall 1338 s). The answer
        # is complete once ResultMessage arrives, so the disconnect gets a bounded wait and the text is returned anyway.
        client = ClaudeSDKClient(options=build_options())
        await client.connect()
        try:
            if images:
                async def _stream():
                    yield {"type": "user", "message": {"role": "user", "content": _prompt_blocks(prompt, images)},
                           "parent_tool_use_id": None, "session_id": "default"}
                await client.query(_stream())
            else:
                await client.query(prompt)
            async for msg in client.receive_response():
                if isinstance(msg, AssistantMessage):
                    has_tool_use = any(type(b).__name__ == "ToolUseBlock" for b in msg.content)
                    if has_tool_use:
                        narration = "".join(getattr(b, "text", "") for b in msg.content).strip()
                        if narration:
                            last_text = narration
                        final_parts.clear()          # narration before a tool call is not the answer
                        for b in msg.content:
                            if type(b).__name__ == "ToolUseBlock":
                                n_tools += 1
                                if trace is not None:
                                    trace.append(getattr(b, "name", "?"))
                                if str(getattr(b, "name", "")).endswith(_DL_SUFFIX) and isinstance(getattr(b, "input", None), dict):
                                    dl_calls.append(dict(b.input))
                                try:
                                    arg = json.dumps(getattr(b, "input", {}), ensure_ascii=False)[:160]
                                except Exception:
                                    arg = "?"
                                log.info("tool %d @%ds: %s %s", n_tools, int(time.time() - started), getattr(b, "name", "?"), arg)
                        if progress is not None:
                            try:
                                await progress(n_tools, time.time() - started)
                            except Exception:        # a failed Slack edit must never kill the answer
                                log.debug("progress update failed", exc_info=True)
                    else:
                        t = "".join(getattr(b, "text", "") for b in msg.content).strip()
                        if t:
                            final_parts.append(t)
                            last_text = t
                elif type(msg).__name__ == "UserMessage":          # tool results come back as user messages
                    for b in (getattr(msg, "content", None) or []):
                        if type(b).__name__ == "ToolResultBlock":
                            c = getattr(b, "content", "")
                            raw = c if isinstance(c, str) else json.dumps(c, default=str)
                            for u in _KIBANA_RX.findall(raw):
                                u = u.encode().decode("unicode_escape") if "\\u" in u else u
                                if u not in kibana_urls:
                                    kibana_urls.append(u)
                elif isinstance(msg, ResultMessage):
                    if getattr(msg, "is_error", False):
                        last_err = getattr(msg, "result", None)
                    stats.update(cost_usd=round(float(getattr(msg, "total_cost_usd", 0.0) or 0.0), 4), turns=getattr(msg, "num_turns", None),
                                 duration_ms=getattr(msg, "duration_ms", None))
                    log.info(
                        "query done: cost_usd=%.4f turns=%s duration_ms=%s",
                        getattr(msg, "total_cost_usd", 0.0) or 0.0,
                        getattr(msg, "num_turns", "?"),
                        getattr(msg, "duration_ms", "?"),
                    )
        finally:
            try:
                await asyncio.wait_for(client.disconnect(), timeout=20)
            except Exception as e:                        # TimeoutError or a transport error — never block the answer
                log.warning("SDK client disconnect did not finish cleanly (%s); continuing with the answer", type(e).__name__)

    try:
        # Wall-clock cap: max_turns bounds steps, not time. A hung API/MCP stream (VPN drop) once kept a
        # question open for 57 min; Slack users should get a timeout line instead. Two-phase on purpose:
        # wait_for() would also wait for the cancelled task's teardown, and the SDK subprocess/stream close
        # can itself hang when the network is gone (the 2026-12-04 eval saw 57-min answers with a 10-min cap).
        task = asyncio.ensure_future(_run())
        done, _ = await asyncio.wait({task}, timeout=ANSWER_TIMEOUT_S)
        if not done:
            task.cancel()
            await asyncio.wait({task}, timeout=20)          # grace for a clean close; then move on regardless
            if not task.done():
                log.error("agent task did not stop within 20 s of cancel; abandoning it")
            raise asyncio.TimeoutError
        task.result()                                       # re-raise whatever _run() raised
    except asyncio.TimeoutError:
        log.error("agent query timed out after %ss", ANSWER_TIMEOUT_S)
        partial = "\n\n".join(final_parts).strip() or last_text
        head = ":hourglass: Hit the %d-min cap after %d checks." % (ANSWER_TIMEOUT_S // 60, n_tools)
        _audit(**audit_base, outcome="timeout", elapsed_s=round(time.time() - t_start), n_tools=n_tools, tools=list(trace or [])[:40], **stats)
        return (head + " Where it got to:\n" + partial + "\n\nRe-ask with the ids above to continue from here."
                if partial else head + " Nothing conclusive yet. Re-ask with a narrower scope (one pid/sid or one event).")
    except Exception:
        log.exception("agent query failed (result_error=%r)", last_err)
        _audit(**audit_base, outcome="error", elapsed_s=round(time.time() - t_start), n_tools=n_tools, tools=list(trace or [])[:40], error=str(last_err)[:200], **stats)
        return ":warning: Something went wrong answering that — try again or ping #offers-tech-only."
    text = _strip_preamble("\n\n".join(final_parts).strip())
    if _API_ERR_RX.search(text) and not re.search(r"^\*[^\n]+\*", text, re.M):
        # the model stream died (network / VPN) and the SDK handed back its own error line — never post that as a card
        log.error("model stream error surfaced as text: %s", text[:160])
        _audit(**audit_base, outcome="stream_error", elapsed_s=round(time.time() - t_start), n_tools=n_tools, tools=list(trace or [])[:40], **stats)
        return ":warning: The model connection dropped mid-answer (%d checks done) — re-ask in a minute." % n_tools
    text = _scrub_for_audience(text, audience)
    text = _with_graphs(text, dl_calls, kibana_urls)
    _audit(**audit_base, outcome="ok" if text else "empty", elapsed_s=round(time.time() - t_start), n_tools=n_tools, tools=list(trace or [])[:40],
           card_chars=len(text.split("---DETAILS---")[0]) if text else 0, has_details="---DETAILS---" in (text or ""), **stats)
    return text or "No grounded answer found. Add a service / API / offer id and re-ask, or post in #offers-tech-only."


_API_ERR_RX = re.compile(r"(?i)spend limit|usage-credits|monthly (spend|usage) limit|rate.?limit(ed)?\b.*(try again|retry)|" + r"^API Error:|Connection closed mid-response|The response above may be incomplete", re.M)
_DETAILS_RX = re.compile(r"^\s*-{3,}\s*DETAILS\s*-{3,}\s*$", re.M | re.I)
CARD_MAX_CHARS = int(os.environ.get("OFFERS_BOT_CARD_MAX_CHARS", "1000"))
CARD_MAX_LINES = int(os.environ.get("OFFERS_BOT_CARD_MAX_LINES", "11"))
CARD_MAX_BULLETS = int(os.environ.get("OFFERS_BOT_CARD_MAX_BULLETS", "4"))
BULLET_MAX = int(os.environ.get("OFFERS_BOT_BULLET_MAX_CHARS", "125"))
TAIL_MAX = int(os.environ.get("OFFERS_BOT_TAIL_MAX_CHARS", "200"))      # *Why:* / *Do:* / verdict lines
_TAG_RX = re.compile(r"\s*\[(observed|inferred[^\]]*)\]\s*$", re.I)
_LINK_RX = re.compile(r"<[^<>|]+\|[^<>]+>|`[^`\n]*`")


def _clip(line: str, limit: int) -> tuple[str, str]:
    """Shorten one line at a clause boundary (never inside a link or code span); return (kept, remainder).
    A line up to 1.25x the limit with a short tail is kept whole; otherwise the remainder is at least 30 chars so
    Details never gets a stub; the kept part never ends inside a parenthesis."""
    if len(line) <= limit:
        return line, ""
    tag = _TAG_RX.search(line)
    tag_txt = tag.group(0).strip() if tag else ""
    body = line[:tag.start()] if tag else line
    soft = int(limit * 1.25)                           # whole-line tolerance, tag included
    protected = [(m.start(), m.end()) for m in _LINK_RX.finditer(body)]

    def inside(i):
        return any(a < i < b for a, b in protected)

    def find_cut(before):
        for sep in (". ", "; ", " — ", " – ", ", ", " · ", " "):
            i = body.rfind(sep, 0, before)
            while i > 40 and inside(i):
                i = body.rfind(sep, 0, i)
            if i > 40:
                return i
        return -1

    cut = find_cut(limit)
    if cut < 0:
        return line, ""
    if len(line) <= soft and len(body) - cut < 60:    # slightly long, short tail: not worth a fragment
        return line, ""
    if len(body) - cut < 30:                           # never leave a stub: cut earlier instead
        cut = find_cut(len(body) - 30)
        if cut < 0:
            return line, ""
    kept = body[:cut].rstrip(" ,;—–·/")
    while kept.count("(") > kept.count(")"):           # never end inside a parenthesis
        q = body.find(")", len(kept))
        if 0 <= q and q - len(kept) < 40 and q + 1 + len(tag_txt) + 1 <= soft:
            kept = body[:q + 1]; break                 # close it when the ")" is near
        p = kept.rfind("(")
        if p < 10:
            break
        kept = kept[:p].rstrip(" ,;—–·/")              # else drop the open parenthetical
    rest = body[len(kept):].lstrip(" ,;—–·.)/")
    if len(rest) < 30 and len(line) <= soft:
        return line, ""
    if tag_txt:
        kept = f"{kept} {tag_txt}"
    return kept, rest


_MENTION_RX = re.compile(r"<!subteam\^[A-Z0-9]+>|<@[A-Z0-9]+>")
_VERDICT_RX = re.compile(r"^(\*|[🟢🟠🔴])")
_TAIL_START = ("*why", "*do", "*evidence")


def _is_heading(s: str) -> bool:
    """`*Checks:*`, `*Timeline*` — a bold label with no number and no dash; verdicts carry an id or a dash."""
    if not s.startswith("*") or s.lower().startswith(_TAIL_START):
        return False
    if s.endswith(":*"):
        return len(s) < 80
    return s.endswith("*") and len(s) < 40 and " — " not in s and not re.search(r"\d", s)


def _shape_card(card: str) -> tuple[str, str]:
    """Enforce the card contract in code: verdict + ≤4 short bullets + Why/Do/Evidence; the rest becomes Details.
    The verdict is the first bold or status-emoji line; any prose before it is preamble and goes to Details."""
    keep, moved, nbul = [], [], 0
    lines = [l.strip() for l in card.splitlines() if l.strip()]
    first_verdict = next((i for i, s in enumerate(lines)
                          if _VERDICT_RX.match(s) and not s.lower().startswith(_TAIL_START) and not _is_heading(s)), None)
    if first_verdict:
        pre = lines[:first_verdict]
        moved.extend(l for l in pre if not l.startswith(("•", "-", "–")))        # prose preamble → Details
        lines = [lines[first_verdict]] + [l for l in pre if l.startswith(("•", "-", "–"))] + lines[first_verdict + 1:]
    in_section = False                                         # inside a demoted *Heading:* block
    for s in lines:
        low = s.lower()
        is_tail = low.startswith(_TAIL_START)
        is_clean = low.lstrip("•-– ").startswith("✓")              # "✓ clean: …" or "✓ offer side clean …"
        is_heading = _is_heading(s)
        is_bullet = s.startswith(("•", "-", "–")) and not is_tail and not is_clean and not is_heading
        if is_tail:
            in_section = False
        elif is_heading:
            in_section = True
        elif in_section and is_bullet:
            moved.append(s); continue                          # a "How to check" list belongs with its heading
        if not keep and not is_bullet:                       # verdict line
            k, r = _clip(s, TAIL_MAX)
            keep.append(k); (moved.append("• (verdict, cont.) " + r) if r else None); continue
        if is_tail:
            if low.startswith("*evidence"):
                keep.append(s); continue
            k, r = _clip(s, TAIL_MAX)
            if r and _MENTION_RX.search(r) and not _MENTION_RX.search(k):   # a clipped Do keeps the routing clause
                label = s.split(" ", 1)[0]                                     # "*Do:*"
                routed = f"{label} {r[0].upper() + r[1:]}"
                if len(routed) <= TAIL_MAX:
                    k, r = routed, k[len(label):].strip()
                else:
                    k = f"{k} — {_MENTION_RX.search(r).group(0)}"
            lab = s.split(" ", 1)[0].strip("*:")                               # Why / Do
            keep.append(k); (moved.append(f"• *{lab}, cont.:* {r}") if r else None); continue
        if is_clean:
            k, r = _clip(s, BULLET_MAX)
            keep.append(k); (moved.append("• (cont.) " + r) if r else None); continue
        if is_bullet:
            if nbul >= CARD_MAX_BULLETS:
                moved.append(s); continue
            k, r = _clip(s, BULLET_MAX)
            keep.append(k); nbul += 1; (moved.append("• (cont.) " + r) if r else None); continue
        moved.append(s)                                        # stray headings / paragraphs never enter the card
    return "\n".join(keep).strip(), "\n".join(moved).strip()


CARD_EXAMPLE = (
    "CARD FORMAT (the whole Slack message — copy this size, not more): "
    "🟢 *offer-platform UP* — 78k rps · 0.00% 5xx · p99 19 ms / "
    "• RPS 78k/s steady (Envoy, 15 min) [observed] / • 5xx 0.00% (Envoy, 15 min) [observed] / "
    "• p99 19.3 ms flat (Envoy, 15 min) [observed] / • pods 73/92, HPA scaling in (Ringmaster) [observed] / "
    "• ✓ clean: 0 k8s warnings, no restarts, DLTs 0 / "
    "*Why:* traffic at baseline, no errors; pod gap is HPA scaling [inferred, High] / *Do:* nothing / "
    "*Evidence:* <url|RPS> · <url|p99>. "
    "Line 1 is always the bold verdict (never prose such as 'This matches case D1' — the case match belongs in Why). The card never contradicts the Details part: a NEW or rising error that reaches callers is a card bullet (🟠) and shapes Do, even when RPS and p99 look fine. "
    "Do: the hand-off first (verb + group mention), then at most one more clause. "
    "Bullets are ONE fact each, under 110 characters; Why and Do are one sentence; anything more goes after a line "
    "---DETAILS--- (the bot posts it as a second reply). Over-long bullets are cut by the bot at the first clause, so "
    "put the number first."
)


_MAILTO_RX = re.compile(r"`?(?:<mailto:([^|>@]+)@[^|>]+\|[^>]+>|\b([a-z0-9._-]+)@meesho\.com\b)`?", re.I)


def _no_emails(text: str) -> str:
    """Slack auto-links e-mails; the answer names people by handle instead (uploader `parkavi.chidambaranathan`)."""
    return _MAILTO_RX.sub(lambda m: f"`{m.group(1) or m.group(2)}`", text)


_SLOT_PAIR_RX = re.compile(r"`?(\d{13})#(\d{13})`?")


def _no_epochs(text: str) -> str:
    """A raw `start#end` epoch slot that slipped through becomes its IST window."""
    return _SLOT_PAIR_RX.sub(lambda m: f"{offers_tools._ist(m.group(1))} → {offers_tools._ist(m.group(2))}", text)


def _split_details(text: str) -> tuple[str, str]:
    """The card is the Slack message; everything after ---DETAILS--- becomes a second reply. The card is then shaped:
    ≤4 bullets clipped at a clause boundary, one-sentence Why/Do; clipped remainders and stray sections join Details."""
    text = _no_epochs(_no_emails(text))
    parts = _DETAILS_RX.split(text, maxsplit=1)
    card = parts[0].strip()
    details = parts[1].strip() if len(parts) > 1 else ""
    shaped, overflow = _shape_card(card)
    if shaped:
        card = shaped
        if overflow:
            details = (overflow + ("\n\n" + details if details else "")).strip()
    if False:
        # The model overran the cap: keep the verdict, the first facts and the Why/Do/Evidence lines; everything else
        # (extra bullets, stray sections) moves to Details. Never cut inside a line.
        lines = [l for l in card.splitlines()]
        keep, moved, nbul = [], [], 0
        for l in lines:
            s = l.strip()
            if not s:
                keep.append(l); continue
            is_tail = s.lower().startswith(("*why", "*do", "*evidence", "✓ clean", "• ✓ clean"))
            is_bullet = s.startswith(("•", "-", "*", "–")) and not is_tail
            if not keep and not is_bullet:          # verdict line
                keep.append(l); continue
            if is_tail:
                keep.append(l); continue
            if is_bullet and nbul < CARD_MAX_BULLETS:
                keep.append(l); nbul += 1; continue
            moved.append(l)
        card = "\n".join(keep).strip()
        extra = "\n".join(moved).strip()
        if extra:
            details = (extra + ("\n\n" + details if details else "")).strip()
    return card, details


def _env_line() -> str:
    """'Debug tools hit: prd (offers http://…, optin http://…)' — derived from the declared base URLs."""
    bases = {}
    try:
        for name, cfg in (offers_tools.load_endpoints().get("services") or {}).items():
            if cfg.get("requires_env") and not os.environ.get(cfg["requires_env"]):
                continue                                     # declared but not enabled (e.g. event-service without its key)
            b = os.environ.get(cfg.get("base_url_env", ""), cfg.get("default_base_url", "")).rstrip("/")
            if b:
                bases[name] = b
    except Exception as e:                                   # never block an answer on this line
        return f"Debug tools environment: unknown ({e.__class__.__name__})"
    envs = {("stg" if ".stg." in b else "prd" if ".prd." in b else "other") for b in bases.values()}
    where = ", ".join(f"{n} {b}" for n, b in bases.items())
    line = (f"Debug tools hit: {'/'.join(sorted(envs))} ({where}). If the question names a different environment, "
            f"say so on the verdict line and answer from the environment the tools hit.")
    try:
        gated = offers_tools.gated_services()
    except Exception:
        gated = {}
    if gated:
        line += (" Declared but NOT enabled on this bot (client key not set): "
                 + ", ".join(f"mcp__{n}__* (needs {env})" for n, env in gated.items())
                 + ". When one of them is the only source for a fact (opt-in TYPE / status / window / min discount, event-service "
                   "truth), say so in one clause - 'needs <env> on the bot' - and answer from the tools you have; never guess the fact.")
    return line


_PREAMBLE = re.compile(r"^(now i have|here (is|are)|here's|i now have|based on (all )?(the|my) (above|findings|investigation))[^\n]*\n+", re.I)


def _strip_preamble(text: str) -> str:
    """Drop chatty first lines like 'Now I have the full picture. Here is the answer:'."""
    for _ in range(3):
        new = _PREAMBLE.sub("", text, count=1).lstrip()
        if new == text:
            break
        text = new
    return text


# ---- Slack ----------------------------------------------------------------------------------
app = AsyncApp(token=os.environ["SLACK_BOT_TOKEN"], request_verification_enabled=False)
BOT_USER_ID = ""
_recent: dict[tuple[str, str], float] = {}   # (channel, thread_ts) -> last handled; v0 in-memory dedup


def _dedup(channel: str, thread_ts: str) -> bool:
    now = time.time()
    for k, t in list(_recent.items()):
        if now - t > DEDUP_SECONDS:
            del _recent[k]
    if (channel, thread_ts) in _recent:
        return True
    _recent[(channel, thread_ts)] = now
    return False


def _strip_mentions(text: str) -> str:
    text = re.sub(r"<@[A-Z0-9]+>", "", text or "")
    text = text.replace(ONCALL_TAG, "@offers-oncall").strip()
    if TRIGGER_WORD and text.lower().startswith(TRIGGER_WORD):
        text = text[len(TRIGGER_WORD):]
    return text.strip()


async def _thread_context(client, channel: str, thread_ts: str, current_ts: str) -> tuple[str, list]:
    """(text of the thread so far, image files posted in it) — the screenshot usually sits on the parent post."""
    try:
        res = await client.conversations_replies(channel=channel, ts=thread_ts, limit=THREAD_MSGS)
    except Exception:
        log.warning("could not fetch thread %s/%s", channel, thread_ts, exc_info=True)
        return "", []
    lines, files = [], []
    for m in res.get("messages", []):
        if m.get("ts") == current_ts or m.get("user") == BOT_USER_ID:
            continue
        who = m.get("user") or m.get("username") or m.get("bot_id") or "?"
        lines.append(f"- {who}: {_strip_mentions(m.get('text', ''))}")
        files += [f for f in (m.get("files") or []) if str(f.get("mimetype") or "").startswith("image/")]
    return "\n".join(lines), files


async def _handle(event, say, client):
    channel = event["channel"]
    if ALLOWED_CHANNELS and channel not in ALLOWED_CHANNELS and event.get("channel_type") != "im":
        return
    thread = event.get("thread_ts") or event["ts"]
    if _dedup(channel, event["ts"]):
        return
    question = _strip_mentions(event.get("text", ""))
    own_files = [f for f in (event.get("files") or []) if str(f.get("mimetype") or "").startswith("image/")]
    if not question and own_files:
        question = "What does the attached screenshot show, and what should on-call do about it?"
    if not question:
        await say(text="Ask me an offers question — e.g. \"why is offer 123 not visible on product 456?\"", thread_ts=thread)
        return
    ack = await say(text=f"{LOADING} looking into it… (usually 1–5 min; progress shows here)", thread_ts=thread)
    ack_ts = (ack or {}).get("ts") if isinstance(ack, dict) else getattr(ack, "get", lambda k, d=None: None)("ts")
    last_edit = {"t": time.time()}

    async def progress(n_tools: int, elapsed: float) -> None:
        # Long escalations run 20-40 tool calls over several minutes; without this the thread looks dead.
        if not ack_ts or time.time() - last_edit["t"] < PROGRESS_EVERY_S:
            return
        last_edit["t"] = time.time()
        await client.chat_update(channel=channel, ts=ack_ts,
                                 text=f"{LOADING} still investigating — {n_tools} checks done, {int(elapsed // 60)} min {int(elapsed % 60)} s elapsed…")

    ctx, thread_files = (await _thread_context(client, channel, thread, event["ts"])) if event.get("thread_ts") else ("", [])
    images, image_note = await _slack_images(own_files + thread_files, os.environ.get("SLACK_BOT_TOKEN", ""))
    if images or image_note:
        log.info("screenshots: %d read (%s)%s", len(images), ", ".join(str(i.get("name")) for i in images), f"; note: {image_note}" if image_note else "")
    t0 = time.time()
    audience = _audience(event.get("source_channel") or channel, question + ("\n" + ctx if ctx else ""))
    log.info("audience: %s (channel %s)", audience, event.get("source_channel") or channel)
    text = await answer(question, ctx, progress=progress, meta={"channel": channel, "user": event.get("user", ""), "thread_ts": thread, "images": len(images)},
                        images=images, image_note=image_note, audience=audience)
    card, details = _split_details(text)
    posted = await say(text=to_slack(card), thread_ts=thread)
    if details:
        await say(text=to_slack("*Details*\n" + details), thread_ts=thread)
    try:   # invite a vote on the card: 👍 / 👎 — eval/collect_feedback.py reads them back
        card_ts = (posted or {}).get("ts") if isinstance(posted, dict) else None
        if card_ts and not text.startswith((":warning:", ":hourglass:")):
            for name in ("+1", "-1"):
                await client.reactions_add(channel=channel, timestamp=card_ts, name=name)
    except Exception:
        log.debug("reaction add failed", exc_info=True)
    if ack_ts:
        try:
            await client.chat_update(channel=channel, ts=ack_ts, text=f":white_check_mark: answered in {int((time.time() - t0) // 60)} min {int((time.time() - t0) % 60)} s")
        except Exception:
            log.debug("final ack edit failed", exc_info=True)


# ---- shadow mode: mirror every new #offers-product-tech post into #offers-test, answer there, copy the on-call's replies ----
SHADOW_FROM = os.environ.get("OFFERS_BOT_SHADOW_FROM", "C032Q9TMH2A")      # #offers-product-tech (the bot must be a member)
SHADOW_TO = os.environ.get("OFFERS_BOT_SHADOW_TO", "C0CCLR5DE5A")          # #offers-test
SHADOW_ENABLED = os.environ.get("OFFERS_BOT_SHADOW", "1").lower() not in ("0", "false", "no", "")
SHADOW_MIN_CHARS = int(os.environ.get("OFFERS_BOT_SHADOW_MIN_CHARS", "12"))
SHADOW_STATE = os.path.join(WORK_DIR, "shadow.json")
_shadow: dict[str, dict] = {}                                               # original ts → {"shadow_ts", "to"}


def _shadow_load() -> None:
    try:
        _shadow.update(json.load(open(SHADOW_STATE)))
    except Exception:
        pass


def _shadow_save() -> None:
    try:
        keep = dict(sorted(_shadow.items(), key=lambda kv: float(kv[0]))[-500:])
        json.dump(keep, open(SHADOW_STATE, "w"))
    except Exception:
        log.debug("shadow state save failed", exc_info=True)


def _shadow_kind(event: dict) -> str:
    """'question' for a new top-level human post in the source channel, 'reply' for a human reply in a thread we mirror,
    '' otherwise. Pure, so it is unit-tested."""
    if not SHADOW_ENABLED or event.get("channel") != SHADOW_FROM or event.get("bot_id"):
        return ""
    if event.get("subtype") not in (None, "file_share", "thread_broadcast"):
        return ""
    if event.get("user") and event.get("user") == BOT_USER_ID:
        return ""
    ts, thread_ts = event.get("ts", ""), event.get("thread_ts")
    text = _strip_mentions(event.get("text", "")).strip()
    if not thread_ts or thread_ts == ts:
        return "question" if (len(text) >= SHADOW_MIN_CHARS or event.get("files")) else ""
    return "reply" if thread_ts in _shadow else ""


def _quote(text: str, limit: int = 1500) -> str:
    text = (text or "").strip()[:limit]
    return "\n".join("> " + l for l in text.splitlines()) if text else "> (no text)"


async def _shadow_question(event, client) -> None:
    """Mirror a #offers-product-tech post into #offers-test and answer it there; remember the pair."""
    ts = event["ts"]
    if ts in _shadow:
        return
    try:
        pl = (await client.chat_getPermalink(channel=SHADOW_FROM, message_ts=ts)).get("permalink", "")
    except Exception:
        pl = ""
    who = f"<@{event['user']}>" if event.get("user") else "someone"
    when = datetime.fromtimestamp(float(ts), IST).strftime("%H:%M IST")
    head = f":mirror: *Shadow* of a <{pl}|#offers-product-tech post> by {who} at {when} — the bot answers below; the on-call's real replies are copied here as they come.\n{_quote(event.get('text', ''))}"
    posted = await client.chat_postMessage(channel=SHADOW_TO, text=head)
    shadow_ts = (posted.data if hasattr(posted, "data") else posted).get("ts")
    if not shadow_ts:
        return
    _shadow[ts] = {"shadow_ts": shadow_ts, "to": SHADOW_TO}
    _shadow_save()
    log.info("shadow: mirrored %s → %s", ts, shadow_ts)

    async def say_to(text: str, thread_ts: str | None = None):
        r = await client.chat_postMessage(channel=SHADOW_TO, text=text, thread_ts=thread_ts)
        return r.data if hasattr(r, "data") else r

    mirrored = {"channel": SHADOW_TO, "ts": shadow_ts, "thread_ts": shadow_ts, "text": event.get("text", ""),
                "user": event.get("user", ""), "files": event.get("files") or [], "channel_type": "channel",
                "source_channel": SHADOW_FROM}          # the audience is decided from where the question was really asked
    await _handle(mirrored, say_to, client)


async def _shadow_reply(event, client) -> None:
    """Copy a human reply from the original thread into its shadow thread, so bot and on-call sit side by side."""
    m = _shadow.get(event.get("thread_ts", ""))
    if not m:
        return
    who = f"<@{event['user']}>" if event.get("user") else "someone"
    when = datetime.fromtimestamp(float(event["ts"]), IST).strftime("%H:%M IST")
    files = [f.get("name") or f.get("id") for f in (event.get("files") or [])]
    extra = f"\n_(attachments: {', '.join(map(str, files))})_" if files else ""
    try:
        await client.chat_postMessage(channel=m["to"], thread_ts=m["shadow_ts"],
                                      text=f":bust_in_silhouette: *On-call reply* — {who} at {when}:\n{_quote(event.get('text', ''))}{extra}")
    except Exception:
        log.warning("shadow reply post failed", exc_info=True)


def _read_only_channel(channel: str) -> bool:
    """The shadow source channel is read-only for the bot: it never posts there, not even when @mentioned."""
    return SHADOW_ENABLED and channel == SHADOW_FROM


@app.event("app_mention")                       # "@Offers Bot …" in a channel
async def on_mention(event, say, client):
    if _read_only_channel(event.get("channel", "")):
        if _shadow_kind(event) == "question":   # a mention on a new post still gets mirrored + answered in #offers-test
            await _shadow_question(event, client)
        return
    await _handle(event, say, client)


@app.event("message")                           # DMs + @offers-oncall tags in channels
async def on_message(event, say, client):
    if event.get("bot_id") or event.get("subtype") not in (None, "file_share", "thread_broadcast"):
        return
    text = event.get("text", "")
    if event.get("channel_type") == "im":
        await _handle(event, say, client)
        return
    kind = _shadow_kind(event)
    if kind == "question":
        await _shadow_question(event, client)   # the bot never answers in the source channel — only in #offers-test
        return
    elif kind == "reply":
        await _shadow_reply(event, client)
        return
    elif _read_only_channel(event.get("channel", "")):
        return
    # Triggers: the @offers-oncall user-group tag (Cails pattern), an @mention of the bot
    # (also arrives as app_mention when that scope is installed — the dedup on event ts
    # drops the second copy), or the test trigger word.
    if (
        ONCALL_TAG in text
        or (BOT_USER_ID and f"<@{BOT_USER_ID}>" in text)
        or (TRIGGER_WORD and text.lower().lstrip().startswith(TRIGGER_WORD))
    ):
        await _handle(event, say, client)


async def _start_health_server():
    port = int(os.environ.get("PORT", "8080"))
    http = web.Application()

    async def health(_req):
        return web.json_response({"status": "ok", "service": "offers-bot"})

    http.add_routes([web.get("/health", health), web.get("/", health)])
    runner = web.AppRunner(http)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", port).start()
    log.info("health server listening on :%s", port)


async def main():
    global BOT_USER_ID
    os.makedirs(WORK_DIR, exist_ok=True)
    await _start_health_server()
    BOT_USER_ID = (await app.client.auth_test())["user_id"]
    _shadow_load()
    if SHADOW_ENABLED:
        log.info("shadow mode: %s → %s (%d mirrored threads remembered)", SHADOW_FROM, SHADOW_TO, len(_shadow))
    handler = AsyncSocketModeHandler(app, os.environ["SLACK_APP_TOKEN"])
    log.info("offers-bot starting (Socket Mode); model=%s mcps=%s group=%s", MODEL, list(mcp_servers()), ONCALL_GROUP_ID)
    await handler.start_async()


if __name__ == "__main__":
    asyncio.run(main())
