"""
Export one or more rated runs to a flat table for a human rating sheet (Google Sheet / Forms):
one row per answer — the question as asked, when it was asked, the human resolution and time-to-resolve, the bot's
card and Details, the rater's score and notes, the thread permalink — plus empty columns for YOUR rating (1–10),
what was wrong / missing, and whether you would have used it as-is.

  .venv/bin/python eval/export_sheet.py eval/out/corpus-20261204-0150 [more dirs…] --csv eval/out/rating-sheet.csv
"""
import argparse, csv, json, os, re, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COLS = ["#", "run", "id", "asked on", "question (as asked)", "human answer (thread)", "human time to resolve (min)", "resolved by",
        "bot card", "bot details", "bot time (s)", "bot tools", "rater score /10", "rater: what is missing / wrong", "rater: improve",
        "thread", "YOUR rating 1-10", "YOUR comment: wrong / missing / unclear", "would you use it as-is? (yes/partly/no)"]


def plain(s: str) -> str:
    """Slack mrkdwn → readable text for a sheet cell: <url|label> → label (url), keep bullets, drop bold stars."""
    s = re.sub(r"<([^|>]+)\|([^>]+)>", r"\2 (\1)", s or "")
    s = re.sub(r"<!subteam\^[A-Z0-9]+>", "@offers-oncall", s)
    return s.replace("*", "").strip()


LIMITS = {"full": {"card": 100000, "details": 3000, "human": 100000, "notes": 100000},
          "compact": {"card": 700, "details": 450, "human": 350, "notes": 200}}     # compact ≈ 2 KB/row: a Drive upload stays small


def rows_for(run_dir: str, mode: str = "full"):
    lim = LIMITS[mode]
    answers = {}
    for line in open(os.path.join(run_dir, "answers.jsonl")):
        if line.strip():
            a = json.loads(line); answers[a["id"]] = a
    ratings = {}
    rp = os.path.join(run_dir, "ratings.json")
    if os.path.exists(rp):
        ratings = {r["id"]: r for r in json.load(open(rp))}
    for i, a in answers.items():
        gt = a.get("gt") or {}; r = ratings.get(i, {})
        yield {"run": os.path.basename(run_dir), "id": i, "asked on": gt.get("asked_ist") or "", "question (as asked)": a["question"],
               "human answer (thread)": (gt.get("human_answer") or "")[:lim["human"]], "human time to resolve (min)": gt.get("ttr_min") or "",
               "resolved by": gt.get("resolver") or "", "bot card": plain(a["card"])[:lim["card"]], "bot details": plain(a.get("details") or "")[:lim["details"]],
               "bot time (s)": a.get("elapsed_s"), "bot tools": len(a.get("tools") or []), "rater score /10": r.get("score", ""),
               "rater: what is missing / wrong": " · ".join((r.get("missing") or []) + (r.get("wrong") or []))[:lim["notes"]],
               "rater: improve": " · ".join(r.get("improve") or [])[:lim["notes"]], "thread": gt.get("permalink") or "",
               "YOUR rating 1-10": "", "YOUR comment: wrong / missing / unclear": "", "would you use it as-is? (yes/partly/no)": ""}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("runs", nargs="+")
    ap.add_argument("--csv", default=os.path.join(ROOT, "eval", "out", "rating-sheet.csv"))
    ap.add_argument("--compact", action="store_true", help="trim long cells so the CSV stays small enough for a Drive upload")
    a = ap.parse_args()
    rows = []
    for d in a.runs:
        rows += list(rows_for(d, "compact" if a.compact else "full"))
    with open(a.csv, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLS)
        w.writeheader()
        for n, r in enumerate(rows, 1):
            w.writerow({"#": n, **r})
    print(f"{len(rows)} rows → {a.csv}")
