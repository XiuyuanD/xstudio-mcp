# -*- coding: utf-8 -*-
"""Pure-logic tests: no app, no descriptor bundle, no network.

Anything that can be checked from the source alone lives here, so CI on a machine
without X Studio still covers the parts most likely to regress: meter math, pitch
naming, and note-list parsing.
"""
from __future__ import annotations

import math
import os
import struct
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

from mido import Message, MetaMessage, MidiFile, MidiTrack

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from xstudio_mcp import audio_track, curves, model  # noqa: E402
from xstudio_mcp.midi_import import read_midi
from xstudio_mcp.service import parse_notes  # noqa: E402

FAILURES: list[str] = []


def check(condition: bool, label: str) -> None:
    print(("ok   " if condition else "FAIL ") + label)
    if not condition:
        FAILURES.append(label)


def check_midi(path: str) -> None:
    midi = MidiFile(type=1, ticks_per_beat=960)
    midi.tracks.append(MidiTrack([Message("note_on", note=60, velocity=0)]))
    midi.tracks.append(MidiTrack([
        Message("note_on", note=60, time=241),
        Message("note_on", note=60, velocity=0, time=479),
        Message("note_on", note=64, time=240),
        Message("note_on", note=64, channel=1, time=240),
        Message("note_off", note=64, channel=1, time=240),
        Message("note_off", note=64, time=360),
    ]))
    midi.tracks.append(MidiTrack([
        Message("note_on", note=73),
        Message("note_on", note=60),
        Message("note_off", note=73, time=240),
        Message("note_off", note=60, time=240),
    ]))
    midi.save(path)

    melody = read_midi(path, lyrics=" 你 好\n")
    check(melody.track_index == 1 and melody.ppq == 960, "auto-select first track with positive note-on")
    # Absolute endpoints 241 and 720 round to 121 and 360, not a rounded length of 240.
    timing = [(n.start_pos, n.width_pos) for n in melody.notes]
    check(timing == [(121, 239), (480, 120), (600, 120)],
          "round endpoints, retain rests, trim overlap and match note-offs by channel")
    check([n.lyric for n in melody.notes] == ["你", "好", "啦"], "split lyrics, skip spaces and pad")
    words = read_midi(path, lyrics=["清晨", "微风"])
    check([n.lyric for n in words.notes] == ["清晨", "微风", "啦"], "one word per note")
    chord = read_midi(path, track_index=2)
    check([(n.key_index, n.width_pos, n.lyric) for n in chord.notes] == [(60, 240, "啦")],
          "explicit track, last simultaneous attack wins and missing lyrics default")
    for index in (-1, 0, 3):
        try:
            read_midi(path, track_index=index)
        except ValueError:
            check(True, f"empty or invalid MIDI track {index} rejected")
        else:
            check(False, f"empty or invalid MIDI track {index} rejected")

    midi = MidiFile(type=0, ticks_per_beat=96)
    track = midi.add_track()
    track.append(Message("note_on", note=63))
    track.append(MetaMessage("time_signature", numerator=3, denominator=8, time=96))
    track.append(Message("note_off", note=63, time=96))
    midi.save(path)
    try:
        read_midi(path)
    except ValueError as exc:
        check("mid-bar" in str(exc), "mid-bar signature change rejected without shifting it")
    else:
        check(False, "mid-bar signature change rejected")
    check(read_midi(path, sync_tempo=False).notes[0].width_pos == 960, "disable timing sync on type 0")

    midi = MidiFile(type=2, ticks_per_beat=480)
    midi.add_track().append(MetaMessage("set_tempo", tempo=500000))
    midi.save(path)
    try:
        read_midi(path)
    except ValueError:
        check(True, "MIDI with no playable track rejected")
    else:
        check(False, "MIDI with no playable track rejected")
    voice = midi.add_track()
    voice.extend([
        MetaMessage("set_tempo", tempo=625000),
        Message("note_on", note=66),
        Message("note_on", note=66, time=120),
        Message("note_off", note=66, time=60),
        Message("note_off", note=66, time=180),
    ])
    midi.save(path)
    melody = read_midi(path)
    check(melody.tempos == {0: 9600}, "type 2 timing belongs to the selected track")
    check([n.width_pos for n in melody.notes] == [120, 240], "pair repeated same-key releases in order")


def check_curves() -> None:
    points = [{"beat": 0.5, "value": 0}, {"beat": 1.5, "value": 1}]
    linear = dict(curves.samples(points, 0, 960, "linear"))
    cosine = dict(curves.samples(points, 0, 960, "cosine"))
    check(linear[360] == 0.25, "linear quarter-point")
    check(math.isclose(cosine[360], (2 - math.sqrt(2)) / 4), "cosine quarter-point")
    check(linear[0] == linear[240] == 0 and linear[720] == linear[959] == 1 and 960 not in linear,
          "extend endpoint values and exclude the right edge")
    for beat, value, label in (
        (0.5001, 1, "same rounded tick"),
        (0.25, 1, "decreasing beat"),
        (2.5, 1, "point beyond edit range"),
        (math.nan, 1, "nonfinite beat"),
        (1, math.inf, "nonfinite value"),
        (1, 1e39, "float32 overflow"),
    ):
        try:
            list(curves.samples([points[0], {"beat": beat, "value": value}], 0, 960, "linear"))
        except ValueError:
            check(True, f"reject {label}")
        else:
            check(False, f"reject {label}")

    pattern = SimpleNamespace(real_pos=480, play_pos=0, play_dur=960, note_List=[
        SimpleNamespace(start_pos=0, width_pos=600, key_index=60),
        SimpleNamespace(start_pos=720, width_pos=240, key_index=67),
    ])
    start, end = curves._interval(pattern, None, None)
    check((start, end) == (480, 1440), "pattern offset in project ticks")
    # At 1 Hz the first peak takes 240 ticks at 120 BPM. At 60 BPM the next trough takes 240 more.
    vibrato = dict(curves._pitch_samples(pattern, [(0, 12000), (720, 6000)], start, end,
                                        [], "offset_cents", "linear", 50, 1))
    check(math.isclose(vibrato[720], 61) and math.isclose(vibrato[960], 60),
          "vibrato phase follows elapsed seconds across a tempo change")
    check(vibrato[1080] == -1 and not any(1080 < tick < 1200 for tick in vibrato),
          "pitch terminates at a rest without filling the gap")
    check(math.isclose(vibrato[1200], 68), "offset mode follows the new note after a rest")
    glide = [{"beat": 1, "value": 60}, {"beat": 3, "value": 64}]
    pitch = dict(curves._pitch_samples(pattern, [], start, end, glide, "midi", "linear", 0, 5))
    check(pitch[480] == 60.5 and pitch[720] == 61.5 and pitch[1200] == 63.5,
          "absolute MIDI glide uses project beats independent of the note key")


def check_audio(path: Path) -> None:
    for tag in (3, 0xFFFE):
        fmt = struct.pack("<HHIIHH", tag, 2, 8000, 64000, 8, 32)
        if tag == 0xFFFE:
            fmt += struct.pack("<HHII", 22, 32, 3, 3) + bytes.fromhex("00001000800000aa00389b71")
        data = bytes(800 * 8)
        # Odd-length metadata chunks have a one-byte pad before the next chunk.
        body = b"WAVE" + struct.pack("<4sI", b"fmt ", len(fmt)) + fmt
        body += struct.pack("<4sI", b"JUNK", 1) + b"x\0"
        body += struct.pack("<4sI", b"data", len(data)) + data
        path.write_bytes(struct.pack("<4sI", b"RIFF", len(body)) + body)
        check(audio_track._wav_seconds(path) == 0.1, f"float32 stereo WAV tag {tag:#x}")
    path.write_bytes(path.read_bytes()[:-1])
    try:
        audio_track._wav_seconds(path)
    except ValueError:
        check(True, "reject truncated WAV")
    else:
        check(False, "reject truncated WAV")
    tempos = [(0, 12000), (480, 6000)]
    check(audio_track.duration_ticks(tempos, 240, 1) == 600, "audio spans a tempo change")
    check(audio_track.duration_ticks(tempos, 720, 1) == 480, "audio starts after a tempo change")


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
    check(model.beats_per_bar(3, 8) == 1.5 and model.ticks_per_bar(3, 8) == 720, "3/8 has 1.5 beats")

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

    check_curves()
    with tempfile.TemporaryDirectory() as tmp:
        check_midi(os.path.join(tmp, "melody.mid"))
        check_audio(Path(tmp) / "float.wav")

    print()
    if FAILURES:
        print(f"{len(FAILURES)} check(s) failed")
        raise SystemExit(1)
    print("all unit checks passed")


if __name__ == "__main__":
    main()
