"""Minimal GitHub-Markdown -> Slack mrkdwn. Good enough for v0; swap for the vendored
converter from Meesho/dbe-agent-service if tables start to matter."""

import re


def to_slack(md: str) -> str:
    out = []
    in_code = False
    for line in (md or "").splitlines():
        if line.strip().startswith("```"):
            in_code = not in_code
            out.append("```")
            continue
        if in_code:
            out.append(line)
            continue
        line = re.sub(r"^#{1,6}\s+(.*)$", r"*\1*", line)                 # headers -> bold
        line = re.sub(r"\*\*(.+?)\*\*", r"*\1*", line)                    # **bold** -> *bold*
        line = re.sub(r"\[([^\]]+)\]\((https?://[^)]+)\)", r"<\2|\1>", line)  # [t](u) -> <u|t>
        line = re.sub(r"^\s*[-*]\s+", "• ", line)                         # bullets
        out.append(line)
    return "\n".join(out)
