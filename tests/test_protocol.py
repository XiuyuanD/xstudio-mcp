# -*- coding: utf-8 -*-
"""Protocol-level smoke test: spawn the MCP server over stdio and call tools.

Results are written as UTF-8 to tests/protocol_report.txt so the Windows console
codepage cannot corrupt Chinese text.
"""
from __future__ import annotations

import asyncio
import io
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

PY = sys.executable
SERVER = r"D:\aaa\xstudio-mcp\run_server.py"
OUT = r"D:\aaa\xstudio-mcp\tests\protocol_report.txt"


async def main() -> None:
    log = io.StringIO()
    params = StdioServerParameters(command=PY, args=[SERVER])
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            init = await session.initialize()
            print(f"server: {init.server_info.name} {init.server_info.version}", file=log)
            tools = await session.list_tools()
            print(f"tools: {len(tools.tools)}", file=log)
            for tool in tools.tools:
                desc = (tool.description or "").split("\n")[0][:80]
                print(f"  - {tool.name}: {desc}", file=log)

            calls = [
                ("xstudio_status", {}),
                ("xstudio_list_singers", {}),
                ("xstudio_project_info", {"path": r"D:\aaa\xstudio-mcp\out\demo.svip3"}),
            ]
            for name, args in calls:
                result = await session.call_tool(name, args)
                text = "".join(getattr(c, "text", "") for c in result.content)
                if len(text) > 400:
                    text = text[:400] + "..."
                print(f"\n{name} -> {text}", file=log)

    with open(OUT, "w", encoding="utf-8") as fh:
        fh.write(log.getvalue())
    print("report written:", OUT)


if __name__ == "__main__":
    asyncio.run(main())
