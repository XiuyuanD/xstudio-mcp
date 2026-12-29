"""Generate an original MIDI example and import it over MCP, without opening X Studio."""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
from pathlib import Path

import mido
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parents[1]
# Each phrase spans two bars. Onsets are in eighth notes.
PHRASES = [
    ("雨点敲着旧窗台", [62, 65, 69, 67, 64, 65, 62], [1, 3, 4, 6, 7, 10, 12]),
    ("小猫伸爪接一拍", [65, 67, 69, 72, 69, 65, 67], [0, 2, 3, 5, 8, 9, 11]),
    ("风把纸船推过来", [69, 67, 65, 64, 62, 64, 60], [1, 2, 4, 6, 9, 10, 12]),
    ("巷口的灯慢慢开", [62, 64, 65, 69, 67, 64, 62], [0, 2, 4, 5, 8, 10, 12]),
]


def make_midi(source: Path) -> list[tuple[str, int, int, int]]:
    midi = mido.MidiFile(type=1, ticks_per_beat=960)
    conductor = midi.add_track()
    conductor.append(mido.MetaMessage("set_tempo", tempo=mido.bpm2tempo(100)))
    conductor.append(mido.MetaMessage("time_signature", numerator=4, denominator=4))
    events = []
    expected = []
    for i, (text, pitches, starts) in enumerate(PHRASES):
        for j, (char, pitch, start) in enumerate(zip(text, pitches, starts, strict=True)):
            end = starts[j + 1] if j + 1 < len(starts) else 15
            tick = (i * 16 + start) * 480
            length = (end - start) * 480
            # Leave a rest at each phrase end and deliberately overlap the first pair.
            extra = 120 if j == 0 else 0
            events.append((tick, mido.Message("note_on", note=pitch)))
            events.append((tick + length + extra, mido.Message("note_off", note=pitch)))
            expected.append((char, pitch, tick // 2, length // 2))
    lead = midi.add_track()
    previous = 0
    for tick, event in sorted(events, key=lambda pair: pair[0]):
        lead.append(event.copy(time=tick - previous))
        previous = tick
    lead.append(mido.MetaMessage("end_of_track", time=32 * 960 - previous))
    midi.save(source)
    return expected


async def main() -> None:
    (ROOT / "out").mkdir(exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix="midi_", dir=ROOT / "out"))
    source = folder / "catch_the_beat.mid"
    project = source.with_suffix(".svip3")
    expected = make_midi(source)
    params = StdioServerParameters(command=sys.executable, args=[str(ROOT / "run_server.py")])
    async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
        await session.initialize()
        result = await session.call_tool(
            "xstudio_import_midi",
            {
                "midi_path": str(source),
                "project_path": str(project),
                "singer": "洛天依",
                "lyrics": [row[0] for row in expected],
            },
        )
        imported = json.loads(result.content[0].text)
        if not imported.get("ok"):
            raise RuntimeError(imported)
        assert imported["created"] and imported["track_index"] == 1 and imported["source_ppq"] == 960
        assert imported["trimmed_notes"] == 4 and imported["dropped_notes"] == 0
        result = await session.call_tool("xstudio_project_info", {"path": str(project)})
        info = json.loads(result.content[0].text)["project"]
        assert (info["bpm"], info["time_signature"], info["bars"]) == (100, "4/4", 8)
        track = info["tracks"][0]
        assert track["singer"] == "洛天依"
        notes = track["patterns"][0]["notes"]
        assert [
            (n["lyric"], n["key_index"], n["start_beat"] * 480, n["beats"] * 480) for n in notes
        ] == expected
        print(f"Verified {len(notes)} notes through MCP: {project}")


if __name__ == "__main__":
    asyncio.run(main())
