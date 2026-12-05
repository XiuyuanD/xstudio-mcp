# -*- coding: utf-8 -*-
"""Offline example: build a project from scratch, no app and no account needed.

Run it, then open the file in X Studio yourself:

    python examples/compose_demo.py
"""
from __future__ import annotations

import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from xstudio_mcp import service  # noqa: E402

OUT = os.path.join(tempfile.gettempdir(), "xstudio_mcp_demo.svip3")


def main() -> None:
    # 1. One track, melody given as note names, rhythm in beats.
    info = service.create_project(
        OUT,
        [{
            "name": "主旋律",
            "singer": "洛天依",
            "lyrics": "你好世界",          # spaces group syllables; every char is a note
            "melody": "C4 D4 E4 G4",
            "rhythm": "1 1 1 2",           # beats per note
        }],
        bpm=100,
        beats="4/4",
        bars=4,
    )
    print(f"created: {info['path']}")
    print(f"  {info['bpm']} BPM  {info['time_signature']}  {info['bars']} bars")

    # 2. Add a second voice singing a third above -- a separate track, because one
    #    track must never contain two notes at the same time.
    service.add_track(OUT, singer="小冰", name="和声")
    harmony = [
        {"lyric": "啊", "pitch": "E4", "beat": 0, "beats": 1},
        {"lyric": "啊", "pitch": "F4", "beat": 1, "beats": 1},
        {"lyric": "啊", "pitch": "G4", "beat": 2, "beats": 1},
        {"lyric": "啊", "pitch": "B4", "beat": 3, "beats": 2},
    ]
    service.set_notes(OUT, track_index=1, notes=harmony, mode="replace")

    # 3. Read it back: positions are always reported in beats.
    info = service.read_project(OUT, include_notes=False)
    for track in info["tracks"]:
        pattern = track["patterns"][0]
        print(f"  track{track['index']} {track['name']:<8} {pattern['note_count']} notes")
    print(f"\nopen it with: xstudio_open_project(path=r'{OUT}')")


if __name__ == "__main__":
    main()
