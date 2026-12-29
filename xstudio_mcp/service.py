# -*- coding: utf-8 -*-
"""High-level X Studio operations used by the MCP tools.

Two layers cooperate:

* **project files** (``.svip3`` protobuf) are the source of truth for musical
  data -- tempo, meter, tracks, singers, notes, lyrics. They are written
  off-line, so composing works even when the app is closed.
* **the running app** is used for the parts that only it can do: singing
  synthesis (cloud), playback, and audio export. Those are driven through UIA
  and window messages, never by pixel guessing.

Typical flow::

    create_project(...)  -> writes .svip3 and opens it
    export(...)          -> renders via the app and lands an audio file
"""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any, Iterable

from pywinauto.controls.uiawrapper import UIAWrapper
from pywinauto.uia_element_info import UIAElementInfo

from . import curves, model
from .audio_track import append_audio
from .midi_import import read_midi
from .ui import ID, XStudio, XStudioError, _win32_windows, capture_window

APP_EXE = r"D:\aaa\NetEase Cloud Music XStudio\NetEase Cloud Music XStudio.exe"
PKG_DIR = os.path.dirname(os.path.abspath(__file__))
CATALOG_PATH = os.path.join(PKG_DIR, "data", "singers.json")
SCRATCH_PATH = os.path.join(PKG_DIR, "data", "_scratch.svip3")

EXPORT_DIALOG = "ExportAudioSettingDialog"
HINT_DIALOG = "ExportHintDialog"
KNOWN_DIALOGS = (EXPORT_DIALOG, HINT_DIALOG, "ExportProgressDialog", "SaveTipsDialog")

_lock = threading.RLock()
_driver: XStudio | None = None


# ------------------------------------------------------------------ utilities
def _err(message: str, **extra: Any) -> dict[str, Any]:
    out = {"ok": False, "error": message}
    out.update(extra)
    return out


def _ok(**payload: Any) -> dict[str, Any]:
    out = {"ok": True}
    out.update(payload)
    return out


def _norm(path: str) -> str:
    return os.path.normcase(os.path.abspath(os.path.expanduser(path)))


def singers() -> dict[str, dict[str, Any]]:
    """Singer catalog: Chinese display name -> {id, color}."""
    try:
        with open(CATALOG_PATH, encoding="utf-8") as fh:
            return json.load(fh).get("singers", {})
    except FileNotFoundError:
        return {}


def resolve_singer(name: str | None) -> tuple[str, str, str]:
    """Return (singer_id, display_name, color) for a name, id, or the default."""
    catalog = singers()
    if not name:
        return model.DEFAULT_SINGER_ID, model.DEFAULT_SINGER_NAME, model.DEFAULT_COLOR
    if name in catalog:
        entry = catalog[name]
        return entry["id"], name, entry.get("color") or model.DEFAULT_COLOR
    for display, entry in catalog.items():
        if entry["id"].lower() == name.lower():
            return entry["id"], display, entry.get("color") or model.DEFAULT_COLOR
    # Unknown name: still usable, but the app resolves it by id only.
    raise ValueError(
        f"unknown singer {name!r}; known: {', '.join(catalog) or '(catalog missing)'}"
    )


def ensure_app(pid: int | None = None) -> XStudio:
    """Connect to the running app, starting it if necessary."""
    global _driver
    with _lock:
        if _driver is not None:
            try:
                _driver.title()
                if pid is None or _driver.pid == pid:
                    return _driver
            except Exception:
                _driver = None
        try:
            _driver = XStudio(pid=pid)
        except XStudioError:
            if not os.path.exists(APP_EXE):
                raise XStudioError(f"X Studio executable not found at {APP_EXE}") from None
            import subprocess

            subprocess.Popen([APP_EXE], cwd=os.path.dirname(APP_EXE))
            _driver = XStudio(pid=pid, connect=False)
            _driver.connect(pid, timeout=90)
        return _driver


def current_project_name(xs: XStudio | None = None) -> str:
    """Project file name shown in the window title ('' when untitled)."""
    xs = xs or ensure_app()
    title = xs.title()
    match = title.rpartition(" - ")
    name = match[2].strip() if match[1] else ""
    return name if name.lower().endswith(".svip3") else ""


def close_known_dialogs(xs: XStudio) -> list[str]:
    """Close only dialogs this server knows how to deal with."""
    closed = []
    for win in xs.dialogs():
        title = win["title"] or ""
        if any(title.startswith(known) for known in KNOWN_DIALOGS):
            try:
                import ctypes
                from ctypes import wintypes

                ctypes.WinDLL("user32").PostMessageW(wintypes.HWND(win["hwnd"]), 0x0010, 0, 0)
                closed.append(title)
            except Exception:
                continue
    if closed:
        time.sleep(0.4)
    return closed


# ------------------------------------------------------------- note handling
def _pitch_to_key_index(pitch: Any) -> int:
    if isinstance(pitch, bool):
        raise ValueError("pitch must be a MIDI number or note name")
    if isinstance(pitch, (int, float)):
        value = int(pitch)
    else:
        text = str(pitch).strip()
        value = int(text) if text.lstrip("-").isdigit() else model.name_to_midi(text)
    if not 0 <= value <= 127:
        raise ValueError(f"pitch out of range: {pitch!r}")
    return value


def parse_notes(raw_notes: Iterable[dict[str, Any]], start_beat: float = 0.0,
                cursor_beat: float | None = None) -> tuple[list[model.NoteSpec], float]:
    """Turn tool-level note dicts into NoteSpec objects (positions in beats).

    Accepted keys: ``lyric``, ``pitch`` (name or MIDI), ``beat`` (absolute start,
    default: continue after the previous note), ``beats``/``duration`` (length in
    beats, default 1), ``tone``.
    """
    notes: list[model.NoteSpec] = []
    cursor = start_beat if cursor_beat is None else cursor_beat
    for raw in raw_notes:
        if not isinstance(raw, dict):
            raise ValueError(f"note must be an object, got {type(raw).__name__}")
        lyric = str(raw.get("lyric", raw.get("text", "啦")))
        key_index = _pitch_to_key_index(raw.get("pitch", raw.get("key_index", 60)))
        beat = raw.get("beat", raw.get("start_beat"))
        start = float(beat) if beat is not None else cursor
        length = float(raw.get("beats", raw.get("duration", raw.get("length", 1.0))))
        if length <= 0:
            raise ValueError("note length must be positive")
        notes.append(
            model.NoteSpec(
                lyric=lyric,
                key_index=key_index,
                start_pos=int(round(start * model.TICKS_PER_BEAT)),
                width_pos=int(round(length * model.TICKS_PER_BEAT)),
                tone=int(raw.get("tone", 0)),
                pronouncing=str(raw.get("pronouncing", "")),
            )
        )
        cursor = start + length
    notes.sort(key=lambda n: n.start_pos)
    return notes, cursor


def compose_notes(lyrics: str, melody: str | Iterable[Any], rhythm: str | Iterable[float] | None = None,
                  start_beat: float = 0.0, default_beats: float = 1.0,
                  tone: int = 0) -> list[model.NoteSpec]:
    """Build notes from a lyric string, a melody and an optional rhythm.

    ``lyrics`` is split per character (spaces keep them grouped), ``melody`` is
    e.g. ``"C4 D4 E4"`` or ``[60, 62, 64]``, ``rhythm`` is beats per note.
    Missing melody/rhythm entries repeat the last value, which keeps short
    inputs usable for long lyrics.
    """
    tokens = [t for t in str(lyrics).replace("\n", " ").split(" ") if t] or ["啦"]
    syllables: list[str] = []
    for token in tokens:
        # A token without spaces becomes one syllable per character.
        syllables.extend(list(token) if len(token) > 1 else [token])

    pitch_items = melody.split() if isinstance(melody, str) else list(melody)
    if not pitch_items:
        pitch_items = [60]
    keys = [_pitch_to_key_index(p) for p in pitch_items]

    if rhythm is None:
        lens = [default_beats]
    elif isinstance(rhythm, str):
        lens = [float(x) for x in rhythm.replace(",", " ").split()]
    else:
        lens = [float(x) for x in rhythm]
    if not lens:
        lens = [default_beats]

    notes: list[model.NoteSpec] = []
    cursor = float(start_beat)
    for index, syllable in enumerate(syllables):
        key = keys[min(index, len(keys) - 1)]
        length = lens[min(index, len(lens) - 1)]
        notes.append(
            model.NoteSpec(
                lyric=syllable,
                key_index=key,
                start_pos=int(round(cursor * model.TICKS_PER_BEAT)),
                width_pos=int(round(length * model.TICKS_PER_BEAT)),
                tone=tone,
            )
        )
        cursor += length
    return notes


# -------------------------------------------------------------- project tools
def build_track(name: str, singer: str | None, notes: list[model.NoteSpec],
                volume: float = 0.7, color: str | None = None,
                mute: bool = False) -> model.TrackSpec:
    singer_id, display, default_color = resolve_singer(singer)
    return model.TrackSpec(
        name=name or display,
        notes=notes,
        singer_id=singer_id,
        color=color or default_color,
        volume=volume,
        mute=mute,
    )


def create_project(path: str, tracks: list[dict[str, Any]], bpm: float = 120.0,
                   beats: str = "4/4", tone: str = "-", bars: int = 8) -> dict[str, Any]:
    """Write a new project file (does not touch the app)."""
    num, _, den = beats.partition("/")
    spec_tracks = []
    for raw_track in tracks or []:
        notes_raw = raw_track.get("notes") or []
        if raw_track.get("lyrics"):
            notes = compose_notes(
                raw_track["lyrics"],
                raw_track.get("melody") or "C4",
                raw_track.get("rhythm"),
                float(raw_track.get("start_beat", 0)),
            )
        else:
            notes, _ = parse_notes(notes_raw)
        spec_tracks.append(
            build_track(raw_track.get("name", ""), raw_track.get("singer"), notes,
                        float(raw_track.get("volume", 0.7)), raw_track.get("color"),
                        bool(raw_track.get("mute", False)))
        )
    if not spec_tracks:
        spec_tracks.append(build_track("", None, []))

    last_note = max(
        (n.start_pos + n.width_pos for t in spec_tracks for n in t.notes), default=0
    )
    per_bar = model.ticks_per_bar(int(num or 4), int(den or 4))
    needed_bars = max(1, -(-last_note // per_bar))
    spec = model.ProjectSpec(
        bpm=float(bpm),
        beats_numerator=int(num or 4),
        beats_denominator=int(den or 4),
        tone=tone,
        bars=max(int(bars), needed_bars),
        tracks=spec_tracks,
    )
    model.save_project(spec, path)
    return read_project(path)


def _file_revision(path: str) -> tuple[int, int, int, int] | None:
    try:
        stat = os.stat(path)
    except FileNotFoundError:
        return None
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns


def _save_verified(project: Any, path: str, revision: tuple[int, int, int, int] | None,
                   operation: str = "edit") -> dict[str, Any]:
    project.project_file_path = path.replace("\\", "/")

    # Verify a complete sibling file before committing the edit, even on Windows.
    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)
    fd, temp_path = tempfile.mkstemp(dir=folder, suffix=".svip3")
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(project.SerializeToString())
        info = read_project(temp_path, include_notes=False)
        info["path"] = path
        if _file_revision(path) != revision:
            raise ValueError(f"target project changed during {operation}; retry with the latest saved file")
        os.replace(temp_path, path)
    finally:
        if os.path.exists(temp_path):
            os.remove(temp_path)
    return info


@contextmanager
def _edit_project(path: str) -> Iterator[Any]:
    path = os.path.abspath(os.path.expanduser(path))
    if not path.lower().endswith(".svip3"):
        raise ValueError("path must point to an existing .svip3 project")
    with _lock:
        revision = _file_revision(path)
        if revision is None:
            raise FileNotFoundError(path)
        project = model.load_model(path)
        if not (project.version or project.track_list or project.tempo_list or project.beat_list):
            raise ValueError("target is not a recognizable X Studio project")
        yield project
        _save_verified(project, path, revision)


@contextmanager
def _edit_pattern(path: str, track_index: int, pattern_index: int) -> Iterator[tuple[Any, Any]]:
    with _edit_project(path) as project:
        if not 0 <= track_index < len(project.track_list):
            raise ValueError(f"track_index {track_index} out of range")
        item = project.track_list[track_index]
        track = model._any_to_track(item)
        if track is None or track.DESCRIPTOR.full_name != "xstudio.proto.SingingTrack":
            raise ValueError(f"track {track_index} is not a singing track")
        if not 0 <= pattern_index < len(track.pattern_list):
            raise ValueError(f"pattern_index {pattern_index} out of range")
        yield project, track.pattern_list[pattern_index]
        item.value = track.SerializeToString()


def set_pitch_curve(path: str, start_beat: float | None = None, end_beat: float | None = None,
                    points: curves.Points | None = None, mode: curves.PitchMode = "offset_cents",
                    interpolation: curves.Interpolation = "cosine", vibrato_depth_cents: float = 0,
                    vibrato_rate_hz: float = 5, clear: bool = False, track_index: int = 0,
                    pattern_index: int = 0) -> dict[str, Any]:
    with _edit_pattern(path, track_index, pattern_index) as (project, pattern):
        result = curves.edit_pitch(
            pattern, [(t.pos, t.tempo) for t in project.tempo_list], start_beat, end_beat,
            points, mode, interpolation, vibrato_depth_cents, vibrato_rate_hz, clear,
        )
    return _ok(track_index=track_index, pattern_index=pattern_index, **result)


def set_vocal_params(path: str, params: dict[str, curves.Points], start_beat: float | None = None,
                     end_beat: float | None = None, interpolation: curves.Interpolation = "cosine",
                     track_index: int = 0, pattern_index: int = 0) -> dict[str, Any]:
    with _edit_pattern(path, track_index, pattern_index) as (_, pattern):
        result = curves.edit_vocals(pattern, params, start_beat, end_beat, interpolation)
    return _ok(track_index=track_index, pattern_index=pattern_index, **result)


def add_audio_track(path: str, wav_path: str, start_beat: float = 0.0,
                    name: str = "", volume_db: float = 0.0) -> dict[str, Any]:
    with _edit_project(path) as project:
        result = append_audio(project, wav_path, start_beat, name, volume_db)
    return _ok(**result)


def import_midi(midi_path: str, project_path: str, track_index: int | None = None,
                singer: str | None = None, lyrics: str | list[str] | None = None,
                sync_tempo: bool = True) -> dict[str, Any]:
    """Create a project or append one monophonic singing track without driving the UI."""
    source = os.path.abspath(os.path.expanduser(midi_path))
    path = os.path.abspath(os.path.expanduser(project_path))
    if not path.lower().endswith(".svip3") or _norm(source) == _norm(path):
        raise ValueError("project_path must be a separate .svip3 file")
    melody = read_midi(source, track_index=track_index, lyrics=lyrics, sync_tempo=sync_tempo)
    track = build_track("", singer, melody.notes)
    num, den = melody.meters.get(0, (4, 4))
    new = model.build_message(model.ProjectSpec(
        beats_numerator=num, beats_denominator=den, bars=1, tracks=[track],
    ))

    with _lock:
        revision = _file_revision(path)
        created = revision is None
        if created:
            project = new
        else:
            project = model.load_model(path)
            if not (project.version or project.track_list or project.tempo_list or project.beat_list):
                raise ValueError("target is not a recognizable X Studio project")
            project.track_list.append(new.track_list[0])

        # Replace only maps explicitly present in the MIDI. Keep the original Any payloads intact.
        if melody.tempos:
            del project.tempo_list[:]
            for tick, tempo in melody.tempos.items():
                project.tempo_list.add(pos=tick, tempo=tempo)
        if melody.meters:
            del project.beat_list[:]
            for bar, (numerator, denominator) in melody.meters.items():
                size = project.beat_list.add(pos=bar).beat_size
                size.numerator = numerator
                size.denominator = denominator
        project.duration = max(project.duration, melody.duration, model.TICKS_PER_BEAT)
        info = _save_verified(project, path, revision, "import")

    return _ok(
        project_path=path, created=created, project=info, singer=track.name,
        track_index=melody.track_index, project_track_index=len(project.track_list) - 1,
        note_count=len(melody.notes), source_ppq=melody.ppq, trimmed_notes=melody.trimmed,
        dropped_notes=melody.dropped, tempo_synced=bool(melody.tempos), meter_synced=bool(melody.meters),
    )


def read_project(path: str | None = None, include_notes: bool = True) -> dict[str, Any]:
    """Decode a project file (positions in beats, bar counts honour the meter)."""
    if path is None:
        name = current_project_name()
        if not name:
            raise ValueError("no project is open; pass an explicit path")
        raise ValueError(
            f"the open project is '{name}'; pass its full path explicitly so the "
            "server reads the file rather than guessing its directory"
        )
    info = model.read_project(path, include_notes=include_notes)
    for track in info.get("tracks", []):
        singer_id = track.get("singer_id")
        if singer_id:
            track["singer"] = _name_for_singer(singer_id)
    return info


def _name_for_singer(singer_id: str) -> str | None:
    """Reverse lookup of the catalog so track listings stay readable."""
    for name, entry in singers().items():
        if entry.get("id", "").lower() == str(singer_id).lower():
            return name
    return None


def write_project(model_obj: Any, path: str) -> None:
    model_obj.project_file_path = os.path.abspath(path).replace("\\", "/")
    with open(path, "wb") as fh:
        fh.write(model_obj.SerializeToString())


def set_notes(path: str, notes: list[dict[str, Any]] | str, track_index: int = 0,
              pattern_index: int = 0, mode: str = "replace", start_beat: float = 0.0,
              melody: str | None = None, rhythm: str | None = None) -> dict[str, Any]:
    """Write notes into an existing project file, keeping everything else."""
    model_obj = model.load_model(path)
    if track_index < 0 or track_index >= len(model_obj.track_list):
        raise ValueError(f"track_index {track_index} out of range (0..{len(model_obj.track_list) - 1})")
    track = model._any_to_track(model_obj.track_list[track_index])
    if track is None or track.DESCRIPTOR.name != "SingingTrack":
        raise ValueError(f"track {track_index} is not a singing track")
    if pattern_index >= len(track.pattern_list):
        pattern = track.pattern_list.add()
        pattern.name = "未命名"
        pattern.type = model.PATTERN_TYPE_SINGING
        pattern.rap_type = -1
    pattern = track.pattern_list[pattern_index]

    if isinstance(notes, str):
        spec_notes = compose_notes(notes, melody or "C4", rhythm, start_beat)
    else:
        spec_notes, _ = parse_notes(notes, start_beat)

    if mode == "append":
        existing = list(pattern.note_List)
        shift = max((n.start_pos + n.width_pos for n in existing), default=0)
        for note in spec_notes:
            note.start_pos += shift
        spec_notes = [model.NoteSpec(
            lyric=n.lyric, key_index=n.key_index, start_pos=n.start_pos,
            width_pos=n.width_pos, tone=n.tone,
        ) for n in existing] + spec_notes
    elif mode != "replace":
        raise ValueError("mode must be 'replace' or 'append'")

    del pattern.note_List[:]
    for note in sorted(spec_notes, key=lambda n: n.start_pos):
        pattern.note_List.append(note.to_message())
    end = max((n.start_pos + n.width_pos for n in spec_notes), default=model.TICKS_PER_BEAT)
    pattern.real_dur = max(end, model.TICKS_PER_BEAT)
    pattern.play_dur = pattern.real_dur
    pattern.type = model.PATTERN_TYPE_SINGING
    if model_obj.duration < pattern.real_pos + pattern.real_dur:
        model_obj.duration = pattern.real_pos + pattern.real_dur
    model_obj.track_list[track_index].value = track.SerializeToString()
    write_project(model_obj, path)
    return read_project(path)


def _project_bar_ticks(model_obj) -> int:
    """Length of one bar in the project's own meter."""
    if model_obj.beat_list:
        size = model_obj.beat_list[0].beat_size
        return model.ticks_per_bar(size.numerator, size.denominator)
    return model.TICKS_PER_BAR


def add_track(path: str, singer: str | None, name: str = "", volume: float = 0.7) -> dict[str, Any]:
    """Append an empty singing track with the given singer."""
    model_obj = model.load_model(path)
    singer_id, display, color = resolve_singer(singer)
    track_cls = model._Schema.singing_track()
    pattern_cls = model._Schema.singing_pattern()
    track = track_cls()
    track.name = name or display
    track.color = color
    track.type = model.TRACK_TYPE_SINGING
    track.volume = volume
    track.ai_singer_id = singer_id
    track.reverb_db = -18.0
    track.is_rap_track = False
    pattern = pattern_cls()
    pattern.name = "未命名"
    pattern.type = model.PATTERN_TYPE_SINGING
    # One bar of the project's own meter, not a hard-coded 4/4 bar.
    pattern.real_dur = _project_bar_ticks(model_obj)
    pattern.play_dur = pattern.real_dur
    pattern.rap_type = -1
    track.pattern_list.append(pattern)
    model_obj.track_list.append(model.track_list_item(track))
    write_project(model_obj, path)
    return read_project(path)


def remove_track(path: str, track_index: int) -> dict[str, Any]:
    model_obj = model.load_model(path)
    if not 0 <= track_index < len(model_obj.track_list):
        raise ValueError(f"track_index out of range")
    del model_obj.track_list[track_index]
    write_project(model_obj, path)
    return read_project(path)


def set_tempo(path: str, bpm: float | None = None, beats: str | None = None,
              tone: str | None = None) -> dict[str, Any]:
    model_obj = model.load_model(path)
    if bpm is not None:
        if not 20 <= float(bpm) <= 400:
            raise ValueError("bpm outside 20..400")
        if model_obj.tempo_list:
            model_obj.tempo_list[0].tempo = int(round(float(bpm) * 100))
        else:
            model_obj.tempo_list.add().tempo = int(round(float(bpm) * 100))
    if beats:
        num, _, den = beats.partition("/")
        if model_obj.beat_list:
            model_obj.beat_list[0].beat_size.numerator = int(num)
            model_obj.beat_list[0].beat_size.denominator = int(den or 4)
        else:
            entry = model_obj.beat_list.add()
            entry.beat_size.numerator = int(num)
            entry.beat_size.denominator = int(den or 4)
    if tone is not None:
        if model_obj.tone_list:
            model_obj.tone_list[0].tone = tone
        else:
            model_obj.tone_list.add().tone = tone
        model_obj.current_tone = tone
    write_project(model_obj, path)
    return read_project(path)


# ----------------------------------------------------------------- app driving
def ensure_scratch() -> str:
    """A throwaway project used to force the app to reload a file it has open."""
    if not os.path.exists(SCRATCH_PATH):
        model.save_project(
            model.ProjectSpec(bpm=120, bars=2, tracks=[build_track("", None, [])]),
            SCRATCH_PATH,
        )
    return SCRATCH_PATH


def open_project(path: str, force_reload: bool = True, on_unsaved: str = "save") -> dict[str, Any]:
    """Open a project in the app, reloading it if it is already the active one."""
    path = os.path.abspath(path)
    if not os.path.exists(path):
        raise FileNotFoundError(path)
    xs = ensure_app()
    with _lock:
        close_known_dialogs(xs)
        same = os.path.normcase(os.path.basename(path)) == os.path.normcase(current_project_name(xs))
        if same and force_reload:
            xs.open_project(ensure_scratch(), discard_unsaved=(on_unsaved != "save"))
            time.sleep(0.8)
        title = xs.open_project(path, discard_unsaved=(on_unsaved != "save"))
        time.sleep(0.8)
        # A second save prompt can appear for the scratch step.
        _settle_save_prompt(xs, on_unsaved)
    return _ok(title=title, project=path, reloaded=bool(same and force_reload))


def _settle_save_prompt(xs: XStudio, on_unsaved: str, tries: int = 2) -> None:
    for _ in range(tries):
        dialog = None
        for win in xs.dialogs():
            if "SaveTips" in (win["title"] or ""):
                dialog = win
                break
        if dialog is None:
            return
        if on_unsaved == "save":
            xs._click_in_window(
                dialog["hwnd"],
                "create_main_window.xstudio__SaveTipsDialog.widget_2.widget_4.save_bt",
                name="保存",
            )
        elif on_unsaved == "discard":
            xs._click_in_window(
                dialog["hwnd"],
                "create_main_window.xstudio__SaveTipsDialog.widget_2.widget_4.not_save_bt",
                name="不保存",
            )
        else:
            xs._click_in_window(
                dialog["hwnd"],
                "create_main_window.xstudio__SaveTipsDialog.widget_2.widget_4.cancel_bt",
                name="取消",
            )
            return
        time.sleep(1.0)


def _uia(hwnd: int) -> UIAWrapper:
    return UIAWrapper(UIAElementInfo(hwnd))


def _find_el(xs: XStudio, hwnd: int, suffix: str | None = None, name: str | None = None,
             control_type: str | None = None) -> UIAWrapper | None:
    for node in xs._walk(_uia(hwnd)):
        aid, ctype, cname = xs._info(node)
        if suffix and aid.endswith(suffix):
            return node
        if name and cname == name and (control_type is None or ctype == control_type):
            return node
    return None


def _set_edit(el: UIAWrapper, text: str) -> None:
    el.click_input()
    time.sleep(0.2)
    el.type_keys("^a{BACKSPACE}", set_foreground=False)
    el.type_keys(text, with_spaces=True, set_foreground=False)


def _popup_items(xs: XStudio) -> list[UIAWrapper]:
    for win in _win32_windows(xs.pid):
        if win["visible"] and "Popup" in win["class"]:
            try:
                return [n for n in xs._walk(_uia(win["hwnd"]))
                        if xs._info(n)[1] == "MenuItem"]
            except Exception:
                continue
    return []


def _choose_option(xs: XStudio, combo: UIAWrapper, wanted: str) -> bool:
    """Click a custom combo and pick the entry that best matches ``wanted``."""
    combo.click_input()
    time.sleep(0.8)
    items = _popup_items(xs)
    if not items:
        return False
    labels = [(n, n.window_text()) for n in items]
    target = None
    for node, text in labels:
        if text.strip().lower() == wanted.strip().lower():
            target = node
            break
    if target is None:
        for node, text in labels:
            if wanted.strip().lower() in text.strip().lower():
                target = node
                break
    if target is None:
        target = labels[0][0]
    try:
        target.click_input()
    except Exception:
        xs.invoke_el(target)
    time.sleep(0.6)
    return True


def _read_label(xs: XStudio, hwnd: int, suffix: str) -> str:
    el = _find_el(xs, hwnd, suffix)
    return el.window_text() if el else ""


def export(output: str, fmt: str | None = None, bitrate: str = "192k bps",
           sample_rate: str = "48.000 kHz", channels: str = "stereo",
           scope: str = "all", ai_label: bool = True, project: str | None = None,
           timeout: float = 300.0) -> dict[str, Any]:
    """Render the open project through the app and write an audio file.

    ``ai_label`` keeps the app's AI-provenance mark (the default and the
    compliant choice). Passing ``False`` selects the app's unlabeled option and
    is the caller's responsibility.

    ``project`` optionally names the project to render; it is opened first when it
    is not already the active document.
    """
    output = os.path.abspath(os.path.expanduser(output))
    ext = (fmt or os.path.splitext(output)[1].lstrip(".") or "mp3").lower()
    if ext not in ("mp3", "wav", "aac"):
        raise ValueError("format must be mp3, wav or aac")
    stem = os.path.splitext(os.path.basename(output))[0]

    xs = ensure_app()
    with _lock:
        if project:
            wanted = os.path.normcase(os.path.basename(project))
            if wanted != os.path.normcase(current_project_name(xs)):
                opened = open_project(project)
                if not opened.get("ok"):
                    return opened
        close_known_dialogs(xs)
        xs.ensure_visible()
        if not xs.export():
            return _err("could not open the export dialog (is a project open?)")
        dialog = xs.wait_window(title=EXPORT_DIALOG, timeout=15)
        if dialog is None:
            return _err("export dialog did not appear", toast=xs.toast_text())
        hwnd = dialog.element_info.handle
        try:
            src_dir = _read_label(xs, hwnd, ".file_path_label").strip().replace("/", "\\")
            edit = _find_el(xs, hwnd, ".file_name_edit")
            if edit is not None:
                _set_edit(edit, stem)

            combo = _find_el(xs, hwnd, ".cbox1_parent_layout")
            if combo is not None:
                _choose_option(xs, combo, ext.upper())
            if ext in ("mp3", "aac"):
                br = _find_el(xs, hwnd, ".cbox2_parent_layout")
                if br is not None:
                    _choose_option(xs, br, bitrate)
            sr = _find_el(xs, hwnd, ".cbox3_parent_layout")
            if sr is not None:
                _choose_option(xs, sr, sample_rate)

            channel_label = "立体声" if channels.lower().startswith("st") else "单声道"
            radio = _find_el(xs, hwnd, name=channel_label, control_type="RadioButton")
            if radio is not None:
                xs.invoke_el(radio)
            scope_label = "选中区域" if scope.lower().startswith(("sel", "选中")) else "全部"
            radio = _find_el(xs, hwnd, name=scope_label, control_type="RadioButton")
            if radio is not None:
                xs.invoke_el(radio)

            confirm = _find_el(xs, hwnd, ".post_bt") or _find_el(xs, hwnd, name="确认")
            if confirm is None or not xs.invoke_el(confirm):
                return _err("could not confirm the export dialog")
        except Exception as exc:  # noqa: BLE001
            close_known_dialogs(xs)
            return _err(f"export dialog handling failed: {exc!r}")

        hint = xs.wait_window(title=HINT_DIALOG, timeout=12)
        if hint is not None:
            button = ".btn_2" if ai_label else ".btn_1"  # 直接导出 / 导出无AI标识版本
            el = _find_el(xs, hint.element_info.handle, button)
            if el is None or not xs.invoke_el(el):
                return _err("could not dismiss the AI provenance notice")

        target = os.path.join(src_dir, f"{stem}.{ext}")
        deadline = time.time() + timeout
        last_size = -1
        while time.time() < deadline:
            if os.path.exists(target):
                size = os.path.getsize(target)
                if size > 0 and size == last_size:
                    break
                last_size = size
            time.sleep(1.0)
        else:
            return _err("export timed out", expected=target, toast=xs.toast_text())

        if _norm(target) != _norm(output):
            os.makedirs(os.path.dirname(output) or ".", exist_ok=True)
            shutil.move(target, output)
        return _ok(output=output, bytes=os.path.getsize(output), format=ext,
                   ai_label=ai_label, url="file:///" + output.replace("\\", "/"))


def play() -> dict[str, Any]:
    xs = ensure_app()
    with _lock:
        return _ok(playing=xs.play())


def stop() -> dict[str, Any]:
    xs = ensure_app()
    with _lock:
        return _ok(stopped=xs.stop())


def save() -> dict[str, Any]:
    xs = ensure_app()
    with _lock:
        if not current_project_name(xs):
            return _err("the open project has no file yet; use create_project or open_project")
        return _ok(saved=xs.save())


def screenshot(path: str, region: str = "full") -> dict[str, Any]:
    xs = ensure_app()
    with _lock:
        hwnd = xs.main_hwnd
        if hwnd is None:
            return _err("app window not connected")
        restored = xs.ensure_visible()
        full_path = os.path.abspath(path)
        size = capture_window(hwnd, full_path)
        if region in ("full", ""):
            return _ok(path=full_path, width=size[0], height=size[1], restored=restored)
        key = {"piano": "piano_widget", "track": "sing_track_area", "singer": "singer_list"}.get(region)
        if key is None:
            return _err(f"unknown region {region!r}; use full, piano, track or singer")
        el = xs.find(key)
        if el is None:
            return _ok(path=full_path, width=size[0], height=size[1], region="full")
        from PIL import Image

        rect = el.rectangle()
        origin = xs.window_rect()
        img = Image.open(full_path)
        left = rect.left - origin[0]
        top = rect.top - origin[1]
        box = (max(0, left), max(0, top),
               min(img.width, left + rect.width()), min(img.height, top + rect.height()))
        if box[2] <= box[0] or box[3] <= box[1]:
            return _err("region is outside the captured window (is the panel collapsed?)",
                        window=(size[0], size[1]), rect=(left, top, rect.width(), rect.height()),
                        restored=restored)
        crop_path = full_path.replace(".png", f"_{region}.png")
        img.crop(box).save(crop_path)
        return _ok(path=crop_path, width=box[2] - box[0], height=box[3] - box[1],
                   region=region, restored=restored)


def status() -> dict[str, Any]:
    """Report app + project state without raising when the app is closed."""
    from .ui import try_connect

    xs = try_connect()
    catalog = singers()
    if xs is None:
        return _ok(running=False, singers=len(catalog), app=APP_EXE)
    try:
        title = xs.title()
        dialogs = [w["title"] for w in xs.dialogs()]
        info = {
            "running": True,
            "pid": xs.pid,
            "title": title,
            "project": current_project_name(xs),
            "dialogs": dialogs,
            "toast": xs.toast_text(),
            "singers": len(catalog),
        }
        bpm = xs.value("bpm_edit")
        if bpm:
            info["bpm_ui"] = bpm
        return _ok(**info)
    except Exception as exc:  # noqa: BLE001
        return _ok(running=True, pid=xs.pid, error=f"state read failed: {exc!r}")
