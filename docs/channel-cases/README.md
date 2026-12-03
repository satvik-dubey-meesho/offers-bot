# Channel case mining — how these files were made and how to refresh them

Source: Slack #offers-product-tech (C032Q9TMH2A), read with the user's Slack connector (read-only). One agent per date
range read every parent with replies and wrote one block per case (class, asker, ids, question, what on-call checked,
resolution, type, resolver, reusable rule, permalink). A second pass distilled each range into a bot-facing section
grouped by question shape (`*-distilled.md`), which was appended to `skills/offers-oncall/references/known-cases.md`.

Files: `2026-06-07.md` (376 cases), `2026-08-09.md` (109), `2026-10.md` (33); `*-distilled.md` next to them.

To refresh for a new month: run the same two prompts (extract, then distill) for the new range, append the distilled
section to `known-cases.md` as a new Part, update the header line there, re-run `eval/run_eval.py --only q10_...,q14_...`
and redeploy. Keep supplier/product ids as numbers; never copy seller names, phones or emails.
