"""Event-centred diagnostics for Offers Bot — "why is event X failing", "did an event change cause the serving 5xx".

Tools (declared in config/endpoints.yml, registered in offers_tools.COMPOSITES):
  mcp__sources__event_audit(event_id, days)        — the admin-panel audit trail of one event from #event-update-channel:
                                                     created / programs added / edited / disabled, by whom, when (IST).
  mcp__sources__remap_failures(deployable, window) — offer_remap_outcome_count_value by event_id/outcome: which events
                                                     offer-platform cannot resolve while remapping offer slots (the
                                                     3 Dec 2026 event-1020 failure mode → gRPC Internal on FetchUserOffersV3).
  mcp__offers__event_snapshot(event_id)            — ONE call: how offer-platform sees the event (byid / active / fetch),
                                                     the ZK remap keys, the audit trail, the remap failures and a verdict.
Read-only; a failed upstream becomes {"error": …} inside the result, never an exception.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import time
from datetime import datetime, timedelta

REMAP_METRIC = "offer_remap_outcome_count_value"
AUDIT_CHANNEL = "event-update-channel"


def _ot():
    import offers_tools
    return offers_tools


def _lt():
    import log_tools
    return log_tools


# ------------------------------------------------------------------ Slack audit trail
_KIND_RX = re.compile(r"Admin Panel`?\s*:?\*?\s*\*([^*\n]+)\*", re.I)
_EVENT_RX = re.compile(r"\*Event:\*\s*\*?([^*\n(]+?)\*?\s*\(ID \*?(\d+)\*?\)")
_PROGRAM_RX = re.compile(r"\*Program:\*\s*\*?([^*\n(]+?)\*?\s*\(ID \*?(\d+)\*?\)")
_BY_RX = re.compile(r"\*By:\*\s*([^\s·\n]+)")
_FIELD_RX = re.compile(r"^\*(Reason|Runs|Was|Changes|Slots|Status|Cohorts|Name|Programs switched off[^*\n]*|Also switched off[^*\n]*):?\*\s*(.*)$", re.M)


def mentions_event(text: str, event_id: str) -> bool:
    eid = re.escape(str(event_id))
    return bool(re.search(rf"\(ID \*?{eid}\*?\)|\bsale {eid}\b|\bevent {eid}\b|\bevent_id[=: ]+{eid}\b", text or "", re.I))


def parse_audit_message(text: str) -> dict:
    """Structured view of one #event-update-channel message (admin-panel webhook or the sale watcher)."""
    t = text or ""
    out = {"kind": "", "event": "", "event_id": "", "program": "", "program_id": "", "by": "", "reason": "", "detail": ""}
    m = _KIND_RX.search(t)
    if m:
        out["kind"] = m.group(1).strip()
    elif re.search(r"now watching sale", t, re.I):
        out["kind"] = "watcher: now watching"
    else:
        out["kind"] = (t.strip().splitlines() or [""])[0][:60]
    m = _EVENT_RX.search(t)
    if m:
        out["event"], out["event_id"] = m.group(1).strip(), m.group(2)
    m = _PROGRAM_RX.search(t)
    if m:
        out["program"], out["program_id"] = m.group(1).strip(), m.group(2)
    m = _BY_RX.search(t)
    if m:
        out["by"] = m.group(1).strip()
    fields = []
    for fm in _FIELD_RX.finditer(t):
        name, val = fm.group(1).strip(), fm.group(2).strip()
        if name == "Reason":
            out["reason"] = val
        fields.append(f"{name}: {val}" if val else name)
    bullets = [l.strip() for l in t.splitlines() if l.strip().startswith("•")]
    out["detail"] = "; ".join(fields + bullets)[:400]
    return out


async def _bot_history(cid: str, oldest: float, max_pages: int = 5) -> list[dict] | dict:
    """conversations.history with the bot token, paginated. Returns the raw message list or {"error": …}."""
    import aiohttp
    token = os.environ.get("SLACK_BOT_TOKEN", "")
    if not token:
        return {"error": "SLACK_BOT_TOKEN not set in this process"}
    msgs, cursor = [], ""
    connector = aiohttp.TCPConnector(resolver=aiohttp.ThreadedResolver())
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20), connector=connector) as s:
        for _ in range(max_pages):
            params = {"channel": cid, "oldest": f"{oldest:.6f}", "limit": "200"}
            if cursor:
                params["cursor"] = cursor
            async with s.get("https://slack.com/api/conversations.history", params=params, headers={"Authorization": f"Bearer {token}"}) as r:
                data = await r.json(content_type=None)
            if not data.get("ok"):
                return {"error": data.get("error", "unknown")}
            msgs += data.get("messages", [])
            cursor = (data.get("response_metadata") or {}).get("next_cursor") or ""
            if not data.get("has_more") or not cursor:
                break
    return msgs


async def event_audit(client, event_id: str, days: int = 7) -> dict:
    """The admin-panel audit trail of one event from #event-update-channel (bot token; UCL history as fallback)."""
    ot = _ot()
    d = ot.load_dashboards()
    chans = (d.get("slack") or {}).get("channels") or {}
    cfg = chans.get(AUDIT_CHANNEL) or {}
    cid = cfg.get("id", "")
    eid = str(event_id).strip()
    days = max(1, min(int(days or 7), 30))
    oldest = time.time() - days * 86400
    ws = (d.get("slack") or {}).get("workspace", "https://meesho.slack.com").rstrip("/")
    source, raw, err = "bot", [], ""
    got = await _bot_history(cid, oldest) if cid else {"error": f"#{AUDIT_CHANNEL} not in dashboards.yml"}
    if isinstance(got, dict):
        err = got["error"]
        # fallback: UCL's Slack reader (works where UCL's app is a member)
        async with _lt()._Sessions(["ucl"]) as S:
            r = await S.call("ucl", "slack_get_channel_history",
                             {"channel": AUDIT_CHANNEL, "max_results": 200, "after": (datetime.now(ot.IST) - timedelta(days=days)).strftime("%Y-%m-%d")})
        items = r.get("messages") if isinstance(r, dict) else None
        if isinstance(items, list):
            source, raw = "ucl", [{"text": (m.get("text") or ""), "ts": str(m.get("ts") or ""), "permalink": m.get("permalink") or "",
                                   "time_ist": m.get("time") or m.get("time_ist") or ""} for m in items if isinstance(m, dict)]
        else:
            return {"event_id": eid, "channel": f"#{AUDIT_CHANNEL}", "error": f"cannot read #{AUDIT_CHANNEL}: bot token → {err}; UCL → {r.get('error') if isinstance(r, dict) else 'no messages'}",
                    "fix": f"/invite @Offers Bot in #{AUDIT_CHANNEL} ({cid}) — the admin-panel webhook posts every event / program create, edit and disable there"}
    else:
        raw = [{"text": m.get("text") or "", "ts": m.get("ts", "0"), "permalink": f"{ws}/archives/{cid}/p{str(m.get('ts', '0')).replace('.', '')}",
                "time_ist": ot._ist(int(float(m.get("ts", "0")) * 1000))} for m in got]
    timeline = []
    for m in raw:
        if not mentions_event(m["text"], eid):
            continue
        p = parse_audit_message(m["text"])
        timeline.append({"time_ist": m.get("time_ist") or "", "ts": m.get("ts"), "kind": p["kind"], "by": p["by"], "program": (f"{p['program']} {p['program_id']}".strip() if p["program"] else ""),
                         "reason": p["reason"], "detail": p["detail"], "permalink": m.get("permalink", "")})
    timeline.sort(key=lambda x: float(x.get("ts") or 0))
    created = next((x for x in timeline if re.search(r"new event created", x["kind"], re.I)), None)
    disabled = [x for x in timeline if re.search(r"event disabled", x["kind"], re.I)]
    prog_disabled = [x for x in timeline if re.search(r"program disabled", x["kind"], re.I)]
    name = next((parse_audit_message(m["text"])["event"] for m in raw if mentions_event(m["text"], eid) and parse_audit_message(m["text"])["event"]), "")
    bits = []
    if created:
        bits.append(f"created {created['time_ist']} by {created['by'] or '?'}")
    progs = [x for x in timeline if re.search(r"program added", x["kind"], re.I)]
    if progs:
        bits.append("programs added: " + ", ".join(f"{x['program']} ({x['time_ist'][11:16]})" for x in progs))
    for x in prog_disabled:
        bits.append(f"program {x['program']} DISABLED {x['time_ist']} by {x['by'] or '?'}")
    for x in disabled:
        bits.append(f"EVENT DISABLED {x['time_ist']} by {x['by'] or '?'}" + (f" (reason: {x['reason'][:60]})" if x["reason"] else ""))
    out = {"event_id": eid, "event": name, "channel": f"#{AUDIT_CHANNEL}", "source": source, "window_days": days, "count": len(timeline),
           "timeline": timeline, "summary": " · ".join(bits) if bits else (f"no admin-panel changes for event {eid} in the last {days} d" if timeline == [] else "see timeline"),
           "created_at_ist": created["time_ist"] if created else "", "created_by": created["by"] if created else "",
           "disabled": bool(disabled), "disabled_at_ist": disabled[-1]["time_ist"] if disabled else "", "disabled_by": disabled[-1]["by"] if disabled else "",
           "disabled_reason": disabled[-1]["reason"] if disabled else "", "last_change": timeline[-1] if timeline else None}
    if err and source == "ucl":
        out["note"] = f"read through UCL (bot token: {err}); /invite @Offers Bot in #{AUDIT_CHANNEL} to read it directly"
    return out


# ------------------------------------------------------------------ remap failures (Prometheus via UCL)
def _walk_series(obj, out: list, depth: int = 0):
    """Tolerant extraction of (labels, values/summary) rows from whatever shape UCL returns for a PromQL result."""
    if depth > 6:
        return
    if isinstance(obj, dict):
        labels = obj.get("metric") if isinstance(obj.get("metric"), dict) else obj.get("labels") if isinstance(obj.get("labels"), dict) else None
        if labels is not None:
            out.append((labels, obj))
            return
        for v in obj.values():
            _walk_series(v, out, depth + 1)
    elif isinstance(obj, list):
        for v in obj:
            _walk_series(v, out, depth + 1)


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _series_stats(row: dict):
    """(last, max, first_nonzero_ts, points) from a series row with 'values' [[ts, v], …] or summary fields."""
    vals = row.get("values") or row.get("points") or row.get("data")
    if isinstance(vals, list) and vals and isinstance(vals[0], (list, tuple)) and len(vals[0]) >= 2:
        pts = [(_num(a), _num(b)) for a, b in (x[:2] for x in vals)]
        pts = [(a, b) for a, b in pts if a is not None and b is not None]
        if pts:
            nz = [a for a, b in pts if b > 0]
            return pts[-1][1], max(b for _, b in pts), (nz[0] if nz else None), len(pts)
    last = _num(row.get("last") if row.get("last") is not None else row.get("value", [None, None])[-1] if isinstance(row.get("value"), list) else row.get("value"))
    mx = _num(row.get("max"))
    return last, (mx if mx is not None else last), None, int(row.get("count") or 0)


async def remap_failures(client, deployable: str = "offer-platform", minutes: int = 30, from_ist: str = "", to_ist: str = "") -> dict:
    """Which events offer-platform could not resolve while remapping offer slots (by event_id / outcome), from
    offer_remap_outcome_count_value. A non-zero event_not_found_in_cache series for an event = every POM read touching an
    offer of that event fails the remap → gRPC Internal (code 13) to callers."""
    ot = _ot()
    d = ot.load_dashboards()
    dv = ot._deployable_vars(d, deployable or "offer-platform")
    ns = dv.get("namespace") or f"prd-{deployable}"
    now = time.time()
    to = ot._parse_ist(to_ist) if to_ist else now
    frm = ot._parse_ist(from_ist) if from_ist else to - int(minutes or 30) * 60
    span = max(60, int(to - frm))
    f = "%Y-%m-%dT%H:%M:%S"
    start_s, end_s = datetime.fromtimestamp(frm, ot.IST).strftime(f), datetime.fromtimestamp(to, ot.IST).strftime(f)
    q_total = f'sum by (event_id, outcome) (increase({REMAP_METRIC}{{kubernetes_namespace="{ns}"}}[{span}s]))'
    q_rate = f'sum by (event_id) (rate({REMAP_METRIC}{{kubernetes_namespace="{ns}", outcome="event_not_found_in_cache"}}[5m]))'
    async with _lt()._Sessions(["ucl"]) as S:
        tot, rate = await asyncio.gather(
            S.call("ucl", "prometheus_run_query", {"query": q_total, "start": end_s, "end": end_s, "step": 60}),
            S.call("ucl", "prometheus_run_query", {"query": q_rate, "start": start_s, "end": end_s, "step": 60}))
    if tot.get("error") and rate.get("error"):
        return {"deployable": deployable, "namespace": ns, "error": tot["error"], "query": q_rate,
                "fix": "run mcp__ucl__prometheus_run_query with `query` directly"}
    rows_t, rows_r = [], []
    _walk_series(tot, rows_t); _walk_series(rate, rows_r)
    per_event: dict[str, dict] = {}
    for labels, row in rows_t:
        eid = str(labels.get("event_id") or labels.get("eventId") or "?"); oc = str(labels.get("outcome") or "?")
        last, mx, _, _ = _series_stats(row)
        e = per_event.setdefault(eid, {"event_id": eid, "outcomes": {}, "not_found": 0.0, "first_failure_ist": "", "rate_now_per_s": None, "rate_peak_per_s": None})
        e["outcomes"][oc] = round(last or 0.0, 1)
        if "not_found" in oc or "missing" in oc or "unresolved" in oc:
            e["not_found"] += last or 0.0
    for labels, row in rows_r:
        eid = str(labels.get("event_id") or labels.get("eventId") or "?")
        last, mx, first_nz, _ = _series_stats(row)
        e = per_event.setdefault(eid, {"event_id": eid, "outcomes": {}, "not_found": 0.0, "first_failure_ist": "", "rate_now_per_s": None, "rate_peak_per_s": None})
        e["rate_now_per_s"] = round(last, 3) if last is not None else None
        e["rate_peak_per_s"] = round(mx, 3) if mx is not None else None
        if first_nz:
            e["first_failure_ist"] = ot._ist(int(first_nz * 1000))
        if (mx or 0) > 0 and e["not_found"] == 0:
            e["not_found"] = round((mx or 0) * span, 0)
    failing = sorted([e for e in per_event.values() if (e["not_found"] or 0) > 0 or (e["rate_peak_per_s"] or 0) > 0], key=lambda e: -(e["not_found"] or 0))
    out = {"deployable": deployable, "namespace": ns, "window_ist": f"{ot._ist(int(frm * 1000))} → {ot._ist(int(to * 1000))}",
           "failing_events": failing, "all_events_seen": sorted(per_event.keys()), "query": q_rate,
           "explore_url": rate.get("explore_url") or tot.get("explore_url") or "",
           "read": ("failing_events[*].event_id = the event offer-platform cannot resolve; its mapped offers fail the modified-slot remap → "
                    "'modified slot remap could not resolve every event' → gRPC Internal on FetchUserOffersV3 / FetchOfferIds. "
                    "Call event_snapshot(event_id) for that event, then kibana_errors(query='\"could not resolve every event\"') for the lines.")}
    if not rows_t and not rows_r:
        out["note"] = "no series in this window (metric absent or the window is quiet)"
        out["raw"] = json.dumps({"total": tot, "rate": rate}, default=str)[:1500]
    return out


# ------------------------------------------------------------------ event snapshot (offers debug endpoints + the above)
def _find_id(obj, eid: str) -> bool:
    txt = json.dumps(obj, default=str) if not isinstance(obj, str) else obj
    return bool(re.search(rf'(?:"id"|"event_id"|"eventId"|\bid)\s*[:=]\s*"?{re.escape(eid)}"?(?!\d)|"{re.escape(eid)}"\s*:', txt))


def _summ_byid(byid, eid: str) -> dict:
    """What events(mode=byid) says, tolerant of its shape (legacy / go / cached copies)."""
    txt = json.dumps(byid, default=str) if not isinstance(byid, str) else byid
    present = bool(txt.strip()) and txt.strip() not in ("{}", "null", "[]") and not (isinstance(byid, dict) and byid.get("_error"))
    def grab(key):
        m = re.search(rf'"{key}"\s*:\s*("?)([^",}}\]]*)\1', txt)
        return m.group(2) if m else None
    programs = len(re.findall(r'"program_?(?:id|Id)"\s*:', txt)) or len(re.findall(r'"programs?"\s*:\s*\[', txt))
    return {"present_in_offer_platform": present, "is_valid": grab("is_valid") or grab("isValid") or grab("valid"),
            "disabled": grab("disabled") or grab("is_disabled") or grab("isDisabled"), "status": grab("status"),
            "programs_seen": programs, "name": grab("name") or grab("event_name") or "",
            "copies": [k for k in (byid.keys() if isinstance(byid, dict) else [])][:8],
            "error": byid.get("_error") if isinstance(byid, dict) else None}


async def event_snapshot(client, event_id: str, minutes: int = 60) -> dict:
    """ONE call for an event id: how offer-platform sees it, the ZK remap keys, the admin-panel audit trail, the remap
    failures it causes right now, and a verdict (RESOLVABLE / DISABLED-BUT-REFERENCED / NOT SERVABLE)."""
    ot = _ot()
    eid = str(event_id).strip()
    async def safe(coro):
        try:
            return await coro
        except Exception as e:
            return {"_error": f"{type(e).__name__}: {str(e)[:160]}"}
    byid, active, fetch, zk, audit, remap, remap_rk = await asyncio.gather(
        safe(client.call("events", mode="byid", id=eid)), safe(client.call("events", mode="active")), safe(client.call("events", mode="fetch")),
        safe(client.call("zk_config", grep=f"{eid}|dateRemapping|modifiedOfferReadSlots|disabledEvent|disabled_event|skipDisabled")),
        safe(event_audit(None, eid, 7)), safe(remap_failures(None, "offer-platform", int(minutes or 60))),
        safe(remap_failures(None, "offer-platform-ranking", int(minutes or 60))))
    bi = _summ_byid(byid, eid)
    in_active = _find_id(active, eid) if not (isinstance(active, dict) and active.get("_error")) else None
    in_fetch = _find_id(fetch, eid) if not (isinstance(fetch, dict) and fetch.get("_error")) else None
    try:
        byid_times = ot.annotate_times(byid)
    except Exception:
        byid_times = byid
    fails = []
    for r in (remap, remap_rk):
        for e in (r.get("failing_events") or []) if isinstance(r, dict) else []:
            if e.get("event_id") == eid:
                fails.append({"deployable": r.get("deployable"), **e})
    disabled_audit = isinstance(audit, dict) and audit.get("disabled")
    # ---- verdict
    if fails:
        tot = sum(f.get("not_found") or 0 for f in fails)
        since = next((f.get("first_failure_ist") for f in fails if f.get("first_failure_ist")), "")
        verdict = (f"event {eid} UNRESOLVABLE while serving — mapped offers still reference it but offer-platform cannot resolve it "
                   f"({int(tot)} event_not_found_in_cache remaps in {minutes} min on {', '.join(sorted({f['deployable'] for f in fails}))}"
                   f"{', since ' + since if since else ''}) → modified-slot remap fails → FetchUserOffersV3 / FetchOfferIds return gRPC Internal (code 13)")
        if disabled_audit:
            verdict += f"; cause: the event was DISABLED {audit.get('disabled_at_ist')} by {audit.get('disabled_by')} AFTER offers were mapped to it"
        state = "UNRESOLVABLE_REFERENCED"
    elif disabled_audit:
        verdict = f"event {eid} DISABLED {audit.get('disabled_at_ist')} by {audit.get('disabled_by')} — no remap failures in the last {minutes} min (no live offers reference it, or the remap now skips disabled events)"
        state = "DISABLED"
    elif bi["present_in_offer_platform"] and (in_active or in_fetch) and bi["programs_seen"]:
        verdict = f"event {eid} RESOLVABLE — in offer-platform cache, in the active events, {bi['programs_seen']} program(s); no remap failures in the last {minutes} min"
        state = "RESOLVABLE"
    elif bi["present_in_offer_platform"]:
        verdict = f"event {eid} present in offer-platform but {'absent from the active events fetch' if not (in_active or in_fetch) else 'with no programs'} — not servable yet, not failing"
        state = "NOT_SERVABLE"
    else:
        verdict = f"event {eid} NOT KNOWN to offer-platform (events byid empty) — check the id in the admin panel / event-service"
        state = "UNKNOWN"
    return {"event_id": eid, "state": state, "verdict": verdict,
            "offer_platform_view": {**bi, "in_active_events": in_active, "in_fetch_from_event_service": in_fetch},
            "events_byid": ot._bounded(byid_times)[:3500] if not isinstance(byid_times, str) else byid_times[:3500],
            "zk_remap_keys": zk, "audit": audit, "remap_failures": fails or [{"note": f"no remap failures for event {eid} in the last {minutes} min on offer-platform / ranking"}],
            "read": ("verdict + audit.summary are the answer's first two bullets; remap_failures[*] gives the count/since for the card; "
                     "then kibana_errors(deployable='offer-platform', query='\"could not resolve every event\"') for the lines and a pid/sid, "
                     "pom_snapshot(pid, sid) to show the offers that still reference the event, and #offers-infra-alerts for the GRPC_5XX alerts. "
                     "Known case E1 (3 Dec 2026, event 1020) in references/known-cases.md has the fix and the Do line.")}
