# -*- coding: utf-8 -*-
"""Offline tests: project authoring without the app.

These cover the deterministic layer (protobuf schema, note math, round-trip). They
need the descriptor bundle, which is recovered from an installed copy of X Studio
(or supplied through ``XSTUDIO_DESCRIPTORS``); without one they skip instead of
failing, so CI without the app stays green while still testing the pure layer in
``tests/test_units.py``.
"""
from __future__ import annotations

import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from xstudio_mcp import model, schema, service  # noqa: E402

FAILURES: list[str] = []


def check(condition: bool, label: str) -> None:
    print(("ok   " if condition else "FAIL ") + label)
    if not condition:
        FAILURES.append(label)


def main() -> None:
    try:
        bundle = schema.ensure_bundle()
    except Exception as exc:  # noqa: BLE001 - absence of the app is not a test failure
        print(f"skipped: no project schema available ({type(exc).__name__}: {exc})")
        print("         install X Studio, or set XSTUDIO_DESCRIPTORS to a bundle path")
        return
    print(f"schema: {bundle}")
    check(model.TICKS_PER_BEAT == 480, "TICKS_PER_BEAT is MIDI PPQ 480")
    check(model.name_to_midi("C4") == 60, "C4 -> 60")
    check(model.name_to_midi("F#5") == 78, "F#5 -> 78")
    check(model.midi_name(60) == "C4", "60 -> C4")

    notes = service.compose_notes("你好世界", "C4 D4 E4 G4", "1 1 1 2")
    check([n.lyric for n in notes] == list("你好世界"), "lyrics split per character")
    check([n.start_pos for n in notes] == [0, 480, 960, 1440], "sequential beats")
    check(notes[-1].width_pos == 960, "rhythm value honoured (2 beats)")

    # melody/rhythm shorter than lyrics repeat the last value
    short = service.compose_notes("一二三四五", "C4 D4", "1")
    check(len(short) == 5 and short[-1].key_index == 62, "short melody repeats last pitch")

    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "unit.svip3")
        tracks = [
            {"singer": "小冰", "notes": [{"lyric": "啊", "pitch": "C4", "beat": 0, "beats": 1}]},
            {"singer": "洛天依", "lyrics": "哈", "melody": "E4", "rhythm": "2"},
        ]
        info = service.create_project(path, tracks, bpm=100, beats="3/4", tone="D", bars=4)
        check(os.path.getsize(path) > 0, "project file written")
        check(info["bpm"] == 100.0, "bpm round-trip")
        check(info["time_signature"] == "3/4", "meter round-trip")
        check(info["tone"] == "D", "tone round-trip")
        check(len(info["tracks"]) == 2, "two tracks")
        names = [t["name"] for t in info["tracks"]]
        check(names == ["小冰", "洛天依"], "track names follow singers")
        check(info["tracks"][0]["singer_id"] != info["tracks"][1]["singer_id"],
              "distinct singer ids")

        service.set_notes(path, "测试", melody="C5 D5", rhythm="0.5 1.5")
        after = service.read_project(path)
        row = after["tracks"][0]["patterns"][0]["notes"]
        check([n["lyric"] for n in row] == ["测", "试"], "set_notes replaces lyrics")
        check(row[0]["beats"] == 0.5 and row[1]["start_beat"] == 0.5, "set_notes timing")

        service.set_notes(path, [{"lyric": "尾", "pitch": 72, "beats": 1}], mode="append")
        row = service.read_project(path)["tracks"][0]["patterns"][0]["notes"]
        check(len(row) == 3 and row[-1]["pitch"] == "C5", "append appends after the end")

        service.add_track(path, "何畅")
        check(len(service.read_project(path)["tracks"]) == 3, "add_track")
        service.remove_track(path, 2)
        check(len(service.read_project(path)["tracks"]) == 2, "remove_track")

        service.set_tempo(path, bpm=90)
        check(service.read_project(path)["bpm"] == 90.0, "set_tempo")

        # Any-typed tracks must round-trip through the descriptor pool unchanged.
        raw = model.load_model(path)
        check(len(raw.track_list) == 2, "raw model track count")
        check(raw.track_list[0].type_url.endswith("SingingTrack"), "Any type_url")

        # Bars must follow the project meter, not a hard-coded 4/4.
        path24 = os.path.join(tmp, "meter24.svip3")
        seq = [{"lyric": "啊", "pitch": "C4", "beat": i * 0.5, "beats": 0.5} for i in range(64)]
        service.create_project(path24, [{"singer": "小冰", "notes": seq}], bpm=76, beats="2/4")
        info24 = service.read_project(path24)
        check(info24["beats_per_bar"] == 2, "2/4 bar holds 2 beats")
        check(abs(info24["bars"] - 16) < 0.011, f"2/4 bars from meter (got {info24['bars']})")
        check(abs(info24["duration_beats"] - 32) < 0.001,
              f"duration in beats (got {info24['duration_beats']})")

        info34 = service.read_project(path)
        check(info34["beats_per_bar"] == 3, "3/4 bar holds 3 beats")
        check(abs(info34["bars"] - 4) < 0.011, f"3/4 bars from meter (got {info34['bars']})")

        lean = service.read_project(path24, include_notes=False)
        pattern = lean["tracks"][0]["patterns"][0]
        check("notes" not in pattern, "include_notes=False omits the note list")
        check(pattern["note_count"] == 64, "note_count kept without notes")
        check(len(service.read_project(path24)["tracks"][0]["patterns"][0]["notes"]) == 64,
              "include_notes=True keeps notes")

    print()
    if FAILURES:
        print(f"{len(FAILURES)} check(s) failed")
        raise SystemExit(1)
    print("all offline checks passed")


if __name__ == "__main__":
    main()
