"""Attach a local RIFF/WAVE file to a protobuf project without copying its audio."""

from __future__ import annotations

import math
import os
import struct
from pathlib import Path
from typing import Any

from . import model


def _wav_seconds(path: Path) -> float:
    """Read chunk headers only, including float WAVs unsupported by wave on Python 3.10."""
    with path.open("rb") as stream:
        header = stream.read(12)
        if header[:4] != b"RIFF" or header[8:] != b"WAVE":
            raise ValueError("expected a RIFF/WAVE file")
        end = 8 + struct.unpack_from("<I", header, 4)[0]
        if end > os.fstat(stream.fileno()).st_size:
            raise ValueError("truncated WAV file")
        fmt = b""
        data_size = 0
        while stream.tell() < end:
            chunk = stream.read(8)
            if len(chunk) != 8:
                raise ValueError("truncated WAV chunk header")
            kind, size = struct.unpack("<4sI", chunk)
            stop = stream.tell() + size
            if stop > end:
                raise ValueError("WAV chunk exceeds RIFF size")
            if kind == b"fmt ":
                fmt = stream.read(min(size, 40))
            elif kind == b"data":
                data_size = size
            stream.seek(stop + size % 2)
    if len(fmt) < 16 or not data_size:
        raise ValueError("WAV requires a format header and nonempty data")
    tag, channels, rate, byte_rate, align, bits = struct.unpack_from("<HHIIHH", fmt)
    if tag == 0xFFFE:  # WAVE_FORMAT_EXTENSIBLE embeds the codec in a subtype GUID.
        if len(fmt) < 40 or struct.unpack_from("<H", fmt, 16)[0] < 22:
            raise ValueError("truncated extensible WAV format")
        if fmt[28:40] != bytes.fromhex("00001000800000aa00389b71"):
            raise ValueError("unsupported extensible WAV subtype")
        tag = struct.unpack_from("<I", fmt, 24)[0]
    if not ((tag == 1 and bits in (8, 16, 24, 32)) or (tag == 3 and bits in (32, 64))):
        raise ValueError("WAV must use uncompressed PCM or IEEE float")
    if not channels or not rate or align != channels * (bits // 8) or byte_rate != rate * align:
        raise ValueError("inconsistent WAV format")
    if data_size % align:
        raise ValueError("incomplete WAV sample frame")
    return data_size / byte_rate


def duration_ticks(tempos: list[tuple[int, int]], start_tick: int, seconds: float) -> int:
    """Integrate the tempo map from the clip's start. Tempos are in hundredths of a BPM."""
    if start_tick < 0 or not math.isfinite(seconds) or seconds <= 0:
        raise ValueError("invalid audio start or duration")
    cursor = start_tick
    ticks_per_second = 2.0 * model.TICKS_PER_BEAT  # Default to 120 BPM before the first event.
    for tick, tempo in sorted(dict(tempos).items()):
        if tick > cursor:
            span = (tick - cursor) / ticks_per_second
            if seconds <= span:
                break
            seconds -= span
            cursor = tick
        if tempo <= 0:
            raise ValueError("project tempo must be positive")
        ticks_per_second = tempo * model.TICKS_PER_BEAT / 6000
    return max(1, round(cursor - start_tick + seconds * ticks_per_second))


def append_audio(
    project: Any, wav_path: str, start_beat: float = 0.0, name: str = "", volume_db: float = 0.0
) -> dict[str, Any]:
    """Append one uncropped AudioPattern and extend the project as needed."""
    if not math.isfinite(start_beat) or not 0 <= start_beat <= (2**31 - 1) / model.TICKS_PER_BEAT:
        raise ValueError("start_beat must be a nonnegative project position")
    if not math.isfinite(volume_db) or abs(volume_db) > 3.4028234663852886e38:
        raise ValueError("volume_db must be a finite float32")
    path = Path(wav_path).expanduser().resolve()
    if path.suffix.lower() != ".wav":
        raise ValueError("wav_path must reference a .wav file")
    seconds = _wav_seconds(path)
    start = round(start_beat * model.TICKS_PER_BEAT)
    duration = duration_ticks([(t.pos, t.tempo) for t in project.tempo_list], start, seconds)
    if start + duration > 2**31 - 1:
        raise ValueError("audio clip exceeds the project tick range")

    track = model._Schema.audio_track()()
    track.type = 1  # TrackType.Audio_Track
    track.name = name or path.stem
    track.volume = volume_db
    pattern = track.pattern_list.add()
    pattern.type = 1  # PatternType.Audio_Pattern
    pattern.name = path.stem
    pattern.audio_file_path = path.as_posix()
    pattern.real_pos = start
    pattern.play_pos = 0
    pattern.real_dur = pattern.play_dur = duration
    index = len(project.track_list)
    project.track_list.add(type_url=model.AUDIO_TYPE_URL, value=track.SerializeToString())
    project.duration = max(project.duration, start + duration)
    return {
        "track_index": index,
        "audio_file_path": pattern.audio_file_path,
        "start_tick": start,
        "duration_ticks": duration,
        "seconds": seconds,
    }
