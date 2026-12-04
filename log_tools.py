"""Kibana / Elasticsearch for Offers Bot — read the ACTUAL error lines and say what each error is.

Exposed as mcp__sources__kibana_errors and mcp__sources__kibana_logs (declared in config/endpoints.yml, registered in
offers_tools.COMPOSITES). The reads go through UCL's elasticsearch_* tools, called directly over MCP (the same URL the
bot's SDK session uses), so ONE tool call does the whole fan-out the on-call would do by hand:

  error patterns (level, window) → 2 sample lines per pattern → what the line says (dependency / failure / fallback,
  rules in config/dashboards.yml `kibana:`) → today vs the same window yesterday → the source line that logs it
  (Smaran) → a Kibana link per pattern + the dependency's dashboards.

Everything here is read-only; a failed upstream call becomes {"error": …} in the result, never an exception.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import time
from datetime import datetime, timedelta
from urllib.parse import unquote_plus

MCP_URLS = {
    "ucl": os.environ.get("UCL_MCP_URL", "http://ucl.prd.meesho.int/mcp"),
    "smaran": os.environ.get("SMARAN_MCP_URL", "http://smaran.prd.meesho.int/mcp"),
}
CALL_TIMEOUT_S = float(os.environ.get("OFFERS_LOG_TOOL_TIMEOUT_S", "25"))
_ANSI = re.compile(r"\x1b\[[0-9;]*m")
_CODE_FILE = re.compile(r"\.(go|java|kt|py|ts|js|scala|rb|rs|c|cc|cpp|h)$")   # source, not docs / review.md / yml


def _ot():
    import offers_tools          # lazy: offers_tools imports this module
    return offers_tools


# ------------------------------------------------------------------ MCP sessions (ucl, smaran)
class _Sessions:
    """MCP client sessions, one per server, opened and closed together (same task — anyio cancel scopes).
    call() returns the parsed result (UCL's {"result": …} unwrapped) or {"error": "…"}; it never raises."""

    def __init__(self, names):
        self.names = list(names)
        self._stack = None
        self._sessions: dict = {}
        self.tools: dict[str, set] = {}

    async def __aenter__(self):
        from mcp import ClientSession
        from mcp.client.streamable_http import streamablehttp_client
        self._stack = contextlib.AsyncExitStack()
        await self._stack.__aenter__()
        for n in self.names:
            try:
                r, w, _ = await self._stack.enter_async_context(streamablehttp_client(MCP_URLS[n], timeout=CALL_TIMEOUT_S))
                s = await self._stack.enter_async_context(ClientSession(r, w))
                await s.initialize()
                self._sessions[n] = s
                try:
                    self.tools[n] = {t.name for t in (await s.list_tools()).tools}
                except Exception:
                    self.tools[n] = set()
            except Exception as e:                       # that server is down → its calls return {"error"}
                self._sessions[n] = e
        return self

    async def __aexit__(self, *exc):
        try:
            await self._stack.__aexit__(*exc)
        except Exception:
            pass
        return False

    async def call(self, server: str, tool: str, args: dict):
        s = self._sessions.get(server)
        if s is None or isinstance(s, Exception):
            return {"error": f"{server} MCP unavailable ({MCP_URLS.get(server)}): {s}"}
        try:
            res = await s.call_tool(tool, args, read_timeout_seconds=timedelta(seconds=CALL_TIMEOUT_S))
        except Exception as e:
            return {"error": f"{server}.{tool}: {type(e).__name__}: {str(e)[:200]}"}
        text = "".join(getattr(c, "text", "") or "" for c in (res.content or []))
        if getattr(res, "isError", False):
            return {"error": f"{server}.{tool}: {text[:300]}"}
        try:
            data = json.loads(text, strict=False)
        except ValueError:
            return {"text": text}
        if isinstance(data, dict) and set(data) == {"result"}:
            data = data["result"]
        return data if isinstance(data, dict) else {"value": data}


async def _smaran(S: _Sessions, args: dict) -> dict:
    """Code search: UCL exposes smaran_search; the standalone Smaran server calls it `search`."""
    if "smaran_search" in S.tools.get("ucl", ()):
        return await S.call("ucl", "smaran_search", args)
    if "search" in S.tools.get("smaran", ()):
        return await S.call("smaran", "search", args)
    return {"error": "no code-search tool on ucl/smaran"}


# ------------------------------------------------------------------ small helpers
def _cfg():
    d = _ot().load_dashboards()
    return d, (d.get("kibana") or {})


def _window(minutes: int, shift_hours: int = 0):
    """(start_iso, end_iso, 'YYYY-MM-DD HH:MM → HH:MM IST') — UCL reads naive ISO datetimes as IST."""
    end = datetime.now(_ot().IST) - timedelta(hours=shift_hours)
    start = end - timedelta(minutes=int(minutes))
    f = "%Y-%m-%dT%H:%M:%S"
    return start.strftime(f), end.strftime(f), f"{start.strftime('%Y-%m-%d %H:%M')} → {end.strftime('%H:%M')} IST"


def _service_for(d: dict, deployable: str):
    """UCL's service_name = the k8s namespace without the env prefix (prd-offer-platform-go-http → offer-platform-go-http)."""
    dv = _ot()._deployable_vars(d, deployable)
    ns = dv.get("namespace") or f"prd-{deployable}"
    return (ns[4:] if ns.startswith("prd-") else ns), dv


def _first_match(rules, text: str):
    for r in rules or []:
        m = re.search(str(r.get("match", "")), text, re.I)
        if m:
            out = dict(r)
            for key in ("meaning", "label"):
                if out.get(key) and "{" in str(out[key]):
                    try:
                        out[key] = str(out[key]).format(*([m.group(0)] + [g or "" for g in m.groups()]))
                    except (IndexError, KeyError, ValueError):
                        pass
            return out
    return None


def classify(msg: str, k: dict) -> dict:
    """What a log line says, from the rules in dashboards.yml `kibana:` (first match wins per list)."""
    dep = _first_match(k.get("dependencies"), msg)
    fail = _first_match(k.get("failures"), msg)
    fb = _first_match(k.get("fallbacks"), msg)
    noise = any(re.search(str(n), msg, re.I) for n in (k.get("noise") or []))
    return {"dependency": (dep or {}).get("label", ""), "dashboards": list((dep or {}).get("dashboards") or []),
            "failure": (fail or {}).get("meaning", ""), "fallback": (fb or {}).get("meaning", ""), "noise": noise}


_CUT = re.compile(r"\s+(?:error|err)=|:\s|=|\(|\[|\{|\"")


def _phrases(msg: str) -> list[str]:
    """Short literal phrases that are likely verbatim in the source (no ids, no interpolated values): the end and the
    start of the message head. 'Error on userproductsupplier cache retrieval, continuing with db retrieval error="…"'
    → ['continuing with db retrieval', 'Error on userproductsupplier cache', …]."""
    head = _CUT.split(msg, 1)[0]
    words = [w.strip(",.;") for w in head.split()]
    words = [w for w in words if w and not re.search(r"\d", w)]
    out: list[str] = []
    for ws in (words[-4:], words[:4], words[-3:], words[:3]):
        p = " ".join(ws)
        if len(ws) >= 2 and len(p) >= 10 and p not in out:
            out.append(p)
    return out


def _kql_tries(p: dict) -> list[str]:
    """KQL filters to try for one pattern, best first. UCL's suggested_kql can contain a phrase that KQL cannot match
    verbatim (one ending in '-', e.g. "AB service returned non-"), so the fallbacks drop such phrases, then keep only
    the first phrase, then use phrases cut from the sample line."""
    tries: list[str] = []
    sk = (p.get("suggested_kql") or "").strip()
    if sk:
        tries.append(sk)
    phrases = re.findall(r'"([^"]+)"', sk)
    good = [q for q in phrases if not q.rstrip().endswith("-") and len(q.strip()) >= 4]
    if good and len(good) < len(phrases):
        tries.append(" AND ".join(f'"{q}"' for q in good))
    if phrases:
        tries.append(f'"{phrases[0]}"')
    for ph in _phrases(p.get("sample") or p.get("pattern") or ""):
        tries.append(f'"{ph}"')
    seen, out = set(), []
    for t in tries:
        if t and t not in seen:
            seen.add(t); out.append(t)
    return out[:4]


def _k(n) -> str:
    try:
        n = int(n)
    except (TypeError, ValueError):
        return str(n)
    return f"{n/1000:.1f}k" if n >= 1000 else str(n)


def _trend(today, yday):
    if today is None:
        return "", ""
    if not yday:
        return ("new", f"NEW — {_k(today)} now, 0 in the same window yesterday") if today else ("none", "")
    ratio = today / yday
    if ratio >= 2:
        return "up", f"up {ratio:.1f}× vs yesterday ({_k(today)} vs {_k(yday)})"
    if ratio <= 0.5:
        return "down", f"down vs yesterday ({_k(today)} vs {_k(yday)})"
    return "steady", f"steady vs yesterday ({_k(today)} vs {_k(yday)})"


def _kibana_label(url: str, default: str = "logs (Kibana)") -> str:
    """A label for a Kibana discover URL from its own KQL: 'ERROR logs (Kibana)' or 'logs: <first phrase>'."""
    try:
        raw = unquote_plus(url or "")
        m = re.search(r"query:'(.*?)'\)", raw)
        q = (m.group(1) if m else "").strip()
        q = re.sub(r"namespace:\s*\"[^\"]+\"\s*AND\s*", "", q).strip("() ")
        phrases = [x for x in re.findall(r'"([^"]{4,})"', q) if x.strip().upper() not in ("ERROR", "WARN", "INFO", "DEBUG")]
        if phrases:
            ph = phrases[0].strip()
            return "logs: " + (ph[:40] + "…" if len(ph) > 40 else ph)
        lvl = re.search(r"log_level:\s*\"(\w+)\"", q)
        if lvl:
            return f"{lvl.group(1)} logs (Kibana)"
        if q and "trace_id" in q:
            return "logs: this request (Kibana)"
    except Exception:
        pass
    return default


def _link(url: str, label: str) -> str:
    return f"<{url}|{label}>" if url else ""


# ------------------------------------------------------------------ the tools
async def _enrich(S: _Sessions, svc: str, repo: str, level: str, win, ywin, p: dict, k: dict, d: dict, dv: dict,
                  frm: float, to: float, rank: int) -> dict:
    start, end = win
    kql_used, found, last_err = None, None, ""
    for kql in _kql_tries(p):
        r = await S.call("ucl", "elasticsearch_search_logs",
                         {"service_name": svc, "start": start, "end": end, "kql_query": kql, "max_logs": 2, "include_context": True})
        if r.get("error"):
            last_err = r["error"]; continue
        if found is None:
            found = r                                    # keep a Kibana link even when nothing matched
        if r.get("returned"):
            kql_used, found = kql, r; break
    logs = (found or {}).get("logs") or []
    msg = _ANSI.sub("", (logs[0].get("message") if logs else "") or p.get("sample") or p.get("pattern") or "")
    cls = classify(msg, k)

    async def count(s, e):
        if not kql_used:
            return None
        r = await S.call("ucl", "elasticsearch_count_logs",
                         {"service_name": svc, "start": s, "end": e, "kql_query": kql_used, "log_level": level})
        return None if r.get("error") else r.get("total_hits")

    async def source():
        if not repo:
            return None
        for ph in _phrases(msg)[:3]:
            r = await _smaran(S, {"query": ph, "scope": "code", "repo": repo, "max": 3})
            hits = [h for h in ((r or {}).get("hits") or []) if _CODE_FILE.search(str(h.get("file") or ""))]
            if hits:
                h = hits[0]
                return {"ref": f"{h.get('file')}:{h.get('line')}", "code": (h.get("content") or "").strip()[:200], "matched": ph}
        return None

    today, yday, src = await asyncio.gather(count(start, end), count(*ywin), source())
    trend, trend_txt = _trend(today, yday)
    parts = [f"{p.get('share_pct', 0)}% of {level} lines"]
    parts += [x for x in (cls["dependency"], cls["failure"], cls["fallback"]) if x]
    if cls["noise"]:
        parts.append("known noise (playbook) — not a problem")
    if trend_txt:
        parts.append(trend_txt)
    kurl = (found or {}).get("kibana_url") or ""
    g = d["grafana"]
    dashboards = [_link(_ot().grafana_url(d, key, dv, frm, to), g["dashboards"][key]["title"])
                  for key in cls["dashboards"] if key in g["dashboards"]]
    ctx = [l.get("context") or {} for l in logs]
    out = {
        "rank": rank, "share_pct": p.get("share_pct"), "what": " · ".join(parts),
        "dependency": cls["dependency"], "failure": cls["failure"], "fallback": cls["fallback"], "noise": cls["noise"],
        "today": today, "yesterday_same_window": yday, "trend": trend,
        "message": msg[:400], "pattern": (p.get("pattern") or "")[:200],
        "pods": sorted({c.get("pod_name") for c in ctx if c.get("pod_name")}),
        "trace_ids": sorted({c.get("trace_id") or c.get("x3_trace_id") for c in ctx if c.get("trace_id") or c.get("x3_trace_id")}),
        "source": src, "kql": kql_used,
        "kibana_url": kurl, "kibana": _link(kurl, _kibana_label(kurl)), "dashboards": dashboards,
    }
    if last_err and not kql_used:
        out["note"] = f"sample lines unavailable: {last_err}"
    return out


def _window_between(frm: float, to: float):
    IST = _ot().IST
    f = "%Y-%m-%dT%H:%M:%S"
    a, b = datetime.fromtimestamp(frm, IST), datetime.fromtimestamp(to, IST)
    return a.strftime(f), b.strftime(f), f"{a.strftime('%Y-%m-%d %H:%M')} → {b.strftime('%H:%M')} IST"


def _resolve_window(minutes: int, from_ist: str = "", to_ist: str = ""):
    """(frm_ts, to_ts): an explicit IST window when given, else `minutes` back from now."""
    ot = _ot()
    to = ot._parse_ist(to_ist) if to_ist else time.time()
    frm = ot._parse_ist(from_ist) if from_ist else to - int(minutes or 15) * 60
    return frm, to


async def kibana_errors(client, deployable: str = "offer-platform", minutes: int = 15, level: str = "ERROR",
                        top: int = 5, query: str = "", from_ist: str = "", to_ist: str = "") -> dict:
    """What is erroring in a deployable's logs right now (or in a past IST window), and what each error IS."""
    d, k = _cfg()
    svc, dv = _service_for(d, deployable)
    repo = dv.get("repo") or ""
    level = (level or "ERROR").upper()
    top = max(1, min(int(top or 5), 6))
    frm, to = _resolve_window(minutes, from_ist, to_ist)
    minutes = max(1, int(round((to - frm) / 60)))
    win = _window_between(frm, to); ywin = _window_between(frm - 86400, to - 86400)
    start, end, win_txt = win
    async with _Sessions(["ucl", "smaran"]) as S:
        args = {"service_name": svc, "start": start, "end": end, "log_level": level, "max_patterns": top + 5}
        if query:
            args["kql_query"] = query
        pats = await S.call("ucl", "elasticsearch_summarize_log_patterns", args)
        if pats.get("error"):
            return {"error": pats["error"], "deployable": deployable, "service": svc, "window_ist": win_txt,
                    "fix": "call mcp__ucl__elasticsearch_summarize_log_patterns / elasticsearch_search_logs directly with these service_name/start/end"}
        plist = pats.get("patterns") or []
        errors = await asyncio.gather(*[_enrich(S, svc, repo, level, (start, end), ywin[:2], p, k, d, dv, frm, to, i + 1)
                                        for i, p in enumerate(plist[:top])])
    all_url = pats.get("kibana_url") or ""
    out = {
        "deployable": deployable, "service": svc, "repo": repo, "window_ist": win_txt, "level": level,
        "total_lines": pats.get("total_hits"), "distinct_patterns": pats.get("distinct_patterns"), "sampled": pats.get("sampled"),
        "errors": list(errors),
        "other_patterns": [{"share_pct": p.get("share_pct"), "pattern": (p.get("pattern") or "")[:160]} for p in plist[top:top + 5]],
        "kibana_url": all_url, "kibana": _link(all_url, f"{level} logs, {minutes} min"),
        "read": ("each entry's `what` is the plain-words meaning (dependency · failure · fallback · trend) — say it, don't just "
                 "name the pattern; cite source.ref as repo/path:line; a noise=true entry is reported as noise, never as a problem; "
                 "put the entry's `kibana` link and `dashboards` on the Details bullet for that error; "
                 "kibana_logs(query='trace_id: \"<id>\"') follows one failing request"),
    }
    if not plist:
        out["note"] = f"0 {level} lines for {svc} in this window (Elasticsearch lags 5–10 min — widen `minutes` before reading this as quiet)"
    return out


async def kibana_logs(client, deployable: str = "offer-platform", query: str = "", minutes: int = 15,
                      level: str = "any", max_logs: int = 10, from_ist: str = "", to_ist: str = "") -> dict:
    """Raw log lines (IST time, pod, trace id, message) for a deployable, window and optional KQL filter, plus the
    Kibana link for exactly that search. `query='trace_id: "<id>"'` follows one request."""
    d, _k_ = _cfg()
    svc, dv = _service_for(d, deployable)
    frm, to = _resolve_window(minutes, from_ist, to_ist)
    minutes = max(1, int(round((to - frm) / 60)))
    start, end, win_txt = _window_between(frm, to)
    args = {"service_name": svc, "start": start, "end": end, "max_logs": max(1, min(int(max_logs or 10), 50)),
            "include_context": True, "log_level": (level or "any")}
    if query:
        args["kql_query"] = query
    async with _Sessions(["ucl"]) as S:
        r = await S.call("ucl", "elasticsearch_search_logs", args)
    if r.get("error"):
        return {"error": r["error"], "deployable": deployable, "service": svc, "window_ist": win_txt,
                "fix": "call mcp__ucl__elasticsearch_search_logs(service_name, start, end, kql_query) directly"}
    lines = []
    for l in r.get("logs") or []:
        c = l.get("context") or {}
        lines.append({"ts": l.get("timestamp"), "pod": c.get("pod_name"), "trace_id": c.get("trace_id") or c.get("x3_trace_id"),
                      "message": _ANSI.sub("", l.get("message") or "")[:500]})
    url = r.get("kibana_url") or ""
    label = _kibana_label(url, default=f"{level} logs, {minutes} min") if query else f"{(level or 'any').upper()} logs, {minutes} min"
    return {"deployable": deployable, "service": svc, "window_ist": win_txt, "query": query or "(none)", "level": level,
            "total_hits": r.get("total_hits"), "returned": r.get("returned", len(lines)), "lines": lines,
            "kibana_url": url, "kibana": _link(url, label),
            "pivot": "kibana_logs(query='trace_id: \"<id>\"') follows one request; kibana_errors() explains the error patterns",
            **({"note": "0 lines — Elasticsearch lags 5–10 min; widen `minutes` or check the deployable name"} if not lines else {})}


# ------------------------------------------------------------------ supplier-optin panel: what the panel logged for ONE supplier
_VALIDATION_RX = re.compile(r"(price validation failed[^\"\n]*|final price order invalid[^\"\n]*|validation failed[^\"\n]*|invalid[^\"\n]{0,120}|not eligible[^\"\n]{0,120}|not found[^\"\n]{0,120})", re.I)
_PID_RX = re.compile(r"product[ _]?(?:id)?[=: ]+(\d{6,})", re.I)
_API_RX = re.compile(r"(/(?:api/)?v\d/[a-z0-9/_-]+|/discount-submission/[a-z-]+|/optin[a-z0-9/_-]*)", re.I)
_STATUS_RX = re.compile(r"\b(?:status(?:_code)?|code)[=: ]+(4\d\d|5\d\d)\b", re.I)


async def optin_panel_errors(client, supplier_id: str, minutes: int = 120, from_ist: str = "", to_ist: str = "",
                             deployable: str = "supplier-optin-panel", max_logs: int = 40) -> dict:
    """What supplier-optin-panel logged for one supplier: the exact validation message (with pid and prices), the failing
    API path and HTTP status — the humans' decisive step on every 'error in sale participation' / WDRP ticket
    (`namespace: "prd-supplier-optin-panel" AND "<sid>"` in Kibana)."""
    sid = str(supplier_id).strip()
    r = await kibana_logs(client, deployable=deployable, query=f'"{sid}"', minutes=minutes, level="any",
                          max_logs=max_logs, from_ist=from_ist, to_ist=to_ist)
    if r.get("error"):
        return {"supplier_id": sid, **r}
    validation, apis, statuses, pids, errors = [], {}, {}, set(), []
    for l in r.get("lines") or []:
        msg = l.get("message") or ""
        for m in _VALIDATION_RX.finditer(msg):
            v = m.group(1).strip().rstrip(".")
            if v and v not in [x["message"] for x in validation]:
                pm = _PID_RX.search(msg)
                validation.append({"ts": l.get("ts"), "message": v[:300], "product_id": pm.group(1) if pm else "", "pod": l.get("pod")})
        for m in _API_RX.finditer(msg):
            apis[m.group(1)] = apis.get(m.group(1), 0) + 1
        for m in _STATUS_RX.finditer(msg):
            statuses[m.group(1)] = statuses.get(m.group(1), 0) + 1
        for m in _PID_RX.finditer(msg):
            pids.add(m.group(1))
        if re.search(r"\berror\b|\bfailed\b|\bpanic\b", msg, re.I):
            errors.append({"ts": l.get("ts"), "message": msg[:400]})
    k = _cfg()[1]
    classified = [{"message": e["message"][:200], **{kk: vv for kk, vv in classify(e["message"], k).items() if kk in ("dependency", "failure", "fallback")}} for e in errors[:6]]
    what = []
    if validation:
        what.append(f"{len(validation)} validation rejection(s): " + "; ".join(v["message"][:140] for v in validation[:3]))
    if statuses:
        what.append("HTTP " + ", ".join(f"{s}×{n}" for s, n in sorted(statuses.items())))
    if apis:
        what.append("APIs: " + ", ".join(f"{a}×{n}" for a, n in sorted(apis.items(), key=lambda kv: -kv[1])[:4]))
    if not (r.get("lines") or []):
        what.append(f"no panel lines for supplier {sid} in {r.get('window_ist')} — the supplier may not have retried in this window (widen minutes / set from_ist to the ticket time); ES keeps ~2 days")
    return {"supplier_id": sid, "deployable": deployable, "window_ist": r.get("window_ist"), "total_hits": r.get("total_hits"),
            "what": " · ".join(what) or "lines present but no validation / error text — read `lines`",
            "validation_errors": validation[:10], "api_paths": apis, "http_statuses": statuses, "product_ids_seen": sorted(pids)[:20],
            "error_lines": classified, "lines": (r.get("lines") or [])[:12], "kibana_url": r.get("kibana_url"), "kibana": r.get("kibana"),
            "read": ("validation_errors[*].message is the exact reason the panel rejected the supplier (quote it, with the product_id and the two "
                     "prices); api_paths/http_statuses say where it failed (e.g. /discount-submission/batch 400). Then optin_input_discounts / "
                     "optin_supplier_products for the product to show the numbers; the fix is usually the supplier's own price/discount.")}
