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


if __name__ == "__main__":
    fails = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn(); print("ok  ", name)
            except AssertionError as e:
                fails += 1; print("FAIL", name, "-", str(e)[:300])
    sys.exit(1 if fails else 0)
