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
import wave
from pathlib import Path
from unittest.mock import patch

import mido

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from xstudio_mcp import model, schema, service  # noqa: E402

FAILURES: list[str] = []


def check(condition: bool, label: str) -> None:
    print(("ok   " if condition else "FAIL ") + label)
    if not condition:
        FAILURES.append(label)


def check_midi_import(tmp: str) -> None:
    source = os.path.join(tmp, "voice.mid")
    path = os.path.join(tmp, "voice.svip3")
    midi = mido.MidiFile(type=1, ticks_per_beat=960)
    conductor = midi.add_track()
    conductor.append(mido.MetaMessage("set_tempo", tempo=625000))
    conductor.append(mido.MetaMessage("time_signature", numerator=3, denominator=4))
    lead = midi.add_track()
    lead.append(mido.Message("note_on", note=62, time=240))
    lead.append(mido.Message("note_on", note=65, time=720))
    lead.append(mido.Message("note_off", note=62, time=240))
    lead.append(mido.Message("note_on", note=65, velocity=0, time=240))
    lead.append(mido.Message("note_on", note=64, time=480))
    lead.append(mido.Message("note_off", note=64, time=480))
    harmony = midi.add_track()
    harmony.append(mido.Message("note_on", note=57, time=3840))
    harmony.append(mido.Message("note_off", note=57, time=960))
    midi.save(source)

    result = service.import_midi(source, path, singer="小冰", lyrics=["晚风", "来"])
    check(result["ok"] and result["track_index"] == 1, "MIDI skips the conductor track")
    check(result["project_track_index"] == 0 and result["note_count"] == 3, "MIDI new project")
    raw = model.load_model(path)
    size = raw.beat_list[0].beat_size
    check(raw.tempo_list[0].tempo == 9600, "MIDI tempo stored as BPM x 100")
    check((size.numerator, size.denominator) == (3, 4), "MIDI meter from conductor")
    check(len(raw.track_list) == 1 and raw.track_list[0].type_url == model.SINGING_TYPE_URL,
          "MIDI produces a single SingingTrack")
    track = model._any_to_track(raw.track_list[0])
    check(track.ai_singer_id == service.singers()["小冰"]["id"], "MIDI singer id")
    pattern = track.pattern_list[0]
    notes = pattern.note_List
    check([(n.start_pos, n.width_pos, n.key_index) for n in notes] ==
          [(120, 360, 62), (480, 240, 65), (960, 240, 64)], "MIDI PPQ conversion, overlap and rests")
    check([n.lyric for n in notes] == ["晚风", "来", "啦"], "MIDI lyric tokens and padding")

    # Editing an existing project must leave data outside the high-level note view intact.
    pattern.edited_pitch_line.add(pos=120, value=62.5)
    raw.track_list[0].value = track.SerializeToString()
    service.write_project(raw, path)
    service.set_tempo(path, bpm=88, beats="4/4", tone="G")
    result = service.import_midi(source, path, track_index=2, singer="洛天依", sync_tempo=False)
    check(result["project_track_index"] == 1 and result["track_index"] == 2, "MIDI explicit track")
    info = service.read_project(path)
    check((info["bpm"], info["time_signature"], info["tone"]) == (88.0, "4/4", "G"),
          "MIDI sync_tempo=False retains timing and key")
    second = info["tracks"][1]
    row = second["patterns"][0]["notes"]
    check(second["singer"] == "洛天依" and [(n["key_index"], n["lyric"]) for n in row] == [(57, "啦")],
          "MIDI appended track and default lyric")
    check(info["duration_ticks"] >= 2400, "MIDI appended track fits in project duration")

    service.import_midi(source, path, track_index=1, lyrics="一二三")
    info = service.read_project(path)
    check((info["bpm"], info["time_signature"], info["tone"]) == (96.0, "3/4", "G"),
          "MIDI default sync updates timing only")
    check(info["track_count"] == 3 and model.load_model(path).track_list[0] == raw.track_list[0],
          "MIDI append preserves the original Any payload including pitch data")

    before = Path(path).read_bytes()
    try:
        service.import_midi(source, path, track_index=0)
    except ValueError:
        check(Path(path).read_bytes() == before, "MIDI empty track rejected without touching project")
    else:
        check(False, "MIDI empty track rejected")

    files_before = set(Path(tmp).iterdir())
    with patch.object(service, "_file_revision", side_effect=[service._file_revision(path), None]):
        try:
            service.import_midi(source, path)
        except ValueError as exc:
            check("changed during import" in str(exc) and Path(path).read_bytes() == before,
                  "MIDI aborts on a concurrent change")
        else:
            check(False, "MIDI concurrent change detected")

    with patch.object(service.os, "replace", side_effect=PermissionError("busy target")):
        try:
            service.import_midi(source, path)
        except PermissionError:
            check(Path(path).read_bytes() == before and set(Path(tmp).iterdir()) == files_before,
                  "MIDI failed replacement keeps original bytes and cleans up temporary file")
        else:
            check(False, "MIDI replacement error propagated")

    # One bar of 3/4 followed by two bars of 3/8. Tempo changes halfway through bar 1.
    conductor.append(mido.MetaMessage("set_tempo", time=1440, tempo=500000))
    conductor.append(mido.MetaMessage("time_signature", time=1440, numerator=3, denominator=8))
    lead.append(mido.MetaMessage("end_of_track", time=3360))
    midi.save(source)
    mapped = os.path.join(tmp, "changes.svip3")
    service.import_midi(source, mapped)
    raw = model.load_model(mapped)
    check([(t.pos, t.tempo) for t in raw.tempo_list] == [(0, 9600), (720, 12000)], "tempo map in ticks")
    check([(b.pos, b.beat_size.numerator, b.beat_size.denominator) for b in raw.beat_list] ==
          [(0, 3, 4), (1, 3, 8)], "meter map in bars")
    check(raw.duration == 2880 and service.read_project(mapped)["bars"] == 3,
          "MIDI trailing rest and changing bar length")

    conductor.clear()
    midi.save(source)
    result = service.import_midi(source, mapped)
    after = model.load_model(mapped)
    check(not result["tempo_synced"] and not result["meter_synced"] and
          after.tempo_list == raw.tempo_list and after.beat_list == raw.beat_list,
          "missing MIDI timing events leave existing project maps unchanged")


def check_vocal_edits(tmp: str) -> None:
    path = os.path.join(tmp, "vocal.svip3")
    service.create_project(path, [
        {"lyrics": "风", "melody": "E4"},
        {"lyrics": "雨", "melody": "C4", "rhythm": "3"},
    ], bpm=120, bars=1)
    original = model.load_model(path)
    track = model._any_to_track(original.track_list[1])
    pattern = track.pattern_list[0]
    pattern.note_List[0].vibrato.frequency = 5
    pattern.merge_pitch_line.add(pos=480, value=60.5)
    pattern.merge_power_line.add(pos=480, value=0.25)
    pattern.merge_energy_value_line.add(pos=480, value=0.5)
    for pos in (120, 480, 960):
        pattern.edited_pitch_line.add(pos=pos, value=61)
        pattern.edited_volume_line.add(pos=pos, value=0.75)
    original.track_list[1].value = track.SerializeToString()
    service.write_project(original, path)

    points = [{"beat": 0.5, "value": 0}, {"beat": 1, "value": 25}, {"beat": 1.5, "value": 0}]
    result = service.set_pitch_curve(path, start_beat=0.5, end_beat=1.5, points=points, track_index=1)
    edited = model._any_to_track(model.load_model(path).track_list[1]).pattern_list[0]
    pitch = [(p.pos, p.value) for p in edited.edited_pitch_line]
    check(result["ok"] and (480, 60.75) in pitch and (480, 61) not in pitch,
          "MIDI 60 plus 25 cents replaces the old control point")
    check((120, 61) in pitch and (960, 61) in pitch, "pitch edit preserves points outside its range")
    check(edited.edited_volume_line == pattern.edited_volume_line, "pitch edit leaves volume unchanged")

    fields = ("edited_volume_line", "edited_power_line", "edited_ap_coef_line",
              "edited_spec_trans_coef_line", "edited_energy_value_line")
    params = {name: [{"beat": 0.5, "value": 0}, {"beat": 1, "value": i / 8},
                     {"beat": 1.5, "value": 0}] for i, name in enumerate(fields, 1)}
    result = service.set_vocal_params(path, params=params, start_beat=0.5, end_beat=1.5,
                                      interpolation="linear", track_index=1)
    raw = model.load_model(path)
    edited = model._any_to_track(raw.track_list[1]).pattern_list[0]
    check(result["ok"] and raw.track_list[0] == original.track_list[0], "non-target track preserved")
    for i, name in enumerate(fields, 1):
        check([p.value for p in getattr(edited, name) if p.pos == 480] == [i / 8], f"{name} round-trip")
    check([(p.pos, p.value) for p in edited.edited_volume_line if p.pos < 240 or p.pos > 720] ==
          [(120, 0.75), (960, 0.75)], "volume edit preserves outside points")
    check([(p.pos, p.value) for p in edited.edited_pitch_line] == pitch, "vocal edit preserves pitch")
    check(all(getattr(edited, name) == getattr(pattern, name) for name in
              ("note_List", "merge_pitch_line", "merge_power_line", "merge_energy_value_line")),
          "notes, vibrato and merge curves preserved")

    before = Path(path).read_bytes()
    try:
        service.set_vocal_params(path, params={**params, "merge_power_line": points},
                                 start_beat=0.5, end_beat=1.5, track_index=1)
    except ValueError:
        check(Path(path).read_bytes() == before, "read-only field rejected without a partial edit")
    else:
        check(False, "merge curve must not be writable")
    service.set_pitch_curve(path, clear=True, track_index=1)
    cleared = model._any_to_track(model.load_model(path).track_list[1]).pattern_list[0]
    check(not cleared.edited_pitch_line and cleared.merge_pitch_line == pattern.merge_pitch_line,
          "clear edited pitch for automatic pitch")
    check(cleared.edited_volume_line == edited.edited_volume_line, "clear preserves vocal parameters")

    # A clip placed at beat 1 stores note starts locally and parameter positions on the timeline.
    raw = model.load_model(path)
    moved = model._any_to_track(raw.track_list[0])
    moved.pattern_list[0].real_pos = 480
    raw.track_list[0].value = moved.SerializeToString()
    service.write_project(raw, path)
    service.set_pitch_curve(path, points=[{"beat": 1, "value": 64}, {"beat": 2, "value": 66}],
                            mode="midi", interpolation="linear")
    service.set_pitch_curve(path, 1.25, 1.75, clear=True)
    line = model._any_to_track(model.load_model(path).track_list[0]).pattern_list[0].edited_pitch_line
    values = {node.pos: node.value for node in line}
    check(values[480] == 64.5 and values[840] == 66 and values[960] == -1, "shifted pattern pitch coordinates")
    check(values[600] == -1 and not any(600 < tick < 840 for tick in values), "partial pitch clear")
    service.set_vocal_params(path, {"edited_power_line": []}, track_index=1)
    info = service.read_project(path, include_notes=False)
    counts = info["tracks"][1]["patterns"][0]["curve_points"]
    check("edited_power_line" not in counts and counts["merge_power_line"] == 1, "clear one vocal line")

    # At beat 3.5, the first 0.25 s covers half a beat at 120 BPM, then 1 s covers a beat at 60.
    raw = model.load_model(path)
    raw.tempo_list.add(pos=1920, tempo=6000)
    service.write_project(raw, path)
    wav_path = os.path.join(tmp, "伴奏 track.wav")
    with wave.open(wav_path, "wb") as wav:
        wav.setparams((2, 2, 8000, 0, "NONE", "not compressed"))
        wav.writeframes(bytes(10000 * 4))
    result = service.add_audio_track(path, wav_path, start_beat=3.5, name="伴奏", volume_db=-6)
    after = model.load_model(path)
    check(result["ok"] and len(after.track_list) == 3 and after.track_list[:2] == raw.track_list[:],
          "append audio without altering singing tracks")
    item = after.track_list[2]
    audio = model._any_to_track(item)
    clip = audio.pattern_list[0]
    check(item.type_url == model.AUDIO_TYPE_URL and audio.type == clip.type == 1, "AudioTrack and AudioPattern")
    check(audio.name == "伴奏" and audio.volume == -6 and Path(clip.audio_file_path) == Path(wav_path),
          "WAV path, name and gain")
    check((clip.real_pos, clip.play_pos, clip.real_dur, clip.play_dur) == (1680, 0, 720, 720),
          "WAV timing across tempo change")
    check(after.duration >= 2400, "project covers appended audio")
    info = service.read_project(path)
    clip_info = info["tracks"][2]["patterns"][0]
    check(clip_info["start_beat"] == 3.5 and clip_info["beats"] == 1.5 and
          Path(clip_info["audio_file_path"]) == Path(wav_path), "audio visible to project_info")
    before = Path(path).read_bytes()
    try:
        service.set_pitch_curve(path, track_index=2, clear=True)
    except ValueError:
        check(before == Path(path).read_bytes(), "reject pitch edits on audio without rewriting")
    else:
        check(False, "expected singing track validation")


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

        check_midi_import(tmp)
        check_vocal_edits(tmp)

    print()
    if FAILURES:
        print(f"{len(FAILURES)} check(s) failed")
        raise SystemExit(1)
    print("all offline checks passed")


if __name__ == "__main__":
    main()
