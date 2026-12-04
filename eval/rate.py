"""
Independent rater for Offers Bot answers: scores each answer 1–10 against the HUMAN resolution of the same question
(eval/corpus/cases.json, mined from #offers-product-tech) and says what to improve. No tools — a second Claude reads
the bot's card + Details, the tool trace and timing, and the ground truth (what on-call checked, how it was resolved,
by whom, how long it took) and returns JSON. Aggregates into ratings.md + improve.md in the same out dir.

  set -a; . ./.env; set +a
  .venv/bin/python eval/rate.py --out eval/out/<ts> [--model claude-opus-4-6] [--parallel 4]
"""
import argparse, asyncio, json, os, re, sys, collections
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("SLACK_BOT_TOKEN", "x"); os.environ.setdefault("SLACK_APP_TOKEN", "x")
os.environ.setdefault("CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS", "1")

RUBRIC = """You are the independent RATER for Offers Bot, a Slack on-call assistant for Meesho's offers team. You get one
question that was actually asked in #offers-product-tech, the bot's answer (the Slack card, its Details reply, the tools it
called, how long it took), and the GROUND TRUTH: how the human on-call resolved that same thread (what they checked, the
resolution, by design / bug / manual action, who resolved it, the time it took, the reusable rule).

Score the bot's answer out of 10 as an on-call engineer who must act on it RIGHT NOW would:
- correctness (0–4): same root cause / verdict as the humans = 4; right direction but missing the decisive fact = 2;
  wrong or contradicts the ground truth = 0. If the human thread was unresolved, judge plausibility against the facts the
  bot shows and give at most 3 unless the bot proves more than the humans found.
- proof (0–2): claims tagged [observed] carry real numbers/ids/times from tools; links to the real dashboard, Kibana query,
  Slack thread, source line; nothing asserted without evidence. 0 when key claims are unbacked.
- actionability (0–2): one concrete Do with the right owner / handle; names the manual action humans actually took (disable
  upload, re-opt-in, fix the discount, escalate to X); says "by design" when it is.
- clarity (0–1): verdict first, ≤ 4 bullets, no filler, no questions back, bot voice, nothing contradicted by Details.
- speed (0–1): answered within 2 minutes with a reasonable number of tool calls; note the human time-to-resolve.
Then list: `missing` (facts/steps the human answer had that the bot lacks), `wrong` (claims contradicted by the ground
truth or unsupported), `hallucination_risk` (claims without [observed] evidence that could be wrong), `improve` (concrete
changes to the bot: a tool / debug endpoint / dashboard / Slack channel to add, a playbook rule, a known case to record,
a format fix — each one line, most valuable first), `would_oncall_use` (yes / partly / no) and a one-sentence `summary`.

Be strict and specific. Quote the exact bot wording when you call something wrong. Output ONLY a JSON object:
{"score": int 1-10, "correctness": 0-4, "proof": 0-2, "actionability": 0-2, "clarity": 0-1, "speed": 0-1,
 "verdict_matches_human": true|false, "missing": [..], "wrong": [..], "hallucination_risk": [..], "improve": [..],
 "would_oncall_use": "yes|partly|no", "summary": "..."}"""


def load_answers(out_dir: str) -> list[dict]:
    p = os.path.join(out_dir, "answers.jsonl")
    if not os.path.exists(p):
        raise SystemExit(f"no answers.jsonl in {out_dir} — run eval/run_eval.py first")
    latest: dict = {}
    for line in open(p):
        if line.strip():
            a = json.loads(line)
            latest[a["id"]] = a                       # a re-run of the same question appends; the newest answer wins
    return list(latest.values())


def ground_truth(a: dict, cases: dict) -> dict:
    gt = dict(a.get("gt") or {})
    c = cases.get(gt.get("case") or "")
    if c:
        for k in ("date", "title", "class", "asked_by", "ids", "question", "what_on-call_checked", "what_on_call_checked",
                  "resolution", "type", "resolved_by", "reusable_rule", "permalink"):
            if c.get(k) and k not in gt:
                gt[k] = c[k]
    return gt


async def rate_one(a: dict, gt: dict, model: str, sem) -> dict:
    from claude_agent_sdk import query, ClaudeAgentOptions, AssistantMessage, TextBlock
    aud = a.get("audience") or gt.get("audience") or ""
    aud_line = ""
    if aud:
        aud_line = (f"AUDIENCE: {aud} — rate clarity and actionability for THAT reader: a PM (product) or a KAM / category ops / "
                    f"seller-support person (ops) must get the verdict and the next step in their own words, with the escalation "
                    f"level on the Do line (L0 by design / L1 ops action / L2 @offers-oncall only with proof / L3 other team); "
                    f"service names, gRPC codes, cache tiers, PromQL or tool names in THEIR card cost clarity, and an L2 escalation "
                    f"without proof costs actionability. For tech, full precision is expected.\n\n")
    prompt = (aud_line + f"QUESTION (as asked, {gt.get('date', '?')}):\n{a['question']}\n\n"
              f"BOT CARD:\n{a['card']}\n\nBOT DETAILS:\n{a.get('details') or '(none)'}\n\n"
              f"BOT TOOLS CALLED ({len(a.get('tools') or [])}): {', '.join(a.get('tools') or []) or 'none'}\n"
              f"BOT TIME: {a.get('elapsed_s')} s\n\n"
              f"GROUND TRUTH (human on-call thread):\n" + json.dumps({k: v for k, v in gt.items() if k not in ('case',)}, indent=1, ensure_ascii=False))
    async with sem:
        text = ""
        for attempt in range(2):
            try:
                # max_turns must leave headroom: the SDK reports "Reached maximum number of turns" as an error even after
                # the single assistant turn produced the answer, so keep the text collected so far on that exception
                async for m in query(prompt=prompt, options=ClaudeAgentOptions(system_prompt=RUBRIC, model=model, max_turns=3,
                                                                                allowed_tools=[], permission_mode="default")):
                    if isinstance(m, AssistantMessage):
                        for b in m.content:
                            if isinstance(b, TextBlock):
                                text += b.text
            except Exception as e:
                if not text.strip():
                    print(f"[{a['id']}] rater error ({e}); retrying" if attempt == 0 else f"[{a['id']}] rater failed: {e}", flush=True)
                    continue
            break
    m = re.search(r"\{.*\}", text, re.S)
    try:
        r = json.loads(m.group(0)) if m else {}
    except ValueError:
        r = {}
    if not r:
        r = {"score": 0, "summary": f"rater returned no JSON: {text[:200]}"}
    r["id"] = a["id"]; r["question"] = a["question"]; r["elapsed_s"] = a.get("elapsed_s"); r["tools"] = len(a.get("tools") or [])
    r["human_ttr_min"] = gt.get("ttr_min"); r["type"] = gt.get("type"); r["permalink"] = gt.get("permalink")
    print(f"[{a['id']}] {r.get('score', '?')}/10  {r.get('summary', '')[:140]}", flush=True)
    return r


def write_reports(out_dir: str, ratings: list[dict]):
    rp = os.path.join(out_dir, "ratings.json")
    if os.path.exists(rp):                             # a partial re-rate (--only) merges into the earlier ratings
        merged = {r["id"]: r for r in json.load(open(rp))}
        merged.update({r["id"]: r for r in ratings})
        ratings = list(merged.values())
    json.dump(ratings, open(rp, "w"), indent=1, ensure_ascii=False)
    scores = [r.get("score", 0) for r in ratings]
    avg = sum(scores) / len(scores) if scores else 0
    lines = [f"# Ratings — {os.path.basename(out_dir)} · avg {avg:.1f}/10 over {len(ratings)} answers · "
             f"{sum(1 for r in ratings if r.get('verdict_matches_human'))} match the human verdict · "
             f"{sum(1 for r in ratings if r.get('would_oncall_use') == 'yes')} would be used as-is\n"]
    for r in sorted(ratings, key=lambda r: r.get("score", 0)):
        lines.append(f"## {r['id']} — {r.get('score', '?')}/10 (correct {r.get('correctness', '?')}/4 · proof {r.get('proof', '?')}/2 · "
                     f"action {r.get('actionability', '?')}/2 · clarity {r.get('clarity', '?')}/1 · speed {r.get('speed', '?')}/1) · "
                     f"bot {r.get('elapsed_s')} s / {r.get('tools')} tools · human {r.get('human_ttr_min') or '?'} min · {r.get('type') or ''}")
        lines.append(f"_{r.get('question', '')[:200]}_\n")
        lines.append(f"{r.get('summary', '')}\n")
        for k in ("missing", "wrong", "hallucination_risk", "improve"):
            if r.get(k):
                lines.append(f"- **{k}:** " + " · ".join(str(x) for x in r[k]))
        if r.get("permalink"):
            lines.append(f"- thread: {r['permalink']}")
        lines.append("")
    open(os.path.join(out_dir, "ratings.md"), "w").write("\n".join(lines))
    # the improvement backlog, ranked by how many answers asked for it (rough dedupe on the first 6 words)
    counter: dict = collections.OrderedDict()
    for r in ratings:
        for imp in r.get("improve") or []:
            key = " ".join(re.sub(r"[^a-z0-9 ]", " ", str(imp).lower()).split()[:6])
            counter.setdefault(key, {"n": 0, "text": str(imp), "ids": []})
            counter[key]["n"] += 1; counter[key]["ids"].append(r["id"])
    imp_lines = [f"# Improve — {os.path.basename(out_dir)} (avg {avg:.1f}/10)\n"]
    for key, v in sorted(counter.items(), key=lambda kv: -kv[1]["n"]):
        imp_lines.append(f"- ({v['n']}× {', '.join(v['ids'])}) {v['text']}")
    open(os.path.join(out_dir, "improve.md"), "w").write("\n".join(imp_lines))
    print(f"\navg {avg:.1f}/10 · ratings in {out_dir}/ratings.md · backlog in improve.md")
    return avg


async def amain(out_dir: str, model: str, parallel: int, only: list[str]):
    cases = {c["id"]: c for c in json.load(open(os.path.join(ROOT, "eval", "corpus", "cases.json")))}
    answers = [a for a in load_answers(out_dir) if not only or a["id"] in only]
    sem = asyncio.Semaphore(parallel)
    ratings = await asyncio.gather(*(rate_one(a, ground_truth(a, cases), model, sem) for a in answers))
    return write_reports(out_dir, list(ratings))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--model", default=os.environ.get("OFFERS_RATER_MODEL", "claude-opus-4-6"))
    ap.add_argument("--parallel", type=int, default=4)
    ap.add_argument("--only", default="")
    a = ap.parse_args()
    avg = asyncio.run(amain(a.out, a.model, a.parallel, [x for x in a.only.split(",") if x]))
    sys.exit(0 if avg >= 8 else 3)
