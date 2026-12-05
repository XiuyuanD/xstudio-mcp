# -*- coding: utf-8 -*-
"""Protocol-level smoke test: spawn the MCP server over stdio and list its tools.

This deliberately touches only tools that work without X Studio running, so it can
run on CI. Results are written as UTF-8 to ``tests/protocol_report.txt`` because the
Windows console codepage mangles Chinese text.
"""
from __future__ import annotations

import asyncio
import io
import os
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PY = sys.executable
SERVER = os.path.join(ROOT, "run_server.py")
OUT = os.path.join(HERE, "protocol_report.txt")


async def main() -> int:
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

            # Both of these answer without the app or the descriptor bundle.
            for name, args in (("xstudio_status", {}), ("xstudio_list_singers", {})):
                result = await session.call_tool(name, args)
                text = "".join(getattr(c, "text", "") for c in result.content)
                if len(text) > 400:
                    text = text[:400] + "..."
                print(f"\n{name} -> {text}", file=log)

    with open(OUT, "w", encoding="utf-8") as fh:
        fh.write(log.getvalue())
    print("report written:", OUT)
    ok = "tools: 15" in log.getvalue()
    if not ok:
        print("unexpected tool count; see the report")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
