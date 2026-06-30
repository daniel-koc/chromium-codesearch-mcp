"""Integration smoke test: drive the server over real MCP stdio.

Run with: uv run tests/mcp_smoke.py
"""

from __future__ import annotations

import asyncio
import contextlib
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parent.parent


async def main() -> None:
    params = StdioServerParameters(
        command="uv", args=["run", "chromium-codesearch-mcp"], cwd=str(ROOT)
    )
    async with (
        stdio_client(params) as (read, write),
        ClientSession(read, write) as session,
    ):
        await session.initialize()
        tools = await session.list_tools()
        print(f"TOOLS ({len(tools.tools)}):", [t.name for t in tools.tools])
        print("first tool annotations:", tools.tools[0].annotations)
        cl = await session.call_tool("get_gerrit_cl_status", {"cl": "6624568"})
        print("\nget_gerrit_cl_status('6624568') ->")
        print((cl.content[0].text if cl.content else "(no content)").splitlines()[0])
        res = await session.call_tool("list_chromium_directory", {"path": "base/containers"})
        print("\nlist_chromium_directory('base/containers') ->")
        print((res.content[0].text if res.content else "(no content)")[:300])
        res2 = await session.call_tool(
            "get_chromium_file_history", {"path": "base/check.h", "max_entries": 2}
        )
        print("\nget_chromium_file_history('base/check.h') ->")
        print(res2.content[0].text if res2.content else "(no content)")


if __name__ == "__main__":
    with contextlib.suppress(Exception):
        sys.stdout.reconfigure(encoding="utf-8")
    asyncio.run(main())
