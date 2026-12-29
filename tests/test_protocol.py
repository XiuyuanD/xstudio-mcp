# -*- coding: utf-8 -*-
"""Protocol-level smoke test: spawn the MCP server over stdio and list its tools.

This deliberately touches only tools that work without X Studio running, so it can
run on CI. Results are written as UTF-8 to ``tests/protocol_report.txt`` because the
Windows console codepage mangles Chinese text.
"""
from __future__ import annotations

import asyncio
import io
import json
import os
import sys
import tempfile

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

            names = {tool.name for tool in tools.tools}
            assert len(tools.tools) == len(names) == 19 and "xstudio_import_midi" in names
            schemas = {tool.name: tool.input_schema for tool in tools.tools}
            pitch = schemas["xstudio_set_pitch_curve"]
            vocal = schemas["xstudio_set_vocal_params"]
            audio = schemas["xstudio_add_audio_track"]
            for schema in (pitch, vocal):
                props = schema["properties"]
                assert {"path", "start_beat", "end_beat", "track_index", "pattern_index"} <= props.keys()
                assert set(props["interpolation"]["enum"]) == {"linear", "cosine"}
                assert set(schema["$defs"]["CurvePoint"]["required"]) == {"beat", "value"}
            assert set(pitch["properties"]["mode"]["enum"]) == {"midi", "offset_cents"}
            assert {"points", "vibrato_depth_cents", "vibrato_rate_hz", "clear"} <= pitch["properties"].keys()
            assert set(vocal["properties"]["params"]["propertyNames"]["enum"]) == {
                "edited_volume_line", "edited_power_line", "edited_ap_coef_line",
                "edited_spec_trans_coef_line", "edited_energy_value_line",
            }
            assert set(audio["required"]) == {"path", "wav_path"}
            assert {"name", "start_beat", "volume_db"} <= audio["properties"].keys()
            print("Pitch, vocal parameters and WAV schemas verified", file=log)
            with tempfile.TemporaryDirectory() as tmp:
                project = os.path.join(tmp, "missing.svip3")
                points = [{"beat": 0, "value": 0.1}]
                for name, args in (
                    ("xstudio_set_pitch_curve", {"points": points}),
                    ("xstudio_set_vocal_params", {"params": {"edited_power_line": points}}),
                    ("xstudio_add_audio_track", {"wav_path": os.path.join(tmp, "test.wav")}),
                ):
                    result = await session.call_tool(name, {"path": project, **args})
                    failure = json.loads(result.content[0].text)
                    assert failure["ok"] is False and "missing.svip3" in failure["error"]
                    assert not os.path.exists(project)
                    print(f"{name}: missing project rejected without writing", file=log)
                result = await session.call_tool("xstudio_import_midi", {
                    "midi_path": os.path.join(tmp, "missing.mid"), "project_path": project,
                    "track_index": 1, "lyrics": ["test"], "singer": "洛天依", "sync_tempo": False,
                })
                failure = json.loads(result.content[0].text)
                assert failure["ok"] is False and "missing.mid" in failure["error"]
                assert not os.path.exists(project)
                print("xstudio_import_midi: missing input rejected without writing", file=log)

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
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
