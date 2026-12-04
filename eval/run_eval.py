"""
Offline eval runner: asks the bot's answer() a list of questions and writes each answer + cost to eval/out/<ts>/.
Each question carries `env` (default prd); questions tagged `"env": "stg"` run in a worker whose debug tools point at
staging (OFFERS_DEBUG_BASE_URL / OPTIN_DEBUG_BASE_URL), the rest at prd. UCL/metrics tools read whatever they read.
Exit code 1 when any check flags.

  set -a; . ./.env; set +a
  .venv/bin/python eval/run_eval.py [--only q1,q3] [--parallel 2]
"""
import argparse, asyncio, json, os, re, subprocess, sys, time
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("SLACK_BOT_TOKEN", "x"); os.environ.setdefault("SLACK_APP_TOKEN", "x")
import main  # noqa: E402

QUESTIONS_FILE = os.environ.get("OFFERS_EVAL_QUESTIONS", os.path.join(ROOT, "eval", "questions.json"))
QUESTIONS = json.load(open(QUESTIONS_FILE))


async def run_one(q, out_dir, sem):
    async with sem:
        t0 = time.time()
        trace: list = []
        audience = q.get("audience") or main._audience("", q["question"])          # as production would, from the wording
        ans = await main.answer(q["question"], trace=trace, audience=audience)
        dt = time.time() - t0
    path = os.path.join(out_dir, f"{q['id']}.md")
    card, details = main._split_details(ans)
    with open(os.path.join(out_dir, "answers.jsonl"), "a") as jf:   # structured copy for eval/rate.py
        jf.write(json.dumps({"id": q["id"], "question": q["question"], "audience": audience, "card": card,
                             "details": details, "raw": ans, "elapsed_s": round(dt), "tools": trace, "gt": q.get("gt")},
                            ensure_ascii=False) + "\n")
    with open(path, "w") as f:                                  # what Slack would show, then the raw model text
        f.write(f"# {q['id']} — {q['question']}\n\n_expect:_ {q.get('expect','')}\n\n_elapsed:_ {dt:.0f}s · "
                f"_tools:_ {', '.join(trace) or 'none'}\n\n"
                f"## Slack card\n\n{card}\n\n## Details reply\n\n{details or '(none)'}\n\n## Raw model text\n\n{ans}\n")
    flags = []
    shown = f"{card}\n{details}"                                 # what Slack shows — the raw text is not the contract
    card_lines = [l for l in card.splitlines() if l.strip()]
    visible = re.sub(r"<[^<>|]+\|([^<>]+)>", r"\1", card)          # Slack shows the label, not the URL
    if len(visible) > q.get("max_card_chars", 1000):
        flags.append(f"card too long: {len(visible)} visible chars")
    if len(card_lines) > q.get("max_card_lines", 11):
        flags.append(f"card too many lines: {len(card_lines)}")
    long_bullets = [l for l in card_lines if l.strip().startswith(("•", "-", "–")) and len(l.strip()) > 160]
    if long_bullets:
        flags.append(f"{len(long_bullets)} bullet(s) over 160 chars")
    if re.search(r"(?m)^\*(?!Why|Do|Evidence)[^*\n]{3,40}:?\*\s*$", card):
        flags.append("sub-heading in card")
    if re.search(r"[🟡]", card):
        flags.append("yellow circle used")
    if re.search(r"🟠", card) and not re.search(r"DEGRADED", card):
        flags.append("orange without DEGRADED")
    ev = next((l for l in card_lines if l.lower().startswith("*evidence")), "")
    if "/explore?" in ev and "/d/" not in ev:
        flags.append("Evidence uses Explore URLs, no real dashboard link")
    for bad in q.get("must_not", []):
        if re.search(bad, shown, re.I):
            flags.append(f"must_not matched: {bad!r}")
    card_text = re.sub(r"<[^<>]*>", "", card)                   # evidence links may name a dashboard ("Envoy gRPC"); the prose may not
    for bad in q.get("card_must_not", []):                      # the card for a PM / KAM must not carry internals
        if re.search(bad, card_text, re.I):
            flags.append(f"card_must_not matched (audience {q.get('audience', '?')}): {bad!r}")
    for good in q.get("must", []):
        if not re.search(good, shown, re.I):
            flags.append(f"must missing: {good!r}")
    if q.get("must_details") and not details.strip():
        flags.append("no Details reply (expected a ---DETAILS--- part)")
    if q.get("must_details_links") and details.strip() and "<http" not in details:
        flags.append("Details has no links (every finding should point at its graph)")
    for tool in q.get("must_tools", []):                        # the bot must have CALLED these, not just named them
        if not any(re.search(tool, t, re.I) for t in trace):
            flags.append(f"tool not called: {tool!r} (called: {', '.join(trace) or 'none'})")
    print(f"[{q['id']}] {dt:.0f}s  {'OK' if not flags else 'CHECK: ' + '; '.join(flags)}")
    return q["id"], flags


async def amain(only, parallel, out_dir):
    os.makedirs(out_dir, exist_ok=True)
    qs = [q for q in QUESTIONS if not only or q["id"] in only]
    sem = asyncio.Semaphore(parallel)
    results = await asyncio.gather(*(run_one(q, out_dir, sem) for q in qs))
    print(f"wrote {len(results)} answers to {out_dir}")
    return results


STG = {"OFFERS_DEBUG_BASE_URL": "http://offer-platform-go-http.stg.meesho.int",
       "OPTIN_DEBUG_BASE_URL": "http://supplier-optin-panel.stg.meesho.int"}

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="")
    ap.add_argument("--parallel", type=int, default=2)
    ap.add_argument("--worker", action="store_true", help="internal: run the given ids in this process")
    ap.add_argument("--out", default=os.path.join(ROOT, "eval", "out", datetime.now().strftime("%Y%m%d-%H%M")))
    ap.add_argument("--questions", default="", help="another question set (e.g. eval/corpus/questions.json); passed to workers via env")
    a = ap.parse_args()
    if a.questions:
        os.environ["OFFERS_EVAL_QUESTIONS"] = os.path.abspath(a.questions)
        QUESTIONS = json.load(open(os.environ["OFFERS_EVAL_QUESTIONS"]))
    only = [x for x in a.only.split(",") if x]
    if a.worker:
        res = asyncio.run(amain(only, a.parallel, a.out))
        sys.exit(1 if any(f for _, f in res) else 0)
    groups: dict = {}
    for q in QUESTIONS:
        if not only or q["id"] in only:
            groups.setdefault(q.get("env", "prd"), []).append(q["id"])
    rc = 0
    for env, ids in groups.items():
        e = {k: v for k, v in os.environ.items() if k not in STG}
        if env == "stg":
            e.update(STG)
        print(f"== {env}: {', '.join(ids)}", flush=True)
        rc |= subprocess.call([sys.executable, __file__, "--worker", "--only", ",".join(ids), "--parallel", str(a.parallel),
                               "--out", a.out], env=e)
    print(f"\n{'ALL OK' if rc == 0 else 'CHECKS FLAGGED'} — answers in {a.out}")
    sys.exit(rc)
