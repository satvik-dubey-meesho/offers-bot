"""
Build the rows the rating-form artifact reads (answers.json) from one or more run dirs: newest answer per id wins,
the rater's score / summary and the ground truth ride along, and each row says which set it belongs to and who the
question was answered for (audience).

  .venv/bin/python eval/export_form.py eval/out/corpus2-… eval/out/heldout-… eval/out/grill-… eval/out/personas-… --out answers.json
"""
import argparse, json, os, re

RATER_FAILED_RX = re.compile(r"rater returned no JSON|spend limit|usage-credits", re.I)
FAILED_RX = re.compile(r"spend limit|usage-credits|^:warning:|^:hourglass:|API Error", re.I | re.M)
SET_LABEL = [("heldout", "held-out (Nov–Dec 2026)"), ("grill", "grill (adversarial)"), ("personas", "personas (KAM / PM / tech)"),
             ("corpus", "older case (Jun–Oct 2026)")]


def set_label(run_dir: str, q: dict) -> str:
    base = os.path.basename(run_dir.rstrip("/"))
    for key, label in SET_LABEL:
        if base.startswith(key):
            return label
    return base


def rows_for(run_dir: str):
    answers = {}
    for line in open(os.path.join(run_dir, "answers.jsonl")):
        if line.strip():
            a = json.loads(line); answers[a["id"]] = a           # newest wins
    ratings = {}
    rp = os.path.join(run_dir, "ratings.json")
    if os.path.exists(rp):
        ratings = {r["id"]: r for r in json.load(open(rp))}
    for i, a in answers.items():
        if FAILED_RX.search(a.get("card") or ""):
            continue                                                   # a spend-limit / stream-error line is not an answer
        gt = a.get("gt") or {}; r = ratings.get(i, {})
        summary = r.get("summary") or " · ".join((r.get("missing") or []) + (r.get("wrong") or []))
        if RATER_FAILED_RX.search(summary or "") or RATER_FAILED_RX.search(str(r.get("error") or "")):
            r = {}; summary = ""                                       # the rater itself failed (spend limit): unrated, not 0
        yield {"id": i, "set": set_label(run_dir, a), "audience": a.get("audience") or gt.get("audience") or "tech",
               "asked_on": gt.get("asked_ist") or gt.get("date") or "", "question": a["question"],
               "human": gt.get("human_answer") or gt.get("resolution") or "", "ttr_min": gt.get("ttr_min"),
               "resolver": gt.get("resolver") or gt.get("resolved_by") or "", "card": a["card"], "details": a.get("details") or "",
               "bot_s": a.get("elapsed_s"), "tools": len(a.get("tools") or []), "rater": r.get("score"),
               "rater_summary": summary, "thread": gt.get("permalink") or ""}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("runs", nargs="+")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    rows = []
    for d in a.runs:
        rows += list(rows_for(d))
    json.dump(rows, open(a.out, "w"), ensure_ascii=False, indent=0)
    by_set = {}
    for r in rows:
        by_set[r["set"]] = by_set.get(r["set"], 0) + 1
    print(f"{len(rows)} rows → {a.out}  {by_set}")
