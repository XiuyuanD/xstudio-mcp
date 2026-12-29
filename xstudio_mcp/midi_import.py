"""Read a single vocal line from a Standard MIDI File without loading X Studio."""

from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass

import mido

from .model import TICKS_PER_BEAT, NoteSpec


@dataclass
class MidiMelody:
    track_index: int
    ppq: int
    notes: list[NoteSpec]
    duration: int
    tempos: dict[int, int]  # absolute tick -> BPM * 100
    meters: dict[int, tuple[int, int]]  # bar index -> numerator, denominator
    trimmed: int
    dropped: int


def _ticks(position: int, ppq: int) -> int:
    # Round absolute endpoints once, including exact half ticks.
    return (position * TICKS_PER_BEAT + ppq // 2) // ppq


def _timing(tracks: list[mido.MidiTrack], ppq: int) -> tuple[dict[int, int], dict[int, tuple[int, int]]]:
    tempo_events: dict[int, int] = {}
    signatures: dict[int, tuple[int, int]] = {}
    for track in tracks:
        position = 0
        for event in track:
            position += event.time
            if event.type == "set_tempo":
                if event.tempo <= 0:
                    raise ValueError("invalid MIDI tempo")
                tempo_events[position] = round(mido.tempo2bpm(event.tempo) * 100)
            elif event.type == "time_signature":
                if event.numerator <= 0 or not 1 <= event.denominator <= 2**31 - 1:
                    raise ValueError("invalid MIDI time signature")
                signatures[position] = (event.numerator, event.denominator)

    tempos = {0: 12000} if tempo_events else {}
    for tick, value in sorted(tempo_events.items()):
        tempos[_ticks(tick, ppq)] = value

    # SongBeat.pos counts bars. Test boundaries in source PPQ before rounding.
    meters = {0: (4, 4)} if signatures else {}
    previous = bar = 0
    numerator, denominator = 4, 4
    for tick, meter in sorted(signatures.items()):
        if tick and meter == (numerator, denominator):
            continue
        bars, remainder = divmod((tick - previous) * denominator, ppq * numerator * 4)
        if remainder:
            raise ValueError(f"MIDI meter change at tick {tick} is mid-bar; use sync_tempo=false")
        bar += bars
        meters[bar] = meter
        numerator, denominator = meter
        previous = tick
    return tempos, meters


def _melody(track: mido.MidiTrack, ppq: int) -> tuple[list[NoteSpec], int, int, int]:
    active: dict[tuple[int, int], deque[NoteSpec]] = defaultdict(deque)
    notes: list[NoteSpec] = []
    position = trimmed = dropped = 0
    for event in track:
        position += event.time
        if event.type not in ("note_on", "note_off"):
            continue
        pending = active[event.channel, event.note]
        tick = _ticks(position, ppq)
        if event.type == "note_on" and event.velocity:
            # Keep pending releases even for a discarded or shortened attack.
            if notes and notes[-1].start_pos == tick:
                notes.pop()
                dropped += 1
            note = NoteSpec(lyric="啦", key_index=event.note, start_pos=tick, width_pos=0)
            pending.append(note)
            notes.append(note)
        elif pending:
            note = pending.popleft()
            note.width_pos = max(1, tick - note.start_pos)

    if not notes:
        raise ValueError("selected MIDI track contains no notes")
    duration = _ticks(position, ppq)
    for i, note in enumerate(notes):
        if not note.width_pos:
            if duration <= note.start_pos:
                raise ValueError(f"missing MIDI note-off at end of track for key {note.key_index}")
            note.width_pos = duration - note.start_pos
        if i + 1 < len(notes):
            gap = notes[i + 1].start_pos - note.start_pos
            if note.width_pos > gap:
                note.width_pos = gap
                trimmed += 1
    return notes, max(duration, notes[-1].start_pos + notes[-1].width_pos), trimmed, dropped


def read_midi(
    midi_path: str,
    track_index: int | None = None,
    lyrics: str | list[str] | None = None,
    sync_tempo: bool = True,
) -> MidiMelody:
    try:
        midi = mido.MidiFile(midi_path)
    except FileNotFoundError:
        raise
    except (EOFError, OSError, ValueError, IndexError) as exc:
        raise ValueError(f"cannot read MIDI file: {exc or 'invalid data'}") from exc
    ppq = midi.ticks_per_beat
    if ppq <= 0:
        raise ValueError("a positive MIDI PPQ is required; SMPTE time division is unsupported")
    if track_index is None:
        track_index = next(
            (
                i
                for i, track in enumerate(midi.tracks)
                if any(msg.type == "note_on" and msg.velocity for msg in track)
            ),
            None,
        )
        if track_index is None:
            raise ValueError("MIDI file contains no notes")
    if not 0 <= track_index < len(midi.tracks):
        raise ValueError(f"track_index {track_index} out of range for {len(midi.tracks)} MIDI tracks")

    track = midi.tracks[track_index]
    notes, duration, trimmed, dropped = _melody(track, ppq)
    if isinstance(lyrics, str):
        tokens = [char for char in lyrics if not char.isspace()]
    else:
        tokens = lyrics or []
    for note, token in zip(notes, tokens):
        note.lyric = token.strip() or "啦"

    # Type 2 tracks are independent sequences, unlike a type 1 conductor track.
    sources = [track] if midi.type == 2 else midi.tracks
    tempos, meters = _timing(sources, ppq) if sync_tempo else ({}, {})
    return MidiMelody(track_index, ppq, notes, duration, tempos, meters, trimmed, dropped)
