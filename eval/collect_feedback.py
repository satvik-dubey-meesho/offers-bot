"""
Collect human feedback on the bot's Slack answers: 👍 / 👎 reactions on each card the bot posted (the bot adds both so a
click is one tap), the question it answered, who voted, and any human reply in the thread — one JSON line per answer,
newest first, plus a summary. Reads with the bot's own token in the channels it is a member of.

  set -a; . ./.env; set +a
  .venv/bin/python eval/collect_feedback.py --days 7 [--channels offers-test,offers-product-tech] [--out eval/out/feedback.jsonl]
"""
import argparse, asyncio, json, os, sys, time
from datetime import datetime, timezone, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("SLACK_BOT_TOKEN", "x"); os.environ.setdefault("SLACK_APP_TOKEN", "x")
import offers_tools  # noqa: E402

IST = timezone(timedelta(hours=5, minutes=30))
BOT_USER = os.environ.get("OFFERS_BOT_USER_ID", "U09KYSUBJLW")


async def _get(s, method, **params):
    async with s.get(f"https://slack.com/api/{method}", params=params, headers={"Authorization": f"Bearer {os.environ['SLACK_BOT_TOKEN']}"}) as r:
        return await r.json(content_type=None)


async def collect(days: int, channels: list[str]) -> list[dict]:
    import aiohttp
    d = offers_tools.load_dashboards()
    chans = (d.get("slack") or {}).get("channels") or {}
    oldest = time.time() - days * 86400
    rows = []
    connector = aiohttp.TCPConnector(resolver=aiohttp.ThreadedResolver())
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30), connector=connector) as s:
        for name in channels:
            cid = (chans.get(name) or {}).get("id") or name
            hist = await _get(s, "conversations.history", channel=cid, oldest=f"{oldest:.6f}", limit="200")
            if not hist.get("ok"):
                print(f"#{name}: {hist.get('error')}", file=sys.stderr); continue
            # a question is a parent with replies; the bot's card is its first reply from the bot that is not the ack line
            for parent in hist.get("messages", []):
                if parent.get("user") == BOT_USER or not parent.get("reply_count"):
                    continue
                th = await _get(s, "conversations.replies", channel=cid, ts=parent["ts"], limit="50")
                if not th.get("ok"):
                    continue
                msgs = th.get("messages", [])[1:]
                cards = [m for m in msgs if (m.get("user") == BOT_USER or m.get("bot_id")) and not (m.get("text") or "").startswith((":white_check_mark:", ":arrows_counterclockwise:", ":hourglass:"))
                         and not (m.get("text") or "").startswith("*Details*")]
                if not cards:
                    continue
                card = cards[0]
                votes = {r["name"]: [u for u in r.get("users", []) if u != BOT_USER] for r in card.get("reactions", [])}
                human_replies = [{"user": m.get("user"), "text": (m.get("text") or "")[:300], "ts": m.get("ts")}
                                 for m in msgs if m.get("user") and m.get("user") != BOT_USER and float(m["ts"]) > float(card["ts"])]
                rows.append({"channel": f"#{name}", "asked_ist": datetime.fromtimestamp(float(parent["ts"]), IST).strftime("%Y-%m-%d %H:%M"),
                             "asked_by": parent.get("user"), "question": (parent.get("text") or "")[:300], "card_ts": card["ts"],
                             "verdict": (card.get("text") or "").splitlines()[0][:200], "up": len(votes.get("+1", [])), "down": len(votes.get("-1", [])),
                             "voters": sorted(set(votes.get("+1", []) + votes.get("-1", []))), "human_replies": human_replies,
                             "permalink": f"https://meesho.slack.com/archives/{cid}/p{parent['ts'].replace('.', '')}"})
    return sorted(rows, key=lambda r: r["asked_ist"], reverse=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--channels", default="offers-test")
    ap.add_argument("--out", default=os.path.join(ROOT, "eval", "out", "feedback.jsonl"))
    a = ap.parse_args()
    rows = asyncio.run(collect(a.days, [c.strip().lstrip("#") for c in a.channels.split(",") if c.strip()]))
    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    with open(a.out, "w") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    up = sum(r["up"] for r in rows); down = sum(r["down"] for r in rows); replied = sum(1 for r in rows if r["human_replies"])
    print(f"{len(rows)} answers in {a.days} d · 👍 {up} · 👎 {down} · {replied} with a human reply → {a.out}")
    for r in rows[:15]:
        print(f"  {r['asked_ist']} {r['channel']} 👍{r['up']} 👎{r['down']}  {r['verdict'][:90]}")
