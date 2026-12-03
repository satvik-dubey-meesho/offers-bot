"""
Offline eval runner: asks the bot's answer() a list of questions and writes each answer + cost to eval/out/<ts>/.
Debug tools are pointed at STAGING for these runs (set OFFERS_DEBUG_BASE_URL / OPTIN_DEBUG_BASE_URL in the command);
UCL/metrics tools read whatever they read.

  set -a; . ./.env; set +a
  OFFERS_DEBUG_BASE_URL=http://offer-platform-go-http.stg.meesho.int OPTIN_DEBUG_BASE_URL=http://supplier-optin-panel.stg.meesho.int \
    .venv/bin/python eval/run_eval.py [--only q1,q3] [--parallel 2]
"""
import argparse, asyncio, json, os, re, sys, time
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("SLACK_BOT_TOKEN", "x"); os.environ.setdefault("SLACK_APP_TOKEN", "x")
import main  # noqa: E402

QUESTIONS = json.load(open(os.path.join(ROOT, "eval", "questions.json")))


async def run_one(q, out_dir, sem):
    async with sem:
        t0 = time.time()
        ans = await main.answer(q["question"])
        dt = time.time() - t0
    path = os.path.join(out_dir, f"{q['id']}.md")
    with open(path, "w") as f:
        f.write(f"# {q['id']} — {q['question']}\n\n_expect:_ {q.get('expect','')}\n\n_elapsed:_ {dt:.0f}s\n\n---\n\n{ans}\n")
    flags = []
    for bad in q.get("must_not", []):
        if re.search(bad, ans, re.I):
            flags.append(f"must_not matched: {bad!r}")
    for good in q.get("must", []):
        if not re.search(good, ans, re.I):
            flags.append(f"must missing: {good!r}")
    print(f"[{q['id']}] {dt:.0f}s  {'OK' if not flags else 'CHECK: ' + '; '.join(flags)}")
    return q["id"], flags


async def amain(only, parallel):
    out_dir = os.path.join(ROOT, "eval", "out", datetime.now().strftime("%Y%m%d-%H%M"))
    os.makedirs(out_dir, exist_ok=True)
    qs = [q for q in QUESTIONS if not only or q["id"] in only]
    sem = asyncio.Semaphore(parallel)
    results = await asyncio.gather(*(run_one(q, out_dir, sem) for q in qs))
    print(f"\nwrote {len(results)} answers to {out_dir}")
    return results


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="")
    ap.add_argument("--parallel", type=int, default=2)
    a = ap.parse_args()
    asyncio.run(amain([x for x in a.only.split(",") if x], a.parallel))
