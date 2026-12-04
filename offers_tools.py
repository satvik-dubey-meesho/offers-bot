"""
Read-only tools over the offers team's debug endpoints, declared in config/endpoints.yml and served two ways:

  * in-process inside the bot (claude_agent_sdk.create_sdk_mcp_server) — tool names mcp__offers__* and mcp__optin__*;
  * as a standalone network MCP (FastMCP, streamable-HTTP over HTTP/1.1) via mcp_http.py — so Cipher/Khoj, other bots
    or anyone's Claude Code can call the same tools from the VM.

Only GET routes are declared. DELETE/POST debug routes are deliberately NOT exposed. Two things live in code, not YAML:
the composite `pom_snapshot` (fans out over many routes and computes a comparison) and the `zk_grep` post-filter.
Every response is annotated with `<field>_ist` / `_timeslots_ist` / `<field>_human` so the model never converts epochs.

Env:
  OFFERS_ENDPOINTS_YML    default ./config/endpoints.yml
  OFFERS_DEBUG_BASE_URL   default http://offer-platform-go-http.prd.meesho.int   (stg: http://offer-platform-go-http.stg.meesho.int)
  OPTIN_DEBUG_BASE_URL    default http://supplier-optin-panel.prd.meesho.int     (stg: http://supplier-optin-panel.stg.meesho.int)
  OFFERS_DEBUG_HEADERS    optional JSON object of extra headers — lives in the env file, never in prompts
  OFFERS_DEBUG_TIMEOUT_S  default 10
"""

from __future__ import annotations

import asyncio
import inspect
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

import yaml

import event_tools
import log_tools

MAX_TEXT = 30_000   # events/active alone is ~46 events; keep tool results bounded so one call doesn't cost $0.5
ENDPOINTS_YML = os.environ.get("OFFERS_ENDPOINTS_YML", os.path.join(os.path.dirname(os.path.abspath(__file__)), "config", "endpoints.yml"))

_UUID = re.compile(r"^[0-9a-fA-F-]{36}$")
_COMPOSITE = re.compile(r"^[A-Za-z0-9_:\-]{1,128}$")          # composite offer ids are opaque tokens
_INT = re.compile(r"^\d{1,19}$")
_TOKEN = re.compile(r"^[A-Za-z0-9_\-:.]{1,64}$")


# =================================================================== param validation (by YAML `type`)
def _v_int(v, name):
    s = str(v).strip()
    if not _INT.match(s):
        raise ValueError(f"{name} must be a positive integer")
    return s


def _v_int_list(v, name):
    ids = ",".join(_v_int(x, name) for x in str(v or "").split(",") if x.strip())
    if not ids:
        raise ValueError(f"{name} (comma-separated integers) required")
    return ids


def _v_offer_id(v, name):
    s = str(v).strip()
    if not (_UUID.match(s) or _COMPOSITE.match(s)):
        raise ValueError(f"{name} must be an offer UUID or a composite offer id")
    return quote(s, safe="")


def _v_user_id(v, name):
    s = str(v or "").strip()
    if not s or len(s) > 64:
        raise ValueError(f"{name} required")
    return quote(s, safe="")


def _v_token(v, name):
    s = str(v or "").strip()
    if not _TOKEN.match(s):
        raise ValueError(f"{name} must be a short id/token")
    return s


def _v_token_list(v, name):
    f = ",".join(_v_token(x.strip(), name) for x in str(v or "").split(",") if x.strip())
    if not f:
        raise ValueError(f"{name} (comma-separated) required")
    return f


def _v_bool(v, name):
    return "true" if str(v).strip().lower() in ("true", "1", "yes") else "false"


def _v_str(v, name):
    return str(v)


_VALIDATORS = {"int": _v_int, "int_list": _v_int_list, "offer_id": _v_offer_id, "user_id": _v_user_id,
               "token": _v_token, "token_list": _v_token_list, "bool": _v_bool, "str": _v_str}


def _validate(spec: dict, name: str, raw):
    t = spec.get("type", "str")
    if t == "enum":
        values = [str(x) for x in spec.get("values", [])]
        s = str(raw).strip()
        for cand in (s, s.lower(), s.upper()):
            if cand in values:
                return cand
        raise ValueError(f"{name} must be one of {values}")
    if t == "size":
        n = int(_v_int(raw, name))
        return str(min(n, int(spec.get("max", n))))
    return _VALIDATORS[t](raw, name)


# =================================================================== time annotation (IST, LIVE/UPCOMING/ENDED)
IST = timezone(timedelta(hours=5, minutes=30))
_SLOT_RX = re.compile(r"^(\d{13})#(\d{13})$")
_TIMEISH = ("time", "_at", "slot", "start", "end", "expire", "date", "valid", "created", "updated", "modified")
_DURATIONISH = ("ttl", "duration", "expiry", "lookahead", "look_ahead", "window")


def _is_epoch(v) -> bool:
    s = str(v)
    return s.isdigit() and (len(s) == 13 or len(s) == 10) and s[0] != "0"


def _ist(v) -> str:
    s = str(v); ts = int(s) / (1000 if len(s) == 13 else 1)
    return datetime.fromtimestamp(ts, IST).strftime("%Y-%m-%d %H:%M IST")


def _rel(v, now: float) -> str:
    s = str(v); ts = int(s) / (1000 if len(s) == 13 else 1)
    d = int(ts - now); past = d < 0; d = abs(d)
    days, rem = divmod(d, 86400); hours, rem = divmod(rem, 3600); mins = rem // 60
    txt = (f"{days}d {hours}h" if days else f"{hours}h {mins}m" if hours else f"{mins}m")
    return f"{txt} ago" if past else f"in {txt}"


def _human_duration(v, key: str) -> str:
    ms = float(v) * (1 if ("ms" in key or float(v) > 10_000_000) else 1000)   # ms unless clearly seconds
    d = int(abs(ms) // 1000); days, rem = divmod(d, 86400); h, rem = divmod(rem, 3600); m, s = divmod(rem, 60)
    return f"{days}d {h}h {m}m" if days else f"{h}h {m}m {s}s" if h else f"{m}m {s}s"


def slot_desc(a, b, now: float | None = None) -> str:
    """'2026-10-23 00:00 IST → 2026-11-03 00:00 IST (LIVE now, ends in 2h 10m)' for a start#end pair."""
    now = time.time() if now is None else now
    ta = int(a) / 1000; tb = int(b) / 1000
    if ta <= now < tb:
        state = f"LIVE now, ends {_rel(b, now)}"
    elif now < ta:
        state = f"UPCOMING, starts {_rel(a, now)}"
    else:
        state = f"ENDED {_rel(b, now)}"
    return f"{_ist(a)} → {_ist(b)} ({state})"


def annotate_times(obj, now: float | None = None, depth: int = 0):
    """Add `<key>_ist` for epochs under time-ish keys and for `start#end` slot strings, `_timeslots_ist` for POM slot keys,
    `<key>_human` for TTL/duration numbers — so the model never has to convert epochs itself."""
    now = time.time() if now is None else now
    if depth > 14:
        return obj
    if isinstance(obj, dict):
        out = {}
        slot_keys = []
        for k, v in obj.items():
            out[k] = annotate_times(v, now, depth + 1)
            ks = str(k); kl = ks.lower()
            if _SLOT_RX.match(ks):
                slot_keys.append(ks)
            if isinstance(v, str) and _SLOT_RX.match(v):
                a, b = _SLOT_RX.match(v).groups(); out[k] = slot_desc(a, b, now)          # replace, nothing raw to quote
            elif isinstance(v, (int, str)) and not isinstance(v, bool) and _is_epoch(v) and any(x in kl for x in _TIMEISH) and "ttl" not in kl:
                out[ks + "_ist"] = f"{_ist(v)} ({_rel(v, now)})"
            elif isinstance(v, list) and v and all(isinstance(x, str) and _SLOT_RX.match(x) for x in v):
                out[k] = [slot_desc(*_SLOT_RX.match(x).groups(), now) for x in v]
            elif isinstance(v, (int, float, str)) and not isinstance(v, bool) and any(x in kl for x in _DURATIONISH) \
                    and str(v).lstrip("-").replace(".", "", 1).isdigit():
                out[ks + "_human"] = _human_duration(v, kl)
        if slot_keys:
            out["_timeslots_ist"] = {k: slot_desc(*_SLOT_RX.match(k).groups(), now) for k in slot_keys}
        return out
    if isinstance(obj, list):
        return [annotate_times(x, now, depth + 1) for x in obj]
    return obj


def _bounded(obj) -> str:
    try:
        obj = annotate_times(obj)
    except Exception:
        pass
    s = obj if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False, default=str)
    return s if len(s) <= MAX_TEXT else s[:MAX_TEXT] + f"\n…[truncated at {MAX_TEXT} chars]"


# =================================================================== the YAML-declared client
def load_endpoints(path: str = ENDPOINTS_YML) -> dict:
    with open(path, encoding="utf-8") as f:
        doc = yaml.safe_load(f) or {}
    if int(doc.get("version", 0)) != 1 or "services" not in doc:
        raise ValueError(f"{path}: expected version: 1 with a services: map")
    return doc


class DeclaredClient:
    """One service from endpoints.yml: validates params per the declaration, builds the route, GETs it."""

    def __init__(self, service: str, doc: dict | None = None) -> None:
        doc = doc or load_endpoints()
        if service not in doc["services"]:
            raise KeyError(f"service {service!r} not in {ENDPOINTS_YML}")
        self.service = service
        self.cfg = doc["services"][service]
        self.tools: dict = self.cfg.get("tools") or {}
        self.base = os.environ.get(self.cfg.get("base_url_env", ""), self.cfg.get("default_base_url", "")).rstrip("/")
        self.timeout_s = float(os.environ.get(self.cfg.get("timeout_env", "OFFERS_DEBUG_TIMEOUT_S"), "10"))
        try:
            self.headers = json.loads(os.environ.get(self.cfg.get("headers_env", ""), "") or "{}")
        except json.JSONDecodeError:
            self.headers = {}

    # ---- transport: plain HTTP/1.1 GET
    async def get(self, path: str, params: dict | None = None, headers: dict | None = None) -> dict:
        import aiohttp
        params = {k: v for k, v in (params or {}).items() if v not in (None, "")}
        url = f"{self.base}{path}"
        connector = aiohttp.TCPConnector(resolver=aiohttp.ThreadedResolver())   # OS resolver: honours VPN split-DNS
        hdrs = {"Accept": "application/json", **self.headers, **(headers or {})}
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=self.timeout_s), connector=connector) as s:
            async with s.get(url, params=params, headers=hdrs) as r:
                body = await r.text()
                if r.status in (404, 500) and "not found" in body.lower():
                    return {"_note": "not found (no such row)", "url": url, "params": params or None}
                if r.status == 401:
                    raise RuntimeError(f"HTTP 401 {url}: the service refused the bot's client key ({self.cfg.get('headers_env') or 'no headers_env'}); "
                                       "the tool exists but is not enabled for this bot - say so, do not retry")
                if r.status >= 400:
                    raise RuntimeError(f"HTTP {r.status} {url}: {body[:300]}")
                if not body.strip():
                    return {"_note": "200 with empty body = cache/DB miss (debug routes return nil, not 404)", "url": url}
                try:
                    data = json.loads(body)
                except json.JSONDecodeError:
                    data = body
                return {"url": url, "params": params or None, "data": data}

    # ---- declaration → request
    def _params(self, tool: str, raw: dict) -> dict:
        spec = self.tools[tool]
        pspec: dict = spec.get("params") or {}
        given = {k: v for k, v in (raw or {}).items() if v not in (None, "")}
        unknown = set(given) - set(pspec)
        if unknown:
            raise ValueError(f"{tool}: unknown parameter(s) {sorted(unknown)}")
        out = {}
        for name, ps in pspec.items():
            val = given.get(name, ps.get("default"))
            if val in (None, ""):
                req = ps.get("required", False)
                rif = ps.get("required_if") or {}
                if rif:
                    req = all(str(given.get(k, pspec.get(k, {}).get("default"))) == str(v) for k, v in rif.items())
                if req:
                    raise ValueError(f"{tool}: {name} is required")
                continue
            out[name] = _validate(ps, name, val)
        for group in spec.get("any_of") or []:
            if not any(g in out for g in group):
                raise ValueError(f"{tool}: give at least one of {group}")
        for dname, d in (spec.get("derive") or {}).items():
            src = out.get(d["from"])
            out[dname] = str(d["map"].get(src, ""))
        return out

    def _route(self, tool: str, p: dict) -> tuple[str, dict]:
        spec = self.tools[tool]
        path = spec.get("path")
        if isinstance(path, dict):
            key = p.get(path["by"])
            tmpl = path.get(str(key), path.get("default"))
            if tmpl is None:
                raise ValueError(f"{tool}: no route for {path['by']}={key!r}")
        else:
            tmpl = path
        used = set(re.findall(r"{(\w+)}", tmpl))
        try:
            url_path = tmpl.format(**{k: p.get(k, "") for k in used})
        except KeyError as e:
            raise ValueError(f"{tool}: missing path parameter {e}") from None
        query = {qname: p[pname] for qname, pname in (spec.get("query") or {}).items() if pname in p}
        return url_path, query

    def _headers(self, tool: str, p: dict) -> dict:
        """Per-call request headers from the declaration: `headers: {supplier-id: supplier_id}` (header <- param) and
        `static_headers: {entity-type: SUPPLIER}` (fixed). Service-level headers (the client key) come from headers_env."""
        spec = self.tools[tool]
        out = {str(h): str(v) for h, v in (spec.get("static_headers") or {}).items()}
        for hname, pname in (spec.get("headers") or {}).items():
            if pname in p and p[pname] not in (None, ""):
                out[str(hname)] = str(p[pname])
        return out

    async def call(self, tool: str, **raw):
        if tool not in self.tools:
            raise KeyError(f"{self.service}: no tool {tool!r} in {ENDPOINTS_YML}")
        spec = self.tools[tool]
        p = self._params(tool, raw)
        comp = spec.get("composite")
        if comp:
            return await COMPOSITES[comp](self, **p)
        path, query = self._route(tool, p)
        res = await self.get(path, query, self._headers(tool, p))
        post = spec.get("post")
        if post:
            res = POST_HOOKS[post](res, p)
        return res

    def __getattr__(self, name):            # client.offer_details("id", "db") and client.offer_details(id=..., tier=...) both work
        if name.startswith("_") or name not in self.__dict__.get("tools", {}):
            raise AttributeError(name)
        order = list((self.tools[name].get("params") or {}).keys())
        async def _m(*args, **kw):
            if len(args) > len(order):
                raise TypeError(f"{name} takes at most {len(order)} positional arguments")
            return await self.call(name, **dict(zip(order, args)), **kw)
        return _m

    def specs(self) -> list[tuple[str, str, dict]]:
        """(name, description, {param: str}) for every declared tool — what both MCP adapters register."""
        return [(name, " ".join(str(spec.get("description", "")).split()), {p: str for p in (spec.get("params") or {})})
                for name, spec in self.tools.items()]


def OffersDebugClient() -> DeclaredClient:
    return DeclaredClient("offers")


def OptinDebugClient() -> DeclaredClient:
    return DeclaredClient("optin")


# =================================================================== code hooks referenced from the YAML
def zk_grep(res: dict, p: dict) -> dict:
    """Keep only ZK keys whose dotted path matches p['grep'] (case-insensitive); grep='' = everything."""
    grep = p.get("grep", "")
    data = res.get("data") if isinstance(res, dict) else None
    if not grep or not isinstance(data, dict):
        return res
    rx = re.compile(grep, re.I)
    def walk(node, path):
        if isinstance(node, dict):
            out = {}
            for k, v in node.items():
                pth = f"{path}.{k}" if path else str(k)
                if rx.search(pth):
                    out[k] = v
                else:
                    kept = walk(v, pth)
                    if kept not in (None, {}, []):
                        out[k] = kept
            return out
        return None
    res = dict(res); res["data"] = walk(data, ""); res["_note"] = f"filtered by grep={grep!r}; call with grep='' for the full config"
    return res


async def pom_snapshot(client: DeclaredClient, product_id: str, supplier_id: str, include_raw: str = "false") -> dict:
    """ONE call for a (product_id, supplier_id): POM across currentvalid/service/cache/db, every offer's details (service +
    db) and base template, NDP upcoming, the offers' events (modified slots) and the ZK remap/kill-switch keys — with a
    computed comparison so the model does not have to diff tiers by hand. Times are given in IST (slot_desc)."""
    pid, sid = product_id, supplier_id
    tiers = ("currentvalid", "service", "cache", "db")
    got = await asyncio.gather(*(client.call("product_supplier_offers", product_id=pid, supplier_id=sid, tier=x) for x in tiers), return_exceptions=True)
    tier_res = {x: (r if not isinstance(r, Exception) else {"_error": str(r)}) for x, r in zip(tiers, got)}
    slot_rx = re.compile(r"\b(\d{13})#(\d{13})\b")
    uuid_rx = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b")
    hex_rx = re.compile(r"\b[0-9a-f]{32}\b")
    per_tier, ids_order = {}, []
    for x in tiers:
        txt = json.dumps(tier_res[x], default=str)
        ids = []
        for m in uuid_rx.findall(txt) + hex_rx.findall(txt):
            if m not in ids:
                ids.append(m)
        slots = sorted({f"{a}#{b}" for a, b in slot_rx.findall(txt)})
        per_tier[x] = {"offer_ids": ids, "timeslots": [slot_desc(*s.split("#")) for s in slots], "timeslots_epoch": slots,
                       "note": tier_res[x].get("_note") if isinstance(tier_res[x], dict) else None,
                       "error": tier_res[x].get("_error") if isinstance(tier_res[x], dict) else None}
        for i in ids:
            if i not in ids_order:
                ids_order.append(i)
    ids_order = ids_order[:6]
    keep = ("status", "event_id", "program_id", "opt_in_id", "funding_type", "offer_type", "created_at", "updated_at",
            "created_by", "client_id", "disabled_by", "disabled_reason", "disabled_client_id", "base_offer_details_id",
            "audience_ids", "applicable_on_all_products", "inventory_count", "version", "timeslots", "time_slots",
            "discounts", "discount", "redemption_id", "construct", "name", "schema_version", "remote_cache_expire_at")

    def pick(d):
        if not isinstance(d, dict):
            return None
        inner = d.get("data") if isinstance(d.get("data"), dict) else d
        out = {k: inner[k] for k in keep if k in inner}
        for v in inner.values():        # one level of nesting (e.g. {"offer": {...}})
            if isinstance(v, dict):
                for k in keep:
                    if k in v and k not in out:
                        out[k] = v[k]
        if "_note" in d:
            out["_note"] = d["_note"]
        return out or {"_raw_keys": list(inner.keys())[:12]}

    async def details(oid):
        svc, db, base = await asyncio.gather(client.call("offer_details", id=oid, tier="service"), client.call("offer_details", id=oid, tier="db"),
                                             client.call("base_offer_details", id=oid, tier="service"), return_exceptions=True)
        return oid, {"service": pick(svc) if not isinstance(svc, Exception) else {"_error": str(svc)},
                     "db": pick(db) if not isinstance(db, Exception) else {"_error": str(db)},
                     "base_template": pick(base) if not isinstance(base, Exception) else {"_error": str(base)}}

    det = dict(await asyncio.gather(*(details(o) for o in ids_order))) if ids_order else {}
    event_ids = []
    for o in det.values():
        for tier in ("service", "db"):
            e = (o.get(tier) or {}).get("event_id")
            if e not in (None, "") and str(e) not in event_ids:
                event_ids.append(str(e))
    ev_got = await asyncio.gather(*(client.call("events", mode="byid", id=e) for e in event_ids[:3]), return_exceptions=True)
    events = {}
    for e, r in zip(event_ids[:3], ev_got):
        if isinstance(r, Exception):
            events[e] = {"_error": str(r)}
        else:
            txt = json.dumps(r, default=str)
            mslots = sorted({f"{a}#{b}" for a, b in slot_rx.findall(txt)})
            events[e] = {"modified_time_slots": [slot_desc(*s.split("#")) for s in mslots], "modified_time_slots_epoch": mslots,
                         "snippet": json.dumps(annotate_times(r), default=str)[:1800]}   # IST next to every epoch
    ndp, zk = await asyncio.gather(client.call("upcoming_ndp_offers", product_id=pid, supplier_id=sid), client.call("zk_config"), return_exceptions=True)
    cache_slots, db_slots = set(per_tier["cache"]["timeslots_epoch"]), set(per_tier["db"]["timeslots_epoch"])
    ev_slots = {s for e in events.values() for s in e.get("modified_time_slots_epoch", [])}
    comparison = {
        "now_ist": datetime.now(IST).strftime("%Y-%m-%d %H:%M IST"),
        "currently_valid_offer_ids": per_tier["currentvalid"]["offer_ids"],
        "offer_ids_by_tier": {x: per_tier[x]["offer_ids"] for x in tiers},
        "cache_vs_db_timeslots_differ": bool(cache_slots and db_slots and cache_slots != db_slots),
        "cache_slots_match_event_modified_slots": bool(cache_slots and cache_slots <= ev_slots) if ev_slots else None,
        "verdict_hint": None,
    }
    if comparison["cache_vs_db_timeslots_differ"]:
        comparison["verdict_hint"] = ("cache timeslots == the event's modified_time_slots → sale-date REMAPPING by design, not staleness"
                                      if comparison["cache_slots_match_event_modified_slots"] else
                                      "cache and DB timeslots differ and the cache slots are NOT the event's modified slots → check zk event.modifiedOfferReadSlots / program modified_time_slots before calling it stale")
    statuses = {o: {t: (d.get(t) or {}).get("status") for t in ("service", "db")} for o, d in det.items()}
    comparison["status_by_offer"] = statuses
    now_s = time.time()
    all_slots = sorted(cache_slots | db_slots | set(per_tier.get("service", {}).get("timeslots_epoch") or []))
    covering = [s for s in all_slots if int(s.split("#")[0]) / 1000 <= now_s < int(s.split("#")[1]) / 1000]
    comparison["slots_covering_now"] = [slot_desc(*s.split("#"), now=now_s) for s in covering]
    if ids_order and not comparison["currently_valid_offer_ids"]:
        disabled = [o for o, s in statuses.items() if str(s.get("service") or s.get("db") or "").upper() == "DISABLED"]
        if disabled and len(disabled) == len(ids_order):
            why = "all mapped offers are DISABLED"
        elif covering:
            why = ("a slot COVERS NOW but currentvalid is empty → the offer is FILTERED before serving (disabled event/optin/"
                   "program, zero inventory, audience gate, or a FGO/combo/NDP construct that is served outside POM currentvalid)"
                   " — verdict FILTERED (name the filter), never 'no slot covers now'")
        else:
            nxt = [s for s in all_slots if int(s.split("#")[0]) / 1000 > now_s]
            past = [s for s in all_slots if int(s.split("#")[1]) / 1000 <= now_s]
            why = ("no slot covers now: " + ("next starts " + _ist(nxt[0].split("#")[0]) if nxt else "no upcoming slot")
                   + (", last ended " + _ist(past[-1].split("#")[1]) if past else "") + " → verdict UPCOMING or ENDED")
        comparison["why_nothing_valid_now"] = why
    for x in tiers:
        per_tier[x].pop("timeslots_epoch", None)
    for e in events.values():
        e.pop("modified_time_slots_epoch", None)
    out = {"product_id": pid, "supplier_id": sid, "comparison": comparison, "tiers": per_tier, "offers": det, "events": events,
           "ndp_upcoming": (ndp if not isinstance(ndp, Exception) else {"_error": str(ndp)}),
           "zk_remap_and_killswitches": ((zk.get("data") if isinstance(zk, dict) else zk) if not isinstance(zk, Exception) else {"_error": str(zk)})}
    if str(include_raw).lower() in ("true", "1", "yes"):
        out["raw_tiers"] = tier_res
    return out


# =================================================================== sources: real dashboards + Slack
DASHBOARDS_YML = os.environ.get("OFFERS_BOT_DASHBOARDS_YML", os.path.join(os.path.dirname(os.path.abspath(__file__)), "config", "dashboards.yml"))


def load_dashboards() -> dict:
    import yaml
    with open(DASHBOARDS_YML) as f:
        return yaml.safe_load(f)


def _deployable_vars(d: dict, name: str) -> dict:
    g = d["grafana"]
    name = name.strip()
    if name.startswith("prd-"):                      # a namespace was passed instead of the deployable name
        name = name[4:]
    v = dict((g.get("deployables") or {}).get(name) or
             {"namespace": f"prd-{name}", "envoy_cluster": f"prd-{name}_prd-{name}-primary_80", "service": name, "kind": "grpc"})
    v["gke_cluster"] = g.get("gke_cluster", "")
    return v


def _parse_ist(s: str) -> float:
    """'2026-12-03 14:00' (IST) → epoch seconds."""
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M"):
        try:
            return datetime.strptime(s.strip().replace(" IST", ""), fmt).replace(tzinfo=IST).timestamp()
        except ValueError:
            continue
    raise ValueError(f"time {s!r} is not 'YYYY-MM-DD HH:MM' IST")


def grafana_url(d: dict, key: str, dep_vars: dict, frm: float, to: float) -> str:
    from urllib.parse import urlencode
    db = d["grafana"]["dashboards"][key]
    path = f"/d/{db['uid']}" + (f"/{db['slug']}" if db.get("slug") else "")
    q = [("orgId", "1"), ("from", str(int(frm * 1000))), ("to", str(int(to * 1000)))]
    for k, v in (db.get("vars") or {}).items():
        val = str(v).format(**dep_vars) if "{" in str(v) else str(v)
        if val:
            q.append((f"var-{k}", val))
    for k, v in (db.get("extra") or {}).items():               # e.g. viewPanel: "79" — one panel of the board
        q.append((str(k), str(v)))
    return f"{d['grafana']['base'].rstrip('/')}{path}?{urlencode(q)}"


async def dashboard_links(client, keys: str = "", deployable: str = "offer-platform", minutes: int = 30,
                          from_ist: str = "", to_ist: str = "") -> dict:
    """Slack-ready links to the team's real dashboards for a deployable and a time window."""
    d = load_dashboards()
    now = time.time()
    to = _parse_ist(to_ist) if to_ist else now
    frm = _parse_ist(from_ist) if from_ist else (to - int(minutes or 30) * 60)
    dep = (deployable or "offer-platform").strip()
    dv = _deployable_vars(d, dep)
    wanted = [k.strip() for k in (keys or "").split(",") if k.strip()] or list((d["grafana"].get("defaults") or {}).get(dv.get("kind", "grpc"), ["golang"]))
    links, unknown = [], []
    for k in wanted:
        if k not in d["grafana"]["dashboards"]:
            unknown.append(k); continue
        db = d["grafana"]["dashboards"][k]
        url = grafana_url(d, k, dv, frm, to)
        label = db["title"] if not db.get("vars") else f"{db['title']} · {dv.get('namespace') or dep}"
        links.append({"key": k, "title": db["title"], "use": db["use"], "url": url, "slack": f"<{url}|{label}>"})
    out = {"deployable": dep, "variables": {k: v for k, v in dv.items() if k != "kind"},
           "window_ist": f"{_ist(int(frm * 1000))} → {_ist(int(to * 1000))}", "links": links}
    if unknown:
        out["unknown_keys"] = unknown
        out["known_keys"] = list(d["grafana"]["dashboards"].keys())
    return out


def graphs_footer(calls: list[dict], kibana_urls: list[str], minutes_default: int = 30) -> str:
    """'*Graphs:* <url|Offer Platform Golang> · … · <kibana|logs>' for the deployables the answer looked at.
    calls = the inputs of the dashboard_links calls made while answering (deployable / keys / window)."""
    d = load_dashboards()
    g = d["grafana"]
    now = time.time()
    links: list[str] = []
    seen: set[str] = set()
    deps = [c.get("deployable") or "offer-platform" for c in calls] or []
    for c in (calls or [{"deployable": "offer-platform"}] if not deps else calls):
        dep = (c.get("deployable") or "offer-platform").strip()
        dv = _deployable_vars(d, dep)
        try:
            to = _parse_ist(c["to_ist"]) if c.get("to_ist") else now
            frm = _parse_ist(c["from_ist"]) if c.get("from_ist") else to - int(c.get("minutes") or minutes_default) * 60
        except (ValueError, TypeError):
            to, frm = now, now - minutes_default * 60
        kind = dv.get("kind", "grpc")
        keys = [k.strip() for k in str(c.get("keys") or "").split(",") if k.strip()] or list((g.get("defaults") or {}).get(kind, ["golang"]))
        keys += list((g.get("details_extra") or {}).get(kind, []))
        for k in keys:
            db = g["dashboards"].get(k)
            if not db or (k, dv.get("namespace")) in seen:
                continue
            seen.add((k, dv.get("namespace")))
            label = db["title"] + (f" · {dv['namespace']}" if db.get("vars") and "{namespace}" in json.dumps(db["vars"]) and len(deps) > 1 else "")
            links.append(f"<{grafana_url(d, k, dv, frm, to)}|{label}>")
    for u in kibana_urls[-3:]:
        if u not in seen:
            seen.add(u); links.append(f"<{u}|{log_tools._kibana_label(u)}>")
    return ("*Graphs:* " + " · ".join(links)) if links else ""


async def dashboard_catalog(client) -> dict:
    d = load_dashboards()
    g, s, sl = d["grafana"], d.get("superset") or {}, d.get("slack") or {}
    return {
        "grafana": [{"key": k, "title": v["title"], "use": v["use"]} for k, v in g["dashboards"].items()],
        "grafana_defaults_by_kind": g.get("defaults"),
        "deployables": list((g.get("deployables") or {}).keys()),
        "superset": {"note": s.get("note"), "dashboards": [
            {"key": k, "title": v["title"], "use": v.get("use"), "url": f"{s['base'].rstrip('/')}/superset/dashboard/{v['id']}/",
             "slack": f"<{s['base'].rstrip('/')}/superset/dashboard/{v['id']}/|{v['title']}>"} for k, v in (s.get("dashboards") or {}).items()]},
        "kibana": {"base": (d.get("kibana") or {}).get("base"),
                   "how": "kibana_errors(deployable, minutes) = what is erroring and what each error IS (dependency, failure, fallback, source line, today vs yesterday, link per pattern); kibana_logs(deployable, query, minutes) = raw lines / follow a trace_id. Links come from the results, never hand-built."},
        "metabase": d.get("metabase"),
        "slack": {"how": "read: ucl → mcp__ucl__slack_get_channel_history(channel); read: bot → slack_recent(channel)",
                  "channels": [{"name": k, **v} for k, v in (sl.get("channels") or {}).items()]},
    }


async def slack_recent(client, channel: str, hours: int = 6, limit: int = 30) -> dict:
    """Recent messages of a channel via the bot's own token (conversations.history; the bot must be a member)."""
    import aiohttp
    d = load_dashboards()
    chans = (d.get("slack") or {}).get("channels") or {}
    name = (channel or "").strip().lstrip("#")
    cfg = chans.get(name) or next((v | {"name": k} for k, v in chans.items() if v.get("id") == name), None)
    cid = (cfg or {}).get("id") or (name if name.startswith("C") else "")
    if not cid:
        return {"error": f"unknown channel {channel!r}", "known": list(chans.keys())}
    token = os.environ.get("SLACK_BOT_TOKEN", "")
    if not token:
        return {"error": "SLACK_BOT_TOKEN not set in this process"}
    oldest = time.time() - int(hours or 6) * 3600
    connector = aiohttp.TCPConnector(resolver=aiohttp.ThreadedResolver())
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15), connector=connector) as s:
        async with s.get("https://slack.com/api/conversations.history", params={"channel": cid, "oldest": f"{oldest:.6f}", "limit": str(int(limit or 30))},
                         headers={"Authorization": f"Bearer {token}"}) as r:
            data = await r.json(content_type=None)
    if not data.get("ok"):
        err = data.get("error", "unknown")
        out = {"error": f"slack {err} for #{name} ({cid})"}
        if err == "not_in_channel":
            out["fix"] = f"invite the bot in Slack: /invite @Offers Bot in #{name}"
            if (cfg or {}).get("read") == "ucl":
                out["alternative"] = f"mcp__ucl__slack_get_channel_history(channel=\"{name}\") — UCL's app is a member"
        return out
    ws = (d.get("slack") or {}).get("workspace", "https://meesho.slack.com").rstrip("/")
    msgs = []
    for m in data.get("messages", []):
        ts = m.get("ts", "0")
        msgs.append({"time_ist": _ist(int(float(ts) * 1000)), "from": m.get("user") or m.get("bot_id") or m.get("username") or "?",
                     "text": (m.get("text") or "")[:400], "replies": m.get("reply_count", 0),
                     "permalink": f"{ws}/archives/{cid}/p{ts.replace('.', '')}"})
    return {"channel": f"#{name}", "id": cid, "window_hours": int(hours or 6), "count": len(msgs), "messages": msgs,
            "_note": "" if msgs else f"no messages in the last {hours} h"}


COMPOSITES = {"pom_snapshot": pom_snapshot, "dashboard_links": dashboard_links, "dashboard_catalog": dashboard_catalog,
              "slack_recent": slack_recent, "kibana_errors": log_tools.kibana_errors, "kibana_logs": log_tools.kibana_logs,
              "event_snapshot": event_tools.event_snapshot, "event_audit": event_tools.event_audit, "remap_failures": event_tools.remap_failures,
              "optin_panel_errors": log_tools.optin_panel_errors, "event_serving": event_tools.event_serving}
POST_HOOKS = {"zk_grep": zk_grep}


# =================================================================== the two adapters
def _sdk_server(name: str, client: DeclaredClient):
    from claude_agent_sdk import create_sdk_mcp_server, tool
    tools = []
    for tname, desc, schema in client.specs():
        def make(tname=tname):
            async def handler(args):
                try:
                    return {"content": [{"type": "text", "text": _bounded(await client.call(tname, **{k: v for k, v in (args or {}).items() if v not in (None, "")}))}]}
                except Exception as e:
                    return {"content": [{"type": "text", "text": f"ERROR: {e}"}], "is_error": True}
            return handler
        tools.append(tool(tname, desc, schema)(make()))
    return create_sdk_mcp_server(name=name, version="2.0.0", tools=tools)


def gated_services(doc: dict | None = None) -> dict:
    """{service: env var} for every declared service whose key is NOT set — declared, not enabled. main.py tells the
    model so it says "needs <env>" instead of inventing a tool or an answer."""
    doc = doc or load_endpoints()
    return {name: cfg["requires_env"] for name, cfg in (doc.get("services") or {}).items()
            if cfg.get("requires_env") and not os.environ.get(cfg["requires_env"])}


def offers_servers() -> dict:
    """In-process MCP servers for the bot, one per service in endpoints.yml. A broken one is skipped, not fatal."""
    out = {}
    doc = load_endpoints()
    gated = gated_services(doc)
    for name, cfg in doc["services"].items():
        if os.environ.get(cfg.get("base_url_env", ""), "x") == "":
            continue   # explicitly disabled with an empty URL
        if name in gated:
            print(f"{name} tools skipped: set {gated[name]} to enable", file=sys.stderr); continue
        try:
            out[name] = _sdk_server(name, DeclaredClient(name, doc))
        except Exception as e:
            print(f"{name} debug tools disabled: {e}", file=sys.stderr)
    return out


def build_fastmcp(host: str = "0.0.0.0", port: int = 8081):
    """The same tools over HTTP (one endpoint, every service), for Khoj/Cipher, other bots or Claude Code."""
    from mcp.server.fastmcp import FastMCP
    mcp = FastMCP("offers", host=host, port=port, instructions=(
        "Read-only probes over Meesho offer-platform-go (POM, offer details, NDP, user offers, audiences, events, ZK config) "
        "and supplier-optin-go (tasks/work units, input discounts, PDR, enrichment, supplier-product ES docs) debug endpoints, "
        "declared in config/endpoints.yml. Times are annotated in IST. Cache timeslots differing from DB is usually "
        "sale-date remapping by design."))
    doc = load_endpoints()
    gated = gated_services(doc)
    for name in doc["services"]:
        if name in gated:
            print(f"{name} tools not served on :8091: set {gated[name]} to enable", file=sys.stderr); continue
        client = DeclaredClient(name, doc)
        for tname, desc, schema in client.specs():
            def make(tname=tname, desc=desc, schema=schema, client=client):
                async def handler(**kwargs):
                    return _bounded(await client.call(tname, **{k: v for k, v in kwargs.items() if v not in (None, "")}))
                # FastMCP builds the input schema from the signature: one str parameter per declared param, str return.
                params = [inspect.Parameter(p, inspect.Parameter.KEYWORD_ONLY, default="", annotation=str) for p in schema]
                handler.__signature__ = inspect.Signature(params, return_annotation=str)
                handler.__name__ = tname
                handler.__doc__ = desc
                return handler
            mcp.add_tool(make(), name=tname, description=desc)
    return mcp


# =================================================================== WDRP / BRP price-order rule (supplier-optin-go)
def _floor_disc(price: float, pct: float) -> float:
    """supplier-optin-go discounted_price_validation.go: floor(price*(100-pct)/100), whole rupees."""
    import math
    return math.floor(float(price) * (100 - float(pct)) / 100)


def _find_num(obj, *names):
    """First numeric value under any of the given keys, searched recursively (tolerant of API shapes)."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            if str(k).lower() in names and isinstance(v, (int, float)) and not isinstance(v, bool):
                return float(v)
        for v in obj.values():
            r = _find_num(v, *names)
            if r is not None:
                return r
    elif isinstance(obj, list):
        for v in obj:
            r = _find_num(v, *names)
            if r is not None:
                return r
    return None


def wdrp_rule(prices: dict, discounts: dict) -> list[dict]:
    """Replicates ValidateDiscountedReturnPrices: for each product with a PRP (Meesho) discount, finalBRP must be < finalPRP.
    prices = {pid: {"brp": x, "prp": y}}, discounts = {pid: {"brp": pct, "prp": pct}} (absent BRP pct = 0)."""
    out = []
    for pid, d in discounts.items():
        p = prices.get(pid) or {}
        brp, prp = p.get("brp"), p.get("prp")
        prp_pct, brp_pct = float(d.get("prp") or 0), float(d.get("brp") or 0)
        row = {"product_id": pid, "brp_price": brp, "prp_price": prp, "wdrp_discount_pct": brp_pct, "meesho_discount_pct": prp_pct}
        if prp is None or brp is None:
            row.update(result="UNKNOWN", why="BRP / PRP price not available for this product")
        elif prp_pct == 0:
            row.update(result="SKIPPED", why="no Meesho (PRP) discount submitted — the rule only runs when PRP is discounted")
        elif brp == 0:
            row.update(result="PASS", why="no BRP price — rule unaffected")
        else:
            fb, fp = _floor_disc(brp, brp_pct), _floor_disc(prp, prp_pct)
            row.update(wdrp_after=fb, meesho_after=fp,
                       result="FAIL" if fb >= fp else "PASS",
                       why=(f"WDRP price after discount ({fb:.2f}) must be less than Meesho price after discount ({fp:.2f}) for product {pid}"
                            if fb >= fp else f"WDRP after discount {fb:.0f} < Meesho after discount {fp:.0f}"))
            if fb >= fp:
                need = next((x for x in range(int(brp_pct), 100) if _floor_disc(brp, x) < fp), None)
                row["fix"] = (f"raise the WDRP discount to ≥ {need}% (WDRP after discount {_floor_disc(brp, need):.0f} < {fp:.0f})" if need is not None
                              else "lower the WDRP price or the Meesho discount")
        out.append(row)
    return out


async def wdrp_check(client: DeclaredClient, supplier_id: str, event_id: str, product_ids: str = "", optin_id: str = "") -> dict:
    """Reproduce the panel's price-order validation for a supplier's submitted discounts on an event: pulls the submitted
    discounts (Scylla input discounts) and the BRP / PRP prices (enrichment when optin_id is given), applies the exact rule
    from supplier-optin-go and names the failing products with the fix. The decisive numbers behind 'something went wrong
    while adding products' / 'please resolve validation errors'."""
    sid, eid = str(supplier_id).strip(), str(event_id).strip()
    pids = [p.strip() for p in (product_ids or "").split(",") if p.strip()]
    if not pids:
        docs = await client.call("optin_supplier_products", supplier_id=sid, size=20, **({"optin_id": optin_id} if optin_id else {}))
        pids = [str(d.get("product_id")) for d in ((docs.get("data") or {}).get("data") or []) if isinstance(d, dict) and d.get("product_id")][:20]
    if not pids:
        return {"supplier_id": sid, "event_id": eid, "error": "no product ids (pass product_ids or an optin_id the supplier is in)"}
    disc = await client.call("optin_input_discounts", supplier_id=sid, event_id=eid, product_ids=",".join(pids))
    inputs = ((disc.get("data") or {}).get("product_discount_inputs") or {}) if isinstance(disc, dict) else {}
    discounts: dict = {}
    for pid, v in inputs.items():
        d = {"brp": _find_num(v, "brp", "brp_discount", "wdrp", "wdrp_discount", "basic_return_price_discount") or 0,
             "prp": _find_num(v, "prp", "prp_discount", "meesho", "meesho_discount", "premium_return_price_discount", "discount", "product_discount") or 0}
        discounts[str(pid)] = d
    prices: dict = {}
    enrich_note = ""
    if optin_id:
        enr = await client.call("optin_enrichment", optin_id=optin_id, supplier_id=sid)
        rows = (enr.get("data") if isinstance(enr, dict) else enr) or {}
        items = rows.get("products") or rows.get("data") or rows.get("items") or (rows if isinstance(rows, list) else [])
        for it in items if isinstance(items, list) else []:
            pid = str(it.get("product_id") or it.get("pid") or it.get("id") or "")
            if pid:
                prices[pid] = {"brp": _find_num(it, "brp", "brp_price", "basic_return_price", "wdrp", "wdrp_price", "input_price_brp"),
                               "prp": _find_num(it, "prp", "prp_price", "premium_return_price", "meesho_price", "input_price_prp")}
    else:
        enrich_note = "pass optin_id to pull BRP / PRP prices (optin_enrichment); without prices the rule cannot be evaluated"
    rows = wdrp_rule(prices, discounts)
    fails = [r for r in rows if r.get("result") == "FAIL"]
    return {"supplier_id": sid, "event_id": eid, "products_checked": len(rows), "submitted_discounts_for": sorted(discounts.keys()),
            "failing": fails, "rows": rows[:25],
            "verdict": (f"{len(fails)} product(s) FAIL the WDRP rule — the panel rejects the submission; fix per product below" if fails else
                        ("no submitted discounts for these products on event " + eid + " (nothing to validate — the supplier never got past submission, or wrong event id)" if not discounts else
                         ("rule PASSES for every product with prices" if prices else "submitted discounts found; " + enrich_note))),
            "rule": "finalBRP = floor(BRP·(100−wdrp%)/100) must be < finalPRP = floor(PRP·(100−meesho%)/100), per product, only when a Meesho (PRP) discount is submitted; absent WDRP discount = 0% (supplier-optin-go internal/domain/discountsubmission/discounted_price_validation.go:71)",
            **({"note": enrich_note} if enrich_note else {})}


COMPOSITES["wdrp_check"] = wdrp_check          # defined below the table; registered here
