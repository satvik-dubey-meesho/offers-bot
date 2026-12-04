"""Offline checks for the card shaper (no model calls): python eval/test_shaper.py"""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("SLACK_BOT_TOKEN", "x"); os.environ.setdefault("SLACK_APP_TOKEN", "x")
import main

PRICING = """This is an exact match to known case D1 (9 Oct, same PID 361796688 — Ajanta)
• productbrand construct: no valid offers now [observed]
*pid 361796688 — PRICING, not offers* — case D1 (9 Oct) repeat
• app price formula: IP (999) − supplier discount (the offer) + shipping = COD (645)
• COD vs UPI gap: ₹119 prepaid/UPI discount applied on top of offer [inferred, High]
• ✓ clean: the 57% offer sets the base discounted price; shipping and prepaid discount are pricing-side
*Why:* the offer is 57% — the ₹645 COD and ₹526 UPI prices are correct once shipping (zone-dependent) and the prepaid/UPI discount are added/subtracted by the pricing stack [inferred, High]
*Do:* share supplier_id so the bot can confirm the exact offer; if the final price still looks wrong after accounting for shipping + prepaid discount, route to pricing — <!subteam^S036VSFCMMM>
*Evidence:* <http://x|POM>"""


def test_verdict_is_bold_line():
    card, details = main._split_details(PRICING)
    assert card.splitlines()[0].startswith("*pid 361796688 — PRICING"), card
    assert "exact match to known case" in details and "exact match" not in card
    assert "productbrand construct" in card                       # bullets before the verdict are kept


def test_do_keeps_routing_clause():
    card, _ = main._split_details(PRICING)
    do = [l for l in card.splitlines() if l.startswith("*Do:*")][0]
    assert "<!subteam^S036VSFCMMM>" in do and "route to pricing" in do, do
    assert len(do) <= main.TAIL_MAX


def test_no_stub_remainders():
    _, details = main._split_details(PRICING)
    assert all(len(l.strip("• ")) >= 30 for l in details.splitlines() if l.strip()), details
    k, r = main._clip("*Why:* " + "word " * 33 + "pricing stack [inferred, High]", 175)
    assert r == "", (k, r)


def test_headings_vs_verdicts():
    assert main._is_heading("*Checks:*") and main._is_heading("*Timeline*") and main._is_heading("*What I found:*")
    for v in ("*pid 1 — LIVE*", "*SID 2883268 — opt-in RUNNING*", "*offer 9bfa66fd — ENDED*", "🟢 *offer-platform UP* — 1k rps"):
        assert not main._is_heading(v), v
    card, details = main._split_details("*Checks:*\n🟢 *offer-platform UP* — 78k rps\n• 5xx 0.00% (Envoy, 15 min) [observed]\n*Do:* nothing")
    assert card.startswith("🟢 *offer-platform UP*"), card
    assert "*Checks:*" in details


def test_bullet_cap_and_evidence():
    body = "*pid 1 — LIVE*\n" + "\n".join(f"• fact {i} [observed]" for i in range(7)) + "\n*Do:* nothing\n*Evidence:* <u|a> · <u|b>"
    card, details = main._split_details(body)
    assert sum(l.startswith("•") for l in card.splitlines()) == main.CARD_MAX_BULLETS
    assert "• fact 6" in details and "*Evidence:*" in card


def test_bullets_under_heading_go_with_it():
    body = ("*pid 1 / sid 2 — by design*\n• fact A [observed]\n• fact B [observed]\n"
            "*How to check such cases yourself:*\n• open the debug tool\n• or call product_supplier_offers\n"
            "*Why:* one offer [inferred, High]\n*Do:* nothing")
    card, details = main._split_details(body)
    assert "open the debug tool" not in card and "open the debug tool" in details, card
    assert "*How to check" in details and card.count("•") == 2 and "*Do:* nothing" in card


def test_short_tail_on_slightly_long_line_is_kept():
    do = "*Do:* nothing — by design. If the reporter needs the exact price breakdown, route to pricing — <!subteam^S036VSFCMMM>; this is by design (case 23 Oct B4)"
    assert len(do) <= main.TAIL_MAX * 1.3
    k, r = main._clip(do, main.TAIL_MAX)
    assert r == "" and k == do, (k, r)


def test_clean_variants_and_no_emails():
    body = ("*pid 1 — LIVE*\n• fact A [observed]\n• ✓ offer side clean: nothing else mapped\n"
            "• uploaded by <mailto:parkavi.c@meesho.com|parkavi.c@meesho.com> via client 50000\n*Do:* nothing")
    card, details = main._split_details(body)
    assert "✓ offer side clean" in card and "mailto" not in card + details and "@meesho.com" not in card + details, card
    assert "`parkavi.c`" in card
    assert main._no_emails("created by `admin@meesho.com` at") == "created by `admin` at"


def test_parenthesis_closed_and_no_raw_slots():
    b = "• SID 159758 is in known case A3 (5 Oct 2026, same SID): bulk discount upload fails because a uniform % violates PRP > WDRP for some PIDs [observed]"
    k, r = main._clip(b, main.BULLET_MAX)
    assert k.count("(") == k.count(")"), k
    assert not r or len(r) >= 30, r
    card, details = main._split_details("*pid 1 — LIVE*\n• slot `1792089876000#1796769076000` covers now [observed]\n*Do:* nothing")
    assert "1792089876000" not in card and "2026-10-16 00:14 IST → 2026-12-09 04:01 IST" in card, card


def test_kept_bullet_never_exceeds_eval_limit():
    for n in range(120, 200, 3):
        line = "• " + ("word " * (n // 5))[:n - 2].rstrip() + " [observed]"
        k, _ = main._clip(line, main.BULLET_MAX)
        assert len(k) <= 160, (n, len(k))


def test_continuation_labels():
    why = "*Why:* " + "a clause with words, " * 14 + "and the end of it all here [inferred, High]"
    card, details = main._split_details("*pid 1 — LIVE*\n• fact [observed]\n" + why + "\n*Do:* nothing")
    assert details.startswith("• *Why, cont.:*"), details


def test_graphs_footer_on_linkless_details():
    text = "*pid 1 — LIVE*\n• fact [observed]\n*Do:* nothing\n---DETAILS---\n• alerts: 3 today, all resolved [observed]\n• mCache deadline exceeded 10% [observed]"
    out = main._with_graphs(text, [{"deployable": "offer-platform", "minutes": "15"}], ["http://kibana-prd-observability.prd.meesho.int/app/discover#/?x=1"])
    card, details = main._split_details(out)
    assert "*Graphs:*" in details and "/d/offer-platform-golang/" in details and "mcache-client-dashboard" in details and "|logs (Kibana)>" in details, details
    assert "*Graphs:*" not in card
    linked = "*pid 1 — LIVE*\n*Do:* nothing\n---DETAILS---\n• see <https://x/y|graph>"
    assert main._with_graphs(linked, [], []) == linked                       # Details already linked → untouched
    assert main._with_graphs("*pid 1 — LIVE*\n*Do:* nothing", [{"deployable": "offer-platform"}], []) == "*pid 1 — LIVE*\n*Do:* nothing"   # no Details part → nothing appended


# ---------------------------------------------------------------- log_tools (Kibana reader), offline with a fake MCP
import asyncio
from datetime import datetime
from urllib.parse import quote_plus
import log_tools, offers_tools


def test_log_helpers():
    k = offers_tools.load_dashboards()["kibana"]
    c = log_tools.classify('Error on userproductsupplier cache retrieval, continuing with db retrieval error="error getting ... from mcache of size 1, sample keys: [op:uspmap-1], error: context deadline exceeded"', k)
    assert c["dependency"].startswith("mCache") and "deadline" in c["failure"] and "falls back" in c["fallback"] and c["dashboards"] == ["mcache_client", "dragonfly"] and not c["noise"], c
    c = log_tools.classify('Error while making request to AB_SERVICE error="AB service returned non-2xx status: 400"', k)
    assert c["dependency"].startswith("AB") and c["failure"] == "upstream answered HTTP 400", c
    assert log_tools.classify("Missing credentials - client-id empty", k)["noise"]
    c = log_tools.classify('ProductBrand cache MultiGet error — falling through to Scylla error="PB MGet failed for 4 keys: context deadline exceeded"', k)
    assert c["dependency"].startswith("mCache") and c["fallback"] == "request still served — falls back to Scylla (slower, extra load there)", c
    assert log_tools._phrases('Error on userproductsupplier cache retrieval, continuing with db retrieval error="x"')[0] == "continuing with db retrieval"
    tries = log_tools._kql_tries({"suggested_kql": '"Error while making request to AB_SERVICE error" AND "AB service returned non-" AND "xx status"', "sample": "Error while making request to AB_SERVICE error=\"AB service returned non-2xx status: 400\""})
    assert tries[1] == '"Error while making request to AB_SERVICE error" AND "xx status"' and tries[2] == '"Error while making request to AB_SERVICE error"', tries
    u = "http://k/app/discover#/?_a=%28query%3A%28language%3Akuery%2Cquery%3A%27namespace%3A+%22prd-offer-platform%22+AND+%28%28log_level%3A+%2A+AND+log_level%3A+%22ERROR%22%29+OR+%28NOT+log_level%3A+%2A+AND+%22Error%22%29%29%27%29%29&_g=x"
    assert log_tools._kibana_label(u) == "ERROR logs (Kibana)"
    u = "http://k/app/discover#/?_a=%28query%3A%28language%3Akuery%2Cquery%3A%27namespace%3A+%22prd-offer-platform%22+AND+%28%22Error+while+making+request+to+AB_SERVICE+error%22%29%27%29%29&_g=x"
    assert log_tools._kibana_label(u) == "logs: Error while making request to AB_SERVICE…", log_tools._kibana_label(u)
    assert log_tools._kibana_label("garbage") == "logs (Kibana)"
    assert log_tools._trend(1200, 1100)[0] == "steady" and log_tools._trend(500, 0)[0] == "new" and log_tools._trend(3000, 1000)[0] == "up" and log_tools._trend(None, 5)[0] == ""


class _FakeSessions:
    calls: list = []
    today = datetime.now(offers_tools.IST).strftime("%Y-%m-%d")

    def __init__(self, names):
        self.tools = {"ucl": {"smaran_search", "elasticsearch_search_logs"}}

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def call(self, server, tool, args):
        _FakeSessions.calls.append((tool, args))
        if tool == "elasticsearch_summarize_log_patterns":
            return {"total_hits": 134199, "sampled": 500, "distinct_patterns": 3, "kibana_url": "http://kib/all", "patterns": [
                {"share_pct": 5.4, "pattern": "Error on userproductsupplier cache retrieval, continuing with db retrieval error=<x>",
                 "sample": 'Error on userproductsupplier cache retrieval, continuing with db retrieval error="error getting from mcache of size 1, sample keys: [op:uspmap-1], error: context deadline exceeded"',
                 "suggested_kql": '"Error on userproductsupplier cache retrieval, continuing with db retrieval error"'},
                {"share_pct": 4.6, "pattern": "Error while making request to AB_SERVICE error=<x>",
                 "sample": 'Error while making request to AB_SERVICE error="AB service returned non-2xx status: 400"',
                 "suggested_kql": '"Error while making request to AB_SERVICE error" AND "AB service returned non-"'},
                {"share_pct": 3.0, "pattern": "Missing credentials - client-id empty", "sample": "Missing credentials - client-id empty", "suggested_kql": '"Missing credentials"'},
                {"share_pct": 1.0, "pattern": "something else", "sample": "something else", "suggested_kql": '"something else"'}]}
        if tool == "elasticsearch_search_logs":
            kql = args["kql_query"]
            if "returned non-" in kql:
                return {"returned": 0, "total_hits": 0, "logs": [], "kibana_url": "http://kib/none"}
            url = "http://kib/p?_a=%28query%3A%28query%3A%27namespace%3A+%22prd-offer-platform%22+AND+%28" + quote_plus(kql) + "%29%27%29%29"
            msg = ('Error on userproductsupplier cache retrieval, continuing with db retrieval error="error getting from mcache of size 1, sample keys: [op:uspmap-7], error: context deadline exceeded"'
                   if "cache" in kql else 'Error while making request to AB_SERVICE error="AB service returned non-2xx status: 400"' if "AB_SERVICE" in kql else "Missing credentials - client-id empty")
            return {"returned": 1, "total_hits": 10000, "kibana_url": url, "logs": [{"timestamp": "03 Dec 2026, 12:30:00 IST", "message": msg, "context": {"pod_name": "prd-offer-platform-primary-1", "trace_id": "t1"}}]}
        if tool == "elasticsearch_count_logs":
            return {"total_hits": 1200 if args["start"].startswith(_FakeSessions.today) else 1100}
        if tool == "smaran_search":
            if args["query"] == "continuing with db retrieval":
                return {"hits": [{"file": "offer-platform-go/docs/review.md", "line": 3, "content": "continuing with db retrieval"},
                                 {"file": "offer-platform-go/internal/domain/retrieval_handler.go", "line": 110, "content": '\t\tlog.Error().Msgf("Error on %s cache retrieval, continuing with db retrieval", h.retrievalName)'}]}
            return {"hits": []}
        return {"error": "unexpected " + tool}


def test_kibana_errors_reads_and_explains():
    real = log_tools._Sessions
    log_tools._Sessions = _FakeSessions
    try:
        r = asyncio.run(log_tools.kibana_errors(None, deployable="offer-platform", minutes=15, top=3))
    finally:
        log_tools._Sessions = real
    assert r["service"] == "offer-platform" and r["repo"] == "offer-platform-go" and r["total_lines"] == 134199, r.keys()
    e0, e1, e2 = r["errors"]
    assert e0["what"].startswith("5.4% of ERROR lines · mCache") and "falls back to the DB" in e0["what"] and "steady vs yesterday (1.2k vs 1.1k)" in e0["what"], e0["what"]
    assert e0["source"]["ref"] == "offer-platform-go/internal/domain/retrieval_handler.go:110" and e0["trend"] == "steady" and e0["pods"] == ["prd-offer-platform-primary-1"] and e0["trace_ids"] == ["t1"]
    assert e0["kibana"].startswith("<http://kib/p?") and e0["kibana"].endswith("|logs: Error on userproductsupplier cache retri…>"), e0["kibana"]
    assert len(e0["dashboards"]) == 2 and "mcache-client-dashboard" in e0["dashboards"][0] and "|mcache client" in e0["dashboards"][0].lower() and "dragonfly" in e0["dashboards"][1].lower(), e0["dashboards"]
    assert e1["kql"] == '"Error while making request to AB_SERVICE error"' and e1["failure"] == "upstream answered HTTP 400" and e1["dependency"].startswith("AB"), (e1["kql"], e1["failure"])
    assert e2["noise"] and "known noise" in e2["what"] and e2["source"] is None, e2["what"]
    assert r["other_patterns"][0]["pattern"] == "something else" and r["kibana"] == "<http://kib/all|ERROR logs, 15 min>"
    assert "what" in r["read"]


def test_kibana_logs_lines_and_link():
    real = log_tools._Sessions
    log_tools._Sessions = _FakeSessions
    try:
        r = asyncio.run(log_tools.kibana_logs(None, deployable="prd-offer-platform-go-http", query='"continuing with db retrieval"', minutes=10, max_logs=2))
    finally:
        log_tools._Sessions = real
    assert r["service"] == "offer-platform-go-http" and r["returned"] == 1 and r["lines"][0]["pod"] == "prd-offer-platform-primary-1" and r["lines"][0]["trace_id"] == "t1"
    assert r["kibana"].endswith("|logs: continuing with db retrieval>"), r["kibana"]
    assert "trace_id" in r["pivot"]


def test_graphs_footer_labels_kibana_by_query():
    u = "http://kibana-prd-observability.prd.meesho.int/app/discover#/?_a=%28query%3A%28language%3Akuery%2Cquery%3A%27namespace%3A+%22prd-offer-platform%22+AND+%28%22Error+while+making+request+to+AB_SERVICE+error%22%29%27%29%29&_g=x"
    out = offers_tools.graphs_footer([{"deployable": "offer-platform", "minutes": "15"}], [u])
    assert "|logs: Error while making request to AB_SERVICE…>" in out, out


# ---------------------------------------------------------------- event_tools (audit trail, remap failures, snapshot), offline
import event_tools

_AUDIT_MSGS = [
    {"ts": "1796296300.000000", "text": "<!subteam^S07RQRFRW02> *`Admin Panel` :* *New event created*\n*Event:* *Jan-Feb-Mar: 16 Days* (ID *1020*)\n*Runs:* 01 Jan 2027, 12:00 AM → 05 Apr 2027, 11:59 PM (95 days)\n*Status:* Upcoming\n\n*By:* amar.g · 03 Dec 2026, 4:41 PM\n*View event:* <https://admin.meeshosupply.com/admin-platform-hub/promotions/events/1020>"},
    {"ts": "1796296400.000000", "text": "<!subteam^S07RQRFRW02> *`Admin Panel` :* *New program added*\n*Program:* *BASE* (ID *100050*)\n*Event:* *Jan-Feb-Mar: 16 Days* (ID *1020*)\n*Name:* Amar\n*Runs:* 03 Jan 2027, 12:00 AM → 04 Jan 2027, 11:59 PM (2 days)\n*Cohorts:* All suppliers\n*Status:* Upcoming\n\n*By:* amar.g · 03 Dec 2026, 4:43 PM"},
    {"ts": "1796296900.000000", "text": "*`Admin Panel` :* *New event created*\n*Event:* *Other sale* (ID *1021*)\n*By:* someone · 03 Dec 2026, 4:50 PM"},
    {"ts": "1796297400.000000", "text": "<@U08US8BCLA2|Priyanshu Gupta> :large_yellow_circle: Now watching sale 1020\nSale: Jan-Feb-Mar: 16 Days (1020)\nFound: 3 Dec 5:00 pm"},
    {"ts": "1796299800.000000", "text": "<!subteam^S07RQRFRW02> *`Admin Panel` :* *Program disabled*\n*Program:* *BASE* (ID *100050*)\n*Event:* *Jan-Feb-Mar: 16 Days* (ID *1020*)\n*Reason:* qweasewserdse resreded tfdtrcd\n*Was:* Upcoming · last slot ends 03 Jan 2027, 11:59 PM\n*Also switched off (1):* FLASH 100051\n_This can't be undone._\n\n*By:* om.maind · 03 Dec 2026, 5:40 PM"},
    {"ts": "1796300700.000000", "text": "<!subteam^S07RQRFRW02> *`Admin Panel` :* *Event disabled*\n*Event:* *Jan-Feb-Mar: 16 Days* (ID *1020*)\n*Reason:* wefewf edfwer werewrwe\n*Was:* Upcoming · 01 Jan 2027, 12:00 AM → 05 Apr 2027, 11:59 PM\n*Programs switched off (0):* none\n_This can't be undone._\n\n*By:* om.maind · 03 Dec 2026, 5:55 PM"},
]


def test_audit_parsing():
    p = event_tools.parse_audit_message(_AUDIT_MSGS[1]["text"])
    assert p["kind"] == "New program added" and p["event_id"] == "1020" and p["program"] == "BASE" and p["program_id"] == "100050" and p["by"] == "amar.g", p
    p = event_tools.parse_audit_message(_AUDIT_MSGS[5]["text"])
    assert p["kind"] == "Event disabled" and p["by"] == "om.maind" and p["reason"].startswith("wefewf") and "Was: Upcoming" in p["detail"], p
    assert event_tools.parse_audit_message(_AUDIT_MSGS[3]["text"])["kind"] == "watcher: now watching"
    assert event_tools.mentions_event(_AUDIT_MSGS[3]["text"], "1020") and not event_tools.mentions_event(_AUDIT_MSGS[2]["text"], "1020")
    assert not event_tools.mentions_event("event 10200 something", "1020")


def test_event_audit_timeline():
    real = event_tools._bot_history
    async def fake(cid, oldest, max_pages=5):
        assert cid == "C03TM2RD6JC"
        return list(reversed(_AUDIT_MSGS))          # Slack returns newest first
    event_tools._bot_history = fake
    try:
        r = asyncio.run(event_tools.event_audit(None, "1020", 7))
    finally:
        event_tools._bot_history = real
    assert r["source"] == "bot" and r["count"] == 5 and [x["kind"] for x in r["timeline"]][0] == "New event created", r["timeline"]
    assert r["disabled"] and r["disabled_by"] == "om.maind" and r["created_by"] == "amar.g" and r["event"] == "Jan-Feb-Mar: 16 Days"
    assert "EVENT DISABLED" in r["summary"] and "by om.maind" in r["summary"] and "program BASE 100050 DISABLED" in r["summary"] and "created 2026-12-03 16:41 IST by amar.g" in r["summary"], r["summary"]
    assert r["timeline"][-1]["permalink"].endswith("/archives/C03TM2RD6JC/p1796300700000000")


class _FakeProm:
    def __init__(self, names): self.tools = {"ucl": set()}
    async def __aenter__(self): return self
    async def __aexit__(self, *a): return False
    async def call(self, server, tool, args):
        q = args["query"]
        if tool == "prometheus_fetch_raw":
            assert 'event_id="1020"' in q and args["step"] in (60, 300, 600), args
            return {"series_count": 1, "step": args["step"], "data": "\n### series\n| Timestamp | Value |\n|---|---|\n| 2026-12-03T17:55:00+05:30 | 0.0000 |\n| 2026-12-03T18:00:00+05:30 | 0.0000 |\n| 2026-12-03T18:05:00+05:30 | 0.3208 |\n| 2026-12-03T18:10:00+05:30 | 0.6756 |\n| 2026-12-03T19:00:00+05:30 | 2.3600 |"}
        if "increase(" in q:
            return {"org": "meesho", "explore_url": "https://grafana-prd.meeshogcp.in/explore?x", "series_count": 3, "step": 60,
                    "summary": "- **series{event_id=\"1020\", outcome=\"event_not_found_in_cache\"}**: 1 points, min=5135.0000, max=5135.0000, avg=5135.0000\n"
                               "- **series{event_id=\"1020\", outcome=\"event_disabled\"}**: 1 points, min=0.0000, max=0.0000, avg=0.0000\n"
                               "- **series{event_id=\"1016\", outcome=\"success\"}**: 1 points, min=88000.0000, max=88000.0000, avg=88000.0000\n"
                               "- **series{event_id=\"419\", outcome=\"event_not_found_in_cache\"}**: 1 points, min=0.0000, max=0.0000, avg=0.0000\n"
                               "- **series{event_id=\"469\", outcome=\"event_not_found_in_cache\"}**: 1 points, min=9.0000, max=9.0000, avg=9.0000\n"
                               "- **series{outcome=\"no_modified_slots_found\"}**: 1 points, min=68831449.0000, max=68831449.0000, avg=68831449.0000\n"
                               "- **series{outcome=\"program_not_found_in_event\"}**: 1 points, min=1001.0000, max=1001.0000, avg=1001.0000"}
        return {"org": "meesho", "series_count": 2, "step": 60,
                "summary": "- **series{event_id=\"1020\"}**: 30 points, min=0.0000, max=1.2000, avg=0.8000\n- **series{event_id=\"419\"}**: 30 points, min=0.0000, max=0.0000, avg=0.0000"}


def test_remap_failures_by_event():
    real = log_tools._Sessions
    log_tools._Sessions = _FakeProm
    try:
        r = asyncio.run(event_tools.remap_failures(None, "offer-platform", 30))
    finally:
        log_tools._Sessions = real
    f = r["failing_events"]
    assert len(f) == 1 and f[0]["event_id"] == "1020" and f[0]["fatal"] == 5135 and f[0]["rate_avg_per_s"] == 0.8 and f[0]["rate_peak_per_s"] == 1.2, f
    assert f[0]["outcomes"] == {"event_not_found_in_cache": 5135.0} and r["disabled_but_referenced"] == [], f[0]
    assert f[0]["first_failure_ist"] == "2026-12-03 18:05 IST" and f[0]["rate_now_per_s"] == 2.36, f[0]
    assert r["all_events_seen"] == ["1016", "1020", "469"] and r["explore_url"].startswith("https://grafana") and 'kubernetes_namespace="prd-offer-platform"' in r["query"]
    assert r["minor_failures"] == [{"event_id": "469", "fatal": 9.0}] and r["other_outcomes"]["program_not_found_in_event"] == 1001.0 and "no_modified_slots_found" in r["outcomes_meaning"], r
    assert "event_disabled" in r["outcomes_meaning"] and "1560" in r["outcomes_meaning"]["event_disabled"]


class _FakeOffers:
    async def call(self, tool, **kw):
        if tool == "events" and kw.get("mode") == "byid":
            return {"legacy": {"id": 1020, "name": "Jan-Feb-Mar: 16 Days", "is_valid": True, "start_time": 1798741800000, "end_time": 1806985799000, "programs": []}, "cached": {"id": 1020}}
        if tool == "events":
            return {"events": [{"id": 1016, "name": "FSMS"}, {"id": 1011}]}
        if tool == "zk_config":
            return {"event.dateRemapping.enabled": "true"}
        raise AssertionError(tool)


def test_event_snapshot_verdict():
    real_a, real_r = event_tools.event_audit, event_tools.remap_failures
    async def fake_audit(client, eid, days=7):
        return {"disabled": True, "disabled_at_ist": "2026-12-03 17:55 IST", "disabled_by": "om.maind", "summary": "created … · EVENT DISABLED 2026-12-03 17:55 IST by om.maind"}
    async def fake_remap(client, deployable="offer-platform", minutes=30, from_ist="", to_ist=""):
        if deployable == "offer-platform":
            return {"deployable": deployable, "window_ist": "2026-12-03 18:40 IST → 2026-12-03 19:00 IST", "failing_events": [{"event_id": "1020", "fatal": 5135, "first_failure_ist": "2026-12-03 17:58 IST", "rate_peak_per_s": 1.2}], "disabled_but_referenced": []}
        return {"deployable": deployable, "failing_events": [], "disabled_but_referenced": []}
    event_tools.event_audit, event_tools.remap_failures = fake_audit, fake_remap
    try:
        r = asyncio.run(event_tools.event_snapshot(_FakeOffers(), "1020", 60))
    finally:
        event_tools.event_audit, event_tools.remap_failures = real_a, real_r
    assert r["state"] == "UNRESOLVABLE_REFERENCED", r["verdict"]
    v = r["verdict"]
    assert "5135 event_not_found_in_cache" in v and "since 2026-12-03 17:58 IST" in v and "peak 1.2/s" in v and "DISABLED 2026-12-03 17:55 IST by om.maind" in v and "gRPC Internal" in v, v
    # after the fix: the event is disabled and still referenced, remaps are skipped → DISABLED_REFERENCED, no caller impact
    async def skip_remap(client, deployable="offer-platform", minutes=30, from_ist="", to_ist=""):
        return {"deployable": deployable, "window_ist": "last 60 min", "failing_events": [], "disabled_but_referenced": ([{"event_id": "1020", "skipped_disabled": 3855}] if deployable == "offer-platform" else [])}
    event_tools.event_audit, event_tools.remap_failures = fake_audit, skip_remap
    try:
        r2 = asyncio.run(event_tools.event_snapshot(_FakeOffers(), "1020", 60))
    finally:
        event_tools.event_audit, event_tools.remap_failures = real_a, real_r
    assert r2["state"] == "DISABLED_REFERENCED" and "3855 remaps" in r2["verdict"] and "no caller impact" in r2["verdict"] and "by om.maind" in r2["verdict"], r2["verdict"]
    assert r["offer_platform_view"]["present_in_offer_platform"] and r["offer_platform_view"]["in_active_events"] is False and r["remap_failures"][0]["deployable"] == "offer-platform"
    # resolvable case: no failures, no disable, in active list with programs
    async def ok_audit(client, eid, days=7): return {"disabled": False, "summary": "no admin-panel changes"}
    async def ok_remap(client, deployable="offer-platform", minutes=30, from_ist="", to_ist=""): return {"deployable": deployable, "failing_events": [], "disabled_but_referenced": []}
    class _Ok(_FakeOffers):
        async def call(self, tool, **kw):
            if tool == "events" and kw.get("mode") == "byid":
                return {"legacy": {"id": 1016, "is_valid": True, "programs": [{"program_id": 1, "type": "BASE"}]}}
            if tool == "events":
                return {"events": [{"id": 1016}]}
            return {}
    event_tools.event_audit, event_tools.remap_failures = ok_audit, ok_remap
    try:
        r = asyncio.run(event_tools.event_snapshot(_Ok(), "1016", 60))
    finally:
        event_tools.event_audit, event_tools.remap_failures = real_a, real_r
    assert r["state"] == "RESOLVABLE", r["verdict"]
    class _Empty(_FakeOffers):
        async def call(self, tool, **kw):
            if tool == "events" and kw.get("mode") == "byid":
                return {"url": "http://x/debug/code/events/1020", "params": None, "data": {}}
            if tool == "events":
                return {"events": [{"id": 1016}]}
            return {}
    event_tools.event_audit, event_tools.remap_failures = ok_audit, ok_remap
    try:
        r = asyncio.run(event_tools.event_snapshot(_Empty(), "1020", 60))
    finally:
        event_tools.event_audit, event_tools.remap_failures = real_a, real_r
    assert r["state"] == "UNKNOWN" and not r["offer_platform_view"]["present_in_offer_platform"], r["verdict"]


class _FakeRedeem:
    def __init__(self, names): self.tools = {"ucl": set()}
    async def __aenter__(self): return self
    async def __aexit__(self, *a): return False
    async def call(self, server, tool, args):
        if tool == "prometheus_fetch_raw":
            return {"data": "| Timestamp | Value |\n|---|---|\n| 2026-11-30T20:00:00+05:30 | 0.0000 |\n| 2026-11-30T23:00:00+05:30 | 1.2000 |\n| 2026-12-01T00:10:00+05:30 | 0.0000 |", "explore_url": "https://grafana-prd.meeshogcp.in/explore?x"}
        return {"summary": "- **series{exported_type=\"573\"}**: 1 points, min=400.0000, max=400.0000, avg=400.0000\n- **series{exported_type=\"fod\"}**: 1 points, min=900.0000, max=900.0000, avg=900.0000"}


def test_event_serving_redemptions():
    real = log_tools._Sessions
    log_tools._Sessions = _FakeRedeem
    try:
        r = asyncio.run(event_tools.event_serving(None, "573", from_ist="2026-11-30 20:00", to_ist="2026-12-01 03:00"))
    finally:
        log_tools._Sessions = real
    assert r["redeeming"] and r["first_redemption_ist"] == "2026-11-30 23:00 IST" and r["last_redemption_ist"] == "2026-11-30 23:00 IST" and r["peak_per_s"] == 1.2, r
    assert r["events_redeeming_in_window"] == ["573", "fod"] and 'exported_type="573"' in r["query"]


def test_wdrp_rule_matches_supplier_optin_go():
    # 26 Nov 2026 SID 5146081: base sale WDRP 0 %, Meesho 15 %: 500gm Meesho 150→127 vs WDRP 140; 1Kg 250→212 vs WDRP 240
    prices = {"p500": {"brp": 140, "prp": 150}, "p1k": {"brp": 240, "prp": 250}, "ok": {"brp": 80, "prp": 150}}
    disc = {"p500": {"brp": 0, "prp": 15}, "p1k": {"brp": 0, "prp": 15}, "ok": {"brp": 0, "prp": 15}, "nodisc": {"brp": 5, "prp": 0}}
    rows = {r["product_id"]: r for r in offers_tools.wdrp_rule({**prices, "nodisc": {"brp": 10, "prp": 20}}, disc)}
    assert rows["p500"]["result"] == "FAIL" and rows["p500"]["wdrp_after"] == 140 and rows["p500"]["meesho_after"] == 127 and "must be less than Meesho price after discount (127.00)" in rows["p500"]["why"], rows["p500"]
    assert rows["p1k"]["result"] == "FAIL" and rows["p1k"]["fix"].startswith("raise the WDRP discount to ≥ 12%"), rows["p1k"]
    assert rows["ok"]["result"] == "PASS" and rows["nodisc"]["result"] == "SKIPPED"
    assert offers_tools._floor_disc(100, 7) == 93          # multiply before dividing: 100*(93)/100 = 93, not 92


def test_slack_images_download_and_notes():
    import base64 as _b64
    real = main._fetch_slack_file
    async def fake(url, token):
        if "login" in url:
            return 200, "text/html; charset=utf-8", b"<!DOCTYPE html><html>login</html>"
        return 200, "image/png", b"\x89PNG\r\n\x1a\nfakebytes"
    main._fetch_slack_file = fake
    try:
        files = [{"id": "F1", "name": "panel.png", "mimetype": "image/png", "size": 1200, "url_private_download": "https://files.slack.com/ok/panel.png"},
                 {"id": "F1", "name": "dup.png", "mimetype": "image/png", "size": 1200, "url_private_download": "https://files.slack.com/ok/dup.png"},
                 {"id": "F2", "name": "video.mp4", "mimetype": "video/mp4", "size": 5, "url_private_download": "https://files.slack.com/ok/v.mp4"},
                 {"id": "F3", "name": "huge.jpg", "mimetype": "image/jpeg", "size": 9 * 1024 * 1024, "url_private_download": "https://files.slack.com/ok/huge.jpg"},
                 {"id": "F4", "name": "noscope.png", "mimetype": "image/png", "size": 1000, "url_private_download": "https://files.slack.com/login/x.png"}]
        images, note = asyncio.run(main._slack_images(files, "xoxb-test"))
    finally:
        main._fetch_slack_file = real
    assert len(images) == 1 and images[0]["name"] == "panel.png" and images[0]["media_type"] == "image/png" and _b64.b64decode(images[0]["data"]).startswith(b"\x89PNG"), images
    assert "huge.jpg skipped" in note and "files:read" in note and "noscope.png" in note, note
    blocks = main._prompt_blocks("q", images)
    assert blocks[0] == {"type": "text", "text": "q"} and blocks[1]["type"] == "image" and blocks[1]["source"]["media_type"] == "image/png"


def test_checks_footer_goes_to_details():
    card, details = main._split_details("*pid 1 — LIVE* — slot now\n• fact [observed]\n*Why:* x [inferred, High]\n*Do:* nothing\n*Checks:* pom_snapshot(1,1) → 1 offer · kibana_errors → 0 fatal\n*Evidence:* <http://x|POM>")
    assert "*Checks:*" not in card and details.strip().startswith("*Checks:*") and card.splitlines()[-1].startswith("*Evidence:*"), (card, details)


def test_shadow_kind_routing():
    main.BOT_USER_ID = "UBOT"
    q = {"channel": main.SHADOW_FROM, "ts": "1796300000.000100", "user": "U1", "text": "SID 123 supplier cannot opt in, error on panel"}
    assert main._shadow_kind(q) == "question"
    assert main._shadow_kind({**q, "text": "ok"}) == ""                                   # too short, no files
    assert main._shadow_kind({**q, "text": "", "files": [{"id": "F1", "mimetype": "image/png"}], "subtype": "file_share"}) == "question"
    assert main._shadow_kind({**q, "bot_id": "B1"}) == "" and main._shadow_kind({**q, "user": "UBOT"}) == ""
    assert main._shadow_kind({**q, "subtype": "channel_join"}) == "" and main._shadow_kind({**q, "channel": "C_OTHER"}) == ""
    main._shadow["1796300000.000100"] = {"shadow_ts": "1796300050.000000", "to": main.SHADOW_TO}
    r = {"channel": main.SHADOW_FROM, "ts": "1796300300.000000", "thread_ts": "1796300000.000100", "user": "U2", "text": "checked, this is by design"}
    assert main._shadow_kind(r) == "reply"
    assert main._shadow_kind({**r, "thread_ts": "1796299999.000000"}) == ""              # thread we never mirrored
    assert main._quote("a\nb") == "> a\n> b" and main._quote("") == "> (no text)"


def test_source_channel_is_read_only():
    assert main._read_only_channel(main.SHADOW_FROM) and not main._read_only_channel(main.SHADOW_TO) and not main._read_only_channel("D123")


def test_audience_detection_and_prompt_line():
    assert main._audience("C08G1QDEBBL", "is the JFM tool open till 10th?") == "ops"          # #offers-ops → ops
    assert main._audience("C092556N1MF", "anything") == "tech"                                   # tech-only channel
    assert main._audience("C032Q9TMH2A", "offer-platform 5xx spike, gRPC Internal on FetchUserOffersV3 — rca?") == "tech"
    assert main._audience("C032Q9TMH2A", "Seller SID 1226671 says only 1 catalog is eligible in the winter sale opt-in") == "ops"
    assert main._audience("C032Q9TMH2A", "What was the user impact of yesterday's failure and is it fixed? for the PRD") == "product"
    assert main._audience("C032Q9TMH2A", "[product] why did offers of event 1020 fail") == "product"   # explicit tag wins
    assert main._audience("C032Q9TMH2A", "answer for KAM: why is supplier 4211430 getting a price error") == "ops"
    assert main._audience("", "hello") == main.AUDIENCE_DEFAULT
    line = main._audience_line("ops")
    assert line.startswith("AUDIENCE: ops") and "escalation ladder" in line and "No service names" in line
    assert main._audience_line("nope") == ""


def test_declared_headers_and_gated_services():
    os.environ["OPTIN_API_HEADERS"] = '{"client-id": "x", "client-token": "y"}'
    os.environ["OFFERS_API_HEADERS"] = '{"client-id": "x", "client-token": "y"}'
    try:
        c = offers_tools.DeclaredClient("optin_api")
        p = c._params("sup_optin", {"optin_id": "77", "supplier_id": "1226671"})
        assert c._route("sup_optin", p) == ("/v2/supplier/optin/77", {})
        assert c._headers("sup_optin", p) == {"entity-type": "SUPPLIER", "supplier-id": "1226671"}   # per-call identity headers
        assert list(c.headers) == ["client-id", "client-token"]                                     # the service key from env
        p = c._params("excel_status", {"optin_id": "77", "supplier_id": "5"})
        assert c._route("excel_status", p) == ("/v1/excel/upload/status", {"opt_in_id": "77", "type": "VIEW"})
        o = offers_tools.DeclaredClient("offers_api")
        p = o._params("panel_product_supplier", {"product_id": "495288648", "supplier_id": "1226671"})
        assert o._route("panel_product_supplier", p)[0] == "/admin/debug/panel/product-supplier/495288648/1226671"
        assert o._headers("panel_product_supplier", p) == {}
        assert "offers_api" not in offers_tools.gated_services() and "optin_api" not in offers_tools.gated_services()
    finally:
        os.environ.pop("OPTIN_API_HEADERS"); os.environ.pop("OFFERS_API_HEADERS")
    gated = offers_tools.gated_services()
    assert gated.get("offers_api") == "OFFERS_API_HEADERS" and gated.get("optin_api") == "OPTIN_API_HEADERS"
    assert "mcp__optin_api__* (needs OPTIN_API_HEADERS)" in main._env_line() and "never guess the fact" in main._env_line()
    # every declared route is a GET template with only declared params in it
    doc = offers_tools.load_endpoints()
    for svc in ("offers_api", "optin_api"):
        for name, spec in doc["services"][svc]["tools"].items():
            paths = spec["path"].values() if isinstance(spec.get("path"), dict) else [spec["path"]]
            for t in paths:
                if t is None: continue
                import re as _re
                for var in _re.findall(r"{(\w+)}", t):
                    assert var in (spec.get("params") or {}) or var in (spec.get("derive") or {}), f"{svc}.{name}: {var}"
            for hname, pname in (spec.get("headers") or {}).items():
                assert pname in spec["params"], f"{svc}.{name}: header {hname} <- unknown param {pname}"


def test_audience_scrub_and_spend_limit_guard():
    t = ("*SID 1 — by design*\n• Opt-in type not readable on this bot (needs OFFERS\\_API\\_HEADERS to confirm) [observed]\n"
         "*Do:* L0 — nothing\n---DETAILS---\n• type: needs OFFERS_API_HEADERS on the bot")
    out = main._scrub_for_audience(t, "ops")
    card, details = out.split("---DETAILS---")
    assert "HEADERS" not in card and "to be confirmed by the opt-in owner" in card and "needs OFFERS_API_HEADERS" in details
    assert main._scrub_for_audience(t, "tech") == t                                       # engineers see the env name
    assert main._scrub_for_audience("*x*\n• set `OPTIN_API_HEADERS` first", "product") == "*x*\n• (to be confirmed by the opt-in owner / category ops)"
    assert main._API_ERR_RX.search("You've hit your org's monthly spend limit · run /usage-credits to ask your admin")
    assert main._API_ERR_RX.search("API Error: Connection closed mid-response") and not main._API_ERR_RX.search("*offer-platform UP* — 78k rps")


def test_persona_questions_are_wellformed():
    import json as _json
    qs = _json.load(open(os.path.join(os.path.dirname(__file__), "corpus", "personas.json")))
    assert {q["audience"] for q in qs} == {"tech", "product", "ops"}
    for q in qs:
        assert q["gt"]["human_answer"] and any("Do:" in m for m in q["must"])
        if q["audience"] in ("ops", "product"):
            assert q.get("card_must_not"), q["id"]                                            # no internals in their card


if __name__ == "__main__":
    fails = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn(); print("ok  ", name)
            except AssertionError as e:
                fails += 1; print("FAIL", name, "-", str(e)[:300])
    sys.exit(1 if fails else 0)
