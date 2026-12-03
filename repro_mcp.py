"""Exercise main.answer() outside Slack with a question that must call a UCL tool.
Run: set -a; . ./.env; set +a; .venv/bin/python repro_mcp.py"""
import asyncio, os, sys
os.environ.setdefault("SLACK_BOT_TOKEN", "x"); os.environ.setdefault("SLACK_APP_TOKEN", "x")
sys.path.insert(0, os.path.dirname(__file__))
import main

PROMPT = ("Call the UCL tool metadata_server_get_service for service 'offer-platform' and reply with just "
          "the owner/team field. If the tool call fails, print the exact error text you received.")

print("ANSWER:\n" + asyncio.run(main.answer(PROMPT)))
