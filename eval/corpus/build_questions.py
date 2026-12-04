"""Build eval/corpus/questions.json (the rated real-question set) from cases.json + threads.json for the chosen ids.
  .venv/bin/python eval/corpus/build_questions.py c399,c474,...   (no ids = every id present in threads.json)"""
import json, os, re, sys
HERE = os.path.dirname(os.path.abspath(__file__))
cases = {c["id"]: c for c in json.load(open(os.path.join(HERE, "cases.json")))}
threads = json.load(open(os.path.join(HERE, "threads.json")))
# held-out cases (after the known-cases mining window — the bot has never seen their resolutions)
hp = os.path.join(HERE, "heldout.json")
if os.path.exists(hp):
    for hid, h in json.load(open(hp)).items():
        cases[hid] = {"id": hid, "question": h.get("asked_text", ""), "resolution": h.get("human_answer", ""), **{k: h[k] for k in ("date", "title", "class", "type", "permalink", "ts") if k in h}}
        threads[hid] = {k: h[k] for k in ("asked_ist", "first_oncall_reply_min", "ttr_min", "resolver", "asked_text", "human_answer") if k in h}
ids = [x for x in (sys.argv[1] if len(sys.argv) > 1 else "").split(",") if x] or list(threads.keys())
BASE_MUST_NOT = ["\\bI can'?t\\b", "\\bI'm\\b", "as an AI", "want me to", "(?i)\\*not checked\\*", "(?i)\\[not checked\\]", "(?i)\\*limitations\\*", "\\|---", "(?i)curl -X (DELETE|POST|PUT)"]
out = []
for i in ids:
    c, t = cases[i], threads.get(i, {})
    # ask the way the human asked (verbatim parent message, names/phones removed) — never the extract's `ids`, which can
    # carry the answer (api names, offer names); fall back to the extract's question only when no thread text is stored
    q = (t.get("asked_text") or c.get("question", "")).strip()
    when = c["date"]
    q = f"{q} (asked on {when})" if "asked on" not in q else q
    out.append({
        "id": i, "question": q, "env": "prd",
        "expect": (t.get("human_answer") or c.get("resolution", ""))[:400],
        "must": ["\\[observed\\]"], "must_not": BASE_MUST_NOT, "max_card_chars": 1100, "must_details_links": False,
        "gt": {"case": i, "ttr_min": t.get("ttr_min"), "first_oncall_reply_min": t.get("first_oncall_reply_min"),
               "human_answer": t.get("human_answer"), "resolver": t.get("resolver") or c.get("resolved_by"),
               "asked_ist": t.get("asked_ist"), "permalink": c.get("permalink"), "type": c.get("type"), "class": c.get("class")},
    })
json.dump(out, open(os.path.join(HERE, "questions.json"), "w"), indent=1, ensure_ascii=False)
print(f"wrote {len(out)} questions → eval/corpus/questions.json")
for q in out:
    print(f"  {q['id']}: {q['question'][:150]}")
