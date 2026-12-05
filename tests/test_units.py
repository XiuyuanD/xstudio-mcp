# -*- coding: utf-8 -*-
"""Pure-logic tests: no app, no descriptor bundle, no network.

Anything that can be checked from the source alone lives here, so CI on a machine
without X Studio still covers the parts most likely to regress: meter math, pitch
naming, and note-list parsing.
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from xstudio_mcp import model  # noqa: E402
from xstudio_mcp.service import parse_notes  # noqa: E402

FAILURES: list[str] = []


def check(condition: bool, label: str) -> None:
    print(("ok   " if condition else "FAIL ") + label)
    if not condition:
        FAILURES.append(label)


def main() -> None:
    # --- position unit -----------------------------------------------------
    check(model.TICKS_PER_BEAT == 480, "480 ticks per beat (MIDI PPQ)")
    check(model.beats_per_bar(4, 4) == 4, "4/4 -> 4 beats")
    check(model.beats_per_bar(2, 4) == 2, "2/4 -> 2 beats")
    check(model.beats_per_bar(3, 4) == 3, "3/4 -> 3 beats")
    check(model.beats_per_bar(6, 8) == 3, "6/8 -> 3 beats")
    check(model.beats_per_bar(0, 0) == 4, "degenerate meter falls back to 4/4")
    check(model.ticks_per_bar(4, 4) == 1920, "4/4 bar is 1920 ticks")
    check(model.ticks_per_bar(2, 4) == 960, "2/4 bar is 960 ticks")
    check(model.ticks_per_bar(6, 8) == 1440, "6/8 bar is 1440 ticks")

    # --- pitch naming ------------------------------------------------------
    check(model.name_to_midi("C4") == 60, "C4 -> 60")
    check(model.name_to_midi("A#3") == 58, "A#3 -> 58")
    check(model.name_to_midi("f#5") == 78, "lowercase f#5 -> 78")
    check(model.name_to_midi("Bb3") == 58, "'Bb3' accepted")
    check(model.midi_name(60) == "C4", "60 -> C4")
    check(model.midi_name(58) == "A#3", "58 -> A#3")
    for midi in range(21, 109):
        check(model.name_to_midi(model.midi_name(midi)) == midi, f"round-trip {midi}")

    # --- note parsing ------------------------------------------------------
    notes, _ = parse_notes([
        {"lyric": "你", "pitch": "C4", "beat": 0, "beats": 1},
        {"lyric": "好", "pitch": "E4", "beats": 2},
    ])
    check(len(notes) == 2, "two notes parsed")
    check(notes[0].start_pos == 0 and notes[0].width_pos == 480, "beat 0, 1 beat long")
    check(notes[1].start_pos == 480, "second note continues after the first")
    check(notes[1].key_index == 64, "E4 -> 64")

    try:
        parse_notes([{"lyric": "x", "pitch": "C4", "beats": 0}])
    except ValueError:
        check(True, "zero-length note rejected")
    else:
        check(False, "zero-length note rejected")

    print()
    if FAILURES:
        print(f"{len(FAILURES)} check(s) failed")
        raise SystemExit(1)
    print("all unit checks passed")


if __name__ == "__main__":
    main()
