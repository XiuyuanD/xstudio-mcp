# -*- coding: utf-8 -*-
"""End-to-end test over the MCP protocol: compose -> screenshot -> export.

Requires the X Studio app to be running and logged in (cloud synthesis).
Artifacts land in out/.
"""
from __future__ import annotations

import asyncio
import io
import json
import os
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

PY = sys.executable
SERVER = r"D:\aaa\xstudio-mcp\run_server.py"
OUT_DIR = r"D:\aaa\xstudio-mcp\out"
REPORT = r"D:\aaa\xstudio-mcp\tests\e2e_report.txt"


def payload(result) -> dict:
    text = "".join(getattr(c, "text", "") for c in result.content)
    try:
        return json.loads(text)
    except Exception:
        return {"raw": text}


async def main() -> None:
    os.makedirs(OUT_DIR, exist_ok=True)
    project = os.path.join(OUT_DIR, "e2e.svip3")
    audio = os.path.join(OUT_DIR, "e2e.wav")
    for path in (project, audio):
        if os.path.exists(path):
            os.remove(path)

    log = io.StringIO()
    params = StdioServerParameters(command=PY, args=[SERVER])
    steps: list[tuple[str, dict]] = []

    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()

            r = payload(await session.call_tool("xstudio_compose", {
                "path": project,
                "lyrics": "春风十里",
                "melody": "E4 G4 A4 B4",
                "rhythm": "0.5 0.5 1 1",
                "singer": "小冰",
                "bpm": 96,
                "open_in_app": True,
            }))
            steps.append(("compose", r))
            print("compose ok:", r.get("ok"), flush=True)

            r = payload(await session.call_tool("xstudio_project_info", {"path": project}))
            steps.append(("project_info", r))
            notes = r["project"]["tracks"][0]["patterns"][0]["notes"]
            print("notes:", [(n["lyric"], n["pitch"], n["start_beat"]) for n in notes], flush=True)

            r = payload(await session.call_tool("xstudio_screenshot", {
                "path": os.path.join(OUT_DIR, "e2e_shot.png"), "region": "piano"}))
            steps.append(("screenshot", r))
            print("screenshot:", r.get("ok"), r.get("path"), flush=True)

            r = payload(await session.call_tool("xstudio_status", {}))
            steps.append(("status", r))
            print("status project:", r.get("project"), flush=True)

            r = payload(await session.call_tool("xstudio_export", {
                "output": audio, "format": "wav", "channels": "stereo",
                "ai_label": True, "timeout_seconds": 240,
            }))
            steps.append(("export", r))
            print("export:", r.get("ok"), r.get("output"), r.get("bytes"), flush=True)

    print("audio exists:", os.path.exists(audio), flush=True)
    with open(REPORT, "w", encoding="utf-8") as fh:
        fh.write(json.dumps({"steps": steps, "audio_exists": os.path.exists(audio)},
                            ensure_ascii=False, indent=1))
    print("report:", REPORT, flush=True)
    if not os.path.exists(audio):
        raise SystemExit(1)


if __name__ == "__main__":
    asyncio.run(main())
