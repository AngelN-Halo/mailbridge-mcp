"""List MCP tools on the local machine without accessing a mailbox."""
import argparse
import asyncio
from pathlib import Path
import re

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client


async def discover(token, port):
    url = f"http://127.0.0.1:{port}/mcp"
    async with httpx.AsyncClient(
        headers={"Authorization": f"Bearer {token}"}, trust_env=False,
        follow_redirects=False, timeout=10,
    ) as client:
        async with streamable_http_client(url, http_client=client) as (rx, tx, _):
            async with ClientSession(rx, tx) as session:
                await session.initialize()
                names = set()
                cursor = None
                while True:
                    page = await session.list_tools(cursor=cursor)
                    names.update(tool.name for tool in page.tools)
                    cursor = page.nextCursor
                    if not cursor:
                        break
                if not {"list_folders", "list_messages"} <= names:
                    raise ValueError("Unexpected server")
                print(f"Connected: {len(names)} tools advertised. No mailbox calls.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("token_file", type=Path)
    parser.add_argument("port", type=int)
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535:
        parser.error("Use your profile port (1024–65535)")
    try:
        token = args.token_file.read_text().strip()
        if not re.fullmatch(r"[A-Za-z0-9_-]{43,128}", token):
            parser.error("Expected the client-token file")
        asyncio.run(asyncio.wait_for(discover(token, args.port), 20))
    except Exception:
        parser.exit(1, "Discovery failed. Check server health, profile token and port.\n")
