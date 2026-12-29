# -*- coding: utf-8 -*-
"""Read/write NetEase Cloud Music X Studio project files (``.svip3``).

The format is protobuf. The message schemas are not shipped as ``.proto`` files;
X Studio embeds the serialized ``FileDescriptorProto`` set in its executable, so
we ship that descriptor bundle (``proto/descriptors.bin``) and rebuild a real
``DescriptorPool`` at runtime. That yields genuine protobuf message classes with
no ``protoc`` dependency and no hand-written wire-format code.

Top level::

    AppModel {
      project_file_path, version, duration,
      tempo_list: [SongTempo{pos, tempo}],       # tempo = BPM * 100
      beat_list:  [SongBeat{pos, BeatSize{numerator, denominator}}],
      track_list: [google.protobuf.Any]          # SingingTrack | AudioTrack
      master{volume}, current_tone, piano_cells,
      loop_start, loop_end, is_open_adsorb, tone_list, is_triplets, is_loop
    }

    SingingTrack {
      volume, pan, mute, name, solo, color, type,
      pattern_list: [SingingPattern], ai_singer_id, reverb_*
    }

    SingingPattern {
      name, type, real_pos, real_dur, play_pos, play_dur, is_mute,
      note_List: [Note], sing_method_id
    }

    Note {
      start_pos, width_pos, key_index, lyric, pronouncing, tone,
      consonant_len, has_consonant, user_consonant_len, sp_len, sil_len,
      vibrato{frequency, amplitude, ...}, left_pitch, right_pitch
    }
"""
from __future__ import annotations

import io
import os
from dataclasses import dataclass, field
from typing import Any, Iterable

from google.protobuf import descriptor_pb2, descriptor_pool, message_factory

from . import schema

HERE = os.path.dirname(os.path.abspath(__file__))

#: Position unit. Verified by geometry: the piano roll draws a 4/4 bar 287.9 px
#: wide, a 9600-tick note 1437 px (= 20 beats), and the app's own 1/8 grid step is
#: 240 ticks -- all consistent with a MIDI-style PPQ of 480. A new project's
#: duration 115200 is therefore 240 beats / 60 bars at 120 BPM.
TICKS_PER_BEAT = 480
#: Convenience constant for the default 4/4 bar. Anything meter-dependent must go
#: through :func:`ticks_per_bar` instead -- a 2/4 bar is half this length.
TICKS_PER_BAR = TICKS_PER_BEAT * 4


def beats_per_bar(numerator: int = 4, denominator: int = 4) -> float:
    """Quarter-note beats in one bar of this meter (4/4 -> 4, 2/4 -> 2, 6/8 -> 3)."""
    numerator = int(numerator) or 4
    denominator = int(denominator) or 4
    return numerator * 4 / denominator if numerator > 0 and denominator > 0 else 4


def ticks_per_bar(numerator: int = 4, denominator: int = 4) -> int:
    """Length of one bar in ticks for this meter."""
    return max(1, round(TICKS_PER_BEAT * beats_per_bar(numerator, denominator)))


def _duration_bars(model) -> float:
    """SongBeat.pos indexes measures, while AppModel.duration counts ticks."""
    remaining = model.duration
    bar, per_bar = 0, TICKS_PER_BAR
    for beat in sorted(model.beat_list, key=lambda item: item.pos):
        span = (beat.pos - bar) * per_bar
        if span > remaining:
            break
        remaining -= span
        bar = beat.pos
        per_bar = ticks_per_bar(beat.beat_size.numerator, beat.beat_size.denominator)
    return bar + remaining / per_bar

TRACK_TYPE_SINGING = 2
PATTERN_TYPE_SINGING = 2

SINGING_TYPE_URL = "type.googleapis.com/xstudio.proto.SingingTrack"
AUDIO_TYPE_URL = "type.googleapis.com/xstudio.proto.AudioTrack"

#: Default singer shipped in a new project (洛天依).
DEFAULT_SINGER_ID = "75805007-db40-4125-a22e-87742c6d3e65"
DEFAULT_SINGER_NAME = "洛天依"
DEFAULT_COLOR = "#66CCFF"

MIDI_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]


def midi_name(key_index: int) -> str:
    octave = key_index // 12 - 1
    return f"{MIDI_NAMES[key_index % 12]}{octave}"


def name_to_midi(name: str) -> int:
    """'C4' / 'A#3' / 'Bb3' / 'c#5' -> MIDI number.

    Accepts either accidental spelling (``#``/``♯`` and ``b``/``♭``) and is
    case-insensitive, because sheet-music text ends up in both styles.
    """
    name = name.strip().replace("♯", "#").replace("♭", "b")
    if not name:
        raise ValueError("empty note name")
    letter = name[0].upper()
    if letter not in "ABCDEFG":
        raise ValueError(f"not a note name: {name!r}")
    rest = name[1:]
    shift = 0
    while rest and rest[0] in "#b":
        shift += 1 if rest[0] == "#" else -1
        rest = rest[1:]
    base = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}[letter]
    octave = int(rest) if rest else 4
    return base + shift + (octave + 1) * 12


def _load_bundle(path: str | None = None) -> list[bytes]:
    """Descriptor blobs, recovered from the installed app on first use."""
    return schema.load_bundle(path)


def _build_pool(blobs: Iterable[bytes]) -> descriptor_pool.DescriptorPool:
    pool = descriptor_pool.DescriptorPool()
    pending = []
    for blob in blobs:
        fd = descriptor_pb2.FileDescriptorProto()
        fd.ParseFromString(blob)
        pending.append(fd)
    if not any(fd.name == "google/protobuf/source_context.proto" for fd in pending):
        sc = descriptor_pb2.FileDescriptorProto()
        sc.name, sc.package, sc.syntax = "google/protobuf/source_context.proto", "google.protobuf", "proto3"
        msg = sc.message_type.add()
        msg.name = "SourceContext"
        fld = msg.field.add()
        fld.name, fld.number, fld.type, fld.label = "file_name", 1, 9, 1
        pending.append(sc)
    while pending:
        progressed = False
        for fd in list(pending):
            try:
                pool.Add(fd)
            except Exception:
                continue
            pending.remove(fd)
            progressed = True
        if not progressed:
            raise RuntimeError(f"unresolved proto dependencies: {[fd.name for fd in pending]}")
    return pool


class _Schema:
    """Lazily initialised message classes for the project format."""

    _pool: descriptor_pool.DescriptorPool | None = None

    @classmethod
    def pool(cls) -> descriptor_pool.DescriptorPool:
        if cls._pool is None:
            cls._pool = _build_pool(_load_bundle())
        return cls._pool

    @classmethod
    def msg(cls, full_name: str):
        return message_factory.GetMessageClass(cls.pool().FindMessageTypeByName(full_name))

    @classmethod
    def app_model(cls):
        return cls.msg("xstudio.proto.AppModel")

    @classmethod
    def singing_track(cls):
        return cls.msg("xstudio.proto.SingingTrack")

    @classmethod
    def audio_track(cls):
        return cls.msg("xstudio.proto.AudioTrack")

    @classmethod
    def singing_pattern(cls):
        return cls.msg("xstudio.proto.SingingPattern")

    @classmethod
    def note(cls):
        return cls.msg("xstudio.proto.Note")


@dataclass
class NoteSpec:
    """One lyric note as the tools talk about it."""

    lyric: str
    key_index: int
    start_pos: int
    width_pos: int
    tone: int = 0
    pronouncing: str = ""
    consonant_len: int = 0
    has_consonant: bool = False
    sp_len: int = 0
    sil_len: int = 0
    vibrato: dict[str, float] | None = None

    @property
    def pitch_name(self) -> str:
        return midi_name(self.key_index)

    def to_message(self):
        msg = _Schema.note()()
        msg.start_pos = max(0, int(self.start_pos))
        msg.width_pos = max(1, int(self.width_pos))
        msg.key_index = int(self.key_index)
        msg.lyric = self.lyric
        msg.tone = int(self.tone)
        if self.pronouncing:
            msg.pronouncing = self.pronouncing
        if self.consonant_len:
            msg.consonant_len = int(self.consonant_len)
        if self.has_consonant:
            msg.has_consonant = True
        if self.sp_len:
            msg.sp_len = int(self.sp_len)
        if self.sil_len:
            msg.sil_len = int(self.sil_len)
        if self.vibrato:
            for key, value in self.vibrato.items():
                setattr(msg.vibrato, key, float(value))
        return msg


@dataclass
class TrackSpec:
    """A singing track (singer + one pattern of notes)."""

    name: str
    notes: list[NoteSpec] = field(default_factory=list)
    singer_id: str = DEFAULT_SINGER_ID
    color: str = DEFAULT_COLOR
    volume: float = 0.7
    pan: float = 0.0
    mute: bool = False
    solo: bool = False
    is_rap: bool = False
    pattern_name: str = "未命名"
    pattern_start: int = 0

    def pattern_end(self) -> int:
        return max((n.start_pos + n.width_pos for n in self.notes), default=0)


@dataclass
class ProjectSpec:
    """A whole project: tempo map, meter, tracks."""

    bpm: float = 120.0
    beats_numerator: int = 4
    beats_denominator: int = 4
    tone: str = "-"
    bars: int = 8
    tracks: list[TrackSpec] = field(default_factory=list)
    path: str = ""

    def duration_ticks(self) -> int:
        per_bar = ticks_per_bar(self.beats_numerator, self.beats_denominator)
        return max(per_bar * self.bars, per_bar)


# --------------------------------------------------------------------- writing
def build_message(spec: ProjectSpec):
    AppModel = _Schema.app_model()
    SingingTrack = _Schema.singing_track()
    SingingPattern = _Schema.singing_pattern()

    model = AppModel()
    model.version = "3.0.3"
    model.piano_cells = 8
    model.tempo_list.add().tempo = int(round(spec.bpm * 100))
    beat = model.beat_list.add()
    beat.beat_size.numerator = spec.beats_numerator
    beat.beat_size.denominator = spec.beats_denominator
    model.tone_list.add().tone = spec.tone
    model.master.volume = 1.0
    model.is_open_adsorb = True
    model.is_loop = False
    model.is_triplets = False

    max_end = 0
    for track_spec in spec.tracks:
        track = SingingTrack()
        track.volume = track_spec.volume
        track.pan = track_spec.pan
        track.mute = track_spec.mute
        track.solo = track_spec.solo
        track.name = track_spec.name
        track.color = track_spec.color
        track.type = TRACK_TYPE_SINGING
        track.ai_singer_id = track_spec.singer_id
        track.is_rap_track = track_spec.is_rap
        track.reverb_db = -18.0

        pattern = SingingPattern()
        pattern.name = track_spec.pattern_name
        pattern.type = PATTERN_TYPE_SINGING
        pattern.real_pos = min(0, track_spec.pattern_start)
        pattern.play_pos = 0
        dur = max(track_spec.pattern_end(), TICKS_PER_BEAT)
        pattern.real_dur = dur
        pattern.play_dur = dur
        pattern.rap_type = -1
        for note in sorted(track_spec.notes, key=lambda n: n.start_pos):
            pattern.note_List.append(note.to_message())
        track.pattern_list.append(pattern)

        any_msg = track_list_item(track)
        model.track_list.append(any_msg)
        max_end = max(max_end, track_spec.pattern_start + dur)

    model.duration = max(spec.duration_ticks(), max_end)
    return model


def track_list_item(track):
    """Wrap a track message in the pool's own ``google.protobuf.Any`` class.

    The embedded descriptors define their own ``Any``; mixing it with the
    runtime's ``any_pb2.Any`` raises a MergeFrom type error, so both sides must
    come from :class:`_Schema`.
    """
    any_msg = _Schema.msg("google.protobuf.Any")()
    any_msg.type_url = SINGING_TYPE_URL
    any_msg.value = track.SerializeToString()
    return any_msg


def save_project(spec: ProjectSpec, path: str) -> str:
    model = build_message(spec)
    model.project_file_path = os.path.abspath(path).replace("\\", "/")
    data = model.SerializeToString()
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data)
    return path


# --------------------------------------------------------------------- reading
def load_model(path: str):
    AppModel = _Schema.app_model()
    model = AppModel()
    with open(path, "rb") as fh:
        model.ParseFromString(fh.read())
    return model


def _any_to_track(any_msg):
    full = any_msg.type_url.rsplit("/", 1)[-1]
    try:
        cls = _Schema.msg(full)
    except Exception:
        return None
    msg = cls()
    try:
        msg.ParseFromString(any_msg.value)
    except Exception:
        return None
    return msg


def read_project(path: str, include_notes: bool = True) -> dict[str, Any]:
    """Decode a project into a tool-friendly dict (positions in beats)."""
    model = load_model(path)
    tracks = []
    for idx, any_msg in enumerate(model.track_list):
        track = _any_to_track(any_msg)
        if track is None:
            tracks.append({"index": idx, "type": "unknown", "type_url": any_msg.type_url})
            continue
        kind = track.DESCRIPTOR.name  # SingingTrack / AudioTrack
        entry: dict[str, Any] = {
            "index": idx,
            "type": kind,
            "name": track.name,
            "volume": round(track.volume, 3),
            "pan": round(track.pan, 3),
            "mute": track.mute,
            "solo": track.solo,
            "color": track.color,
            "patterns": [],
        }
        if kind == "SingingTrack":
            entry["singer_id"] = track.ai_singer_id
            entry["is_rap"] = track.is_rap_track
            for p_idx, pattern in enumerate(track.pattern_list):
                notes = []
                for note in pattern.note_List if include_notes else ():
                    row = {
                        "start_beat": round(note.start_pos / TICKS_PER_BEAT, 4),
                        "beats": round(note.width_pos / TICKS_PER_BEAT, 4),
                        "lyric": note.lyric,
                        "key_index": note.key_index,
                        "pitch": midi_name(note.key_index),
                        "tone": note.tone,
                    }
                    if note.pronouncing:
                        row["pronouncing"] = note.pronouncing
                    notes.append(row)
                pattern_entry = {
                    "index": p_idx,
                    "name": pattern.name,
                    "start_beat": round(pattern.real_pos / TICKS_PER_BEAT, 4),
                    "beats": round(pattern.real_dur / TICKS_PER_BEAT, 4),
                    "note_count": len(pattern.note_List),
                    "curve_points": {field.name: len(nodes) for field, nodes in pattern.ListFields()
                                     if field.name.endswith("_line")},
                }
                if include_notes:
                    pattern_entry["notes"] = notes
                entry["patterns"].append(pattern_entry)
        elif kind == "AudioTrack":
            for p_idx, pattern in enumerate(track.pattern_list):
                entry["patterns"].append({
                    "index": p_idx,
                    "name": pattern.name,
                    "audio_file_path": pattern.audio_file_path,
                    "start_beat": (pattern.real_pos + pattern.play_pos) / TICKS_PER_BEAT,
                    "beats": pattern.play_dur / TICKS_PER_BEAT,
                    "is_mute": pattern.is_mute,
                })
        tracks.append(entry)

    tempos = [round(t.tempo / 100.0, 3) for t in model.tempo_list] or [120.0]
    meters = [(b.beat_size.numerator, b.beat_size.denominator) for b in model.beat_list] or [(4, 4)]
    numerator, denominator = meters[0]
    return {
        "path": path,
        "version": model.version,
        "bpm": tempos[0],
        "time_signature": f"{numerator}/{denominator}",
        "beats_per_bar": beats_per_bar(numerator, denominator),
        "tone": model.current_tone or (model.tone_list[0].tone if model.tone_list else "-"),
        "bars": round(_duration_bars(model), 2),
        "duration_ticks": model.duration,
        "duration_beats": round(model.duration / TICKS_PER_BEAT, 3),
        "track_count": len(tracks),
        "tracks": tracks,
    }
