"""Sample and splice editable SingingPattern lines in project ticks."""

from __future__ import annotations

import math
from bisect import bisect_left, bisect_right
from collections.abc import Iterable, Iterator
from itertools import pairwise
from typing import Any, Literal, get_args

from .model import TICKS_PER_BEAT

VocalField = Literal[
    "edited_volume_line",
    "edited_power_line",
    "edited_ap_coef_line",
    "edited_spec_trans_coef_line",
    "edited_energy_value_line",
]
VOCAL_FIELDS = get_args(VocalField)
PITCH = "edited_pitch_line"
# Only these fields showed an end marker in the installed templates.
TERMINATED = {PITCH, "edited_volume_line", "edited_power_line", "edited_energy_value_line"}
Interpolation = Literal["linear", "cosine"]
PitchMode = Literal["offset_cents", "midi"]
Points = list[dict[str, float]]
Sample = tuple[int, float]


def _tick(beat: float) -> int:
    if not math.isfinite(beat) or not 0 <= beat <= (2**31 - 1) / TICKS_PER_BEAT:
        raise ValueError("beat must be a finite, nonnegative project position")
    return round(beat * TICKS_PER_BEAT)


def _interval(pattern: Any, start_beat: float | None, end_beat: float | None) -> tuple[int, int]:
    first = pattern.real_pos + pattern.play_pos
    last = first + (pattern.play_dur or pattern.real_dur)
    start = max(0, first) if start_beat is None else _tick(start_beat)
    end = last if end_beat is None else _tick(end_beat)
    if not first <= start < end <= last:
        raise ValueError(f"expected a nonempty beat interval inside the pattern ({first}..{last} ticks)")
    return start, end


def samples(points: Points, start: int, end: int, interpolation: Interpolation) -> Iterator[Sample]:
    """Interpolate at each tick in [start, end), holding the first and last control values."""
    if interpolation not in ("linear", "cosine") or not points:
        raise ValueError("expected control points and linear or cosine interpolation")
    controls = []
    for point in points:
        if set(point) != {"beat", "value"}:
            raise ValueError("each control point requires beat and value")
        tick, value = _tick(point["beat"]), point["value"]
        if not start <= tick <= end or (controls and tick <= controls[-1][0]):
            raise ValueError("control points must increase by at least one tick and lie inside the interval")
        if not math.isfinite(value) or abs(value) > 3.4028234663852886e38:
            raise ValueError("control value must fit a finite float32")
        controls.append((tick, value))
    if controls[0][0] > start:
        controls.insert(0, (start, controls[0][1]))
    if controls[-1][0] < end:
        controls.append((end, controls[-1][1]))
    for (left, a), (right, b) in pairwise(controls):
        for tick in range(left, right):
            fraction = (tick - left) / (right - left)
            if interpolation == "cosine":
                fraction = (1 - math.cos(math.pi * fraction)) / 2
            yield tick, a + fraction * (b - a)


def _pitch_samples(
    pattern: Any,
    tempos: list[tuple[int, int]],
    start: int,
    end: int,
    points: Points,
    mode: PitchMode,
    interpolation: Interpolation,
    depth: float,
    rate: float,
) -> Iterator[Sample]:
    if mode not in ("offset_cents", "midi"):
        raise ValueError("mode must be offset_cents or midi")
    if not math.isfinite(depth) or depth < 0 or not math.isfinite(rate) or rate <= 0:
        raise ValueError("invalid vibrato depth or rate")
    if not points:
        if not depth or mode == "midi":
            raise ValueError("provide control points, vibrato depth or clear=true")
        points = [{"beat": start / TICKS_PER_BEAT, "value": 0.0}]
    notes = sorted(pattern.note_List, key=lambda n: n.start_pos)
    starts = [pattern.real_pos + note.start_pos for note in notes]
    changes = iter(sorted(tempos))
    change = next(changes, None)
    phase = 0.0
    bpm = 120.0
    singing = written = False
    for tick, value in samples(points, start, end, interpolation):
        while change and change[0] <= tick:
            bpm = change[1] / 100
            if bpm <= 0:
                raise ValueError("invalid project tempo")
            change = next(changes, None)
        vibrato = depth * math.sin(phase)
        phase = (phase + math.tau * rate * 60 / (bpm * TICKS_PER_BEAT)) % math.tau
        index = bisect_right(starts, tick) - 1
        if index < 0 or tick >= starts[index] + notes[index].width_pos:
            if singing:
                yield tick, -1.0
            singing = False
            continue
        pitch = value if mode == "midi" else notes[index].key_index + value / 100
        pitch += vibrato / 100
        if not 0 <= pitch <= 127:
            raise ValueError("pitch is outside the MIDI key range")
        yield tick, pitch + 0.5
        singing = written = True
    if not written:
        raise ValueError("no notes in the selected interval")


def _splice(pattern: Any, field: str, start: int, end: int, data: Iterable[Sample]) -> int:
    """Preserve existing protobuf nodes outside the edit, including their unknown fields."""
    line = getattr(pattern, field)
    left = bisect_left(line, start, key=lambda node: node.pos)
    right = bisect_left(line, end, key=lambda node: node.pos)
    tail = line[right:]
    del line[left:]
    count = 0
    for pos, value in data:
        if (
            not count
            and pos > start
            and field in TERMINATED
            and line
            and line[-1].pos == start - 1
            and line[-1].value != -1
        ):
            line.add(pos=start, value=-1.0)
        line.add(pos=pos, value=value)
        count += 1
    if field in TERMINATED and line and line[-1].value != -1:
        stop = end if count else start
        if line[-1].pos == stop - 1 and (not tail or tail[0].pos > stop):
            line.add(pos=stop, value=-1.0)
    line.extend(tail)
    return count


def edit_pitch(
    pattern: Any,
    tempos: list[tuple[int, int]],
    start_beat: float | None,
    end_beat: float | None,
    points: Points | None,
    mode: PitchMode,
    interpolation: Interpolation,
    vibrato_depth_cents: float,
    vibrato_rate_hz: float,
    clear: bool,
) -> dict[str, Any]:
    if clear and (points or vibrato_depth_cents):
        raise ValueError("clear cannot be combined with control points or vibrato")
    if clear and start_beat is None and end_beat is None:
        del pattern.edited_pitch_line[:]
        return {"field": PITCH, "cleared": True, "samples": 0}
    start, end = _interval(pattern, start_beat, end_beat)
    data = (
        ()
        if clear
        else _pitch_samples(
            pattern,
            tempos,
            start,
            end,
            points or [],
            mode,
            interpolation,
            vibrato_depth_cents,
            vibrato_rate_hz,
        )
    )
    count = _splice(pattern, PITCH, start, end, data)
    return {"field": PITCH, "cleared": clear, "samples": count, "start_tick": start, "end_tick": end}


def edit_vocals(
    pattern: Any,
    params: dict[str, Points],
    start_beat: float | None,
    end_beat: float | None,
    interpolation: Interpolation,
) -> dict[str, Any]:
    if not params or set(params).difference(VOCAL_FIELDS):
        raise ValueError(f"select one or more editable raw fields: {', '.join(VOCAL_FIELDS)}")
    start, end = _interval(pattern, start_beat, end_beat)
    counts = {}
    for field, points in params.items():
        if points == [] and start_beat is None and end_beat is None:
            del getattr(pattern, field)[:]
            counts[field] = 0
        else:
            data = () if points == [] else samples(points, start, end, interpolation)
            counts[field] = _splice(pattern, field, start, end, data)
    return {"samples": counts, "start_tick": start, "end_tick": end}
