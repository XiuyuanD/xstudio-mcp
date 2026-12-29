# -*- coding: utf-8 -*-
"""End-to-end test over MCP: compose, edit, attach a WAV, open, screenshot and export.

Requires the X Studio app to be running and logged in (cloud synthesis).
Artifacts land in out/.
"""
from __future__ import annotations

import asyncio
import json
import math
import os
import struct
import sys
import tempfile
import wave

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

PY = sys.executable
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SERVER = os.path.join(ROOT, "run_server.py")
OUT_DIR = os.path.join(ROOT, "out")
REPORT = os.path.join(HERE, "e2e_report.txt")


def payload(result) -> dict:
    text = "".join(getattr(c, "text", "") for c in result.content)
    try:
        return json.loads(text)
    except Exception:
        return {"raw": text}


def make_reference(path: str) -> None:
    """A short 937 Hz marker in the rest following the vocal, for checking the mix."""
    with wave.open(path, "wb") as output:
        output.setparams((1, 2, 48000, 0, "NONE", "not compressed"))
        frames = (round(3200 * math.sin(math.tau * 937 * i / 48000) * min(i, 12000 - i, 240) / 240)
                  for i in range(12000))
        output.writeframes(struct.pack("<12000h", *frames))


async def main() -> None:
    os.makedirs(OUT_DIR, exist_ok=True)
    folder = tempfile.mkdtemp(prefix="e2e_", dir=OUT_DIR)
    stem = os.path.basename(folder)
    project = os.path.join(folder, stem + ".svip3")
    audio = os.path.join(folder, stem + ".wav")

    reference = os.path.join(folder, "reference.wav")
    make_reference(reference)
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
                "open_in_app": False,
            }))
            steps.append(("compose", r))
            print("compose ok:", r.get("ok"), flush=True)
            if not r.get("ok"):
                raise RuntimeError(r.get("error", "compose failed"))
            for tool, args in (
                ("xstudio_set_pitch_curve", {
                    "start_beat": 2, "end_beat": 3, "vibrato_depth_cents": 16, "vibrato_rate_hz": 5,
                    "points": [{"beat": 2, "value": -35}, {"beat": 2.25, "value": 0}],
                }),
                ("xstudio_set_vocal_params", {
                    "start_beat": 0, "end_beat": 1, "interpolation": "linear",
                    "params": {"edited_volume_line": [{"beat": 0, "value": 0.8}, {"beat": 1, "value": 1}]},
                }),
                ("xstudio_add_audio_track", {"wav_path": reference, "start_beat": 3.2}),
                ("xstudio_open_project", {}),
            ):
                result = payload(await session.call_tool(tool, {"path": project, **args}))
                steps.append((tool, result))
                print(tool, result.get("ok"), flush=True)
                if not result.get("ok"):
                    raise RuntimeError(result.get("error", f"{tool} failed"))
            # Qt can return an intermediate window caption while switching projects.
            for _ in range(30):
                state = payload(await session.call_tool("xstudio_status", {}))
                if state.get("project") == os.path.basename(project):
                    break
                await asyncio.sleep(0.5)
            else:
                raise RuntimeError("X Studio did not open the test project; refusing to export")

            r = payload(await session.call_tool("xstudio_project_info", {"path": project}))
            steps.append(("project_info", r))
            tracks = r["project"]["tracks"]
            assert tracks[1]["type"] == "AudioTrack"
            assert os.path.samefile(tracks[1]["patterns"][0]["audio_file_path"], reference)
            counts = tracks[0]["patterns"][0]["curve_points"]
            assert counts["edited_pitch_line"] >= 480 and counts["edited_volume_line"] >= 480
            notes = r["project"]["tracks"][0]["patterns"][0]["notes"]
            print("notes:", [(n["lyric"], n["pitch"], n["start_beat"]) for n in notes], flush=True)

            r = payload(await session.call_tool("xstudio_screenshot", {
                "path": os.path.join(folder, "e2e_shot.png"), "region": "piano"}))
            steps.append(("screenshot", r))
            print("screenshot:", r.get("ok"), r.get("path"), flush=True)

            r = payload(await session.call_tool("xstudio_status", {}))
            steps.append(("status", r))
            print("status project:", r.get("project"), flush=True)
            if r.get("project") != os.path.basename(project):
                raise RuntimeError("active project changed; refusing to export")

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
    if not all(step.get("ok") for _, step in steps) or not os.path.exists(audio) or os.path.getsize(audio) <= 44:
        raise SystemExit(1)


if __name__ == "__main__":
    asyncio.run(main())
