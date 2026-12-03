"""
Standalone network MCP server for the offers debug tools (streamable-HTTP), meant to run on the VM next to the bot:

    OFFERS_DEBUG_BASE_URL=http://offer-platform-go-http.prd.meesho.int OFFERS_MCP_PORT=8081 python mcp_http.py
    → MCP endpoint at http://<vm-ip>:8081/mcp (the VM unit sets OFFERS_MCP_PORT=8091)

Consumers: Khoj/Cipher (register via its /api/v1/mcp-servers, ≤10 tools per server — list what you need),
other Slack bots, or any Claude Code (`claude mcp add --transport http offers http://<vm-ip>:8081/mcp`).
The bot itself does NOT need this: it uses the same tools in-process (offers_tools.offers_server).
"""

import os

from offers_tools import build_fastmcp

if __name__ == "__main__":
    port = int(os.environ.get("OFFERS_MCP_PORT", "8081"))
    build_fastmcp(host=os.environ.get("OFFERS_MCP_HOST", "0.0.0.0"), port=port).run(transport="streamable-http")
