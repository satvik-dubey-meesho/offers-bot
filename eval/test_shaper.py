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


if __name__ == "__main__":
    fails = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn(); print("ok  ", name)
            except AssertionError as e:
                fails += 1; print("FAIL", name, "-", str(e)[:300])
    sys.exit(1 if fails else 0)
