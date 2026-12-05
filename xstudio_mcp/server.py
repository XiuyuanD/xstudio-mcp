# -*- coding: utf-8 -*-
"""MCP server for NetEase Cloud Music X Studio.

Exposes the app's authoring surface as tools: pick a singer, write lyrics and
notes, set tempo/meter, synthesize through the app, play, and export audio.

Run::

    python -m xstudio_mcp.server          # stdio transport

Design contract (see README): project files are the source of truth for musical
data; the running app is used only for synthesis, playback and export.
"""
from __future__ import annotations

import os
from typing import Any, Iterable

from mcp.server.mcpserver import MCPServer

from . import model, service
from .ui import XStudioError

server = MCPServer(
    name="xstudio",
    title="X Studio",
    version="1.0.0",
    instructions=(
        "Control NetEase Cloud Music X Studio (网易云音乐 X Studio), an AI singing "
        "synthesizer. Workflow: xstudio_compose (or create_project/set_notes) writes a "
        ".svip3 project and opens it in the app, then xstudio_export renders audio. "
        "Positions are in beats (1 beat = 480 ticks internally). Pitches use note names "
        "like 'C4'/'F#5' or MIDI numbers. Call xstudio_list_singers before choosing a "
        "voice. xstudio_screenshot lets you visually verify the piano roll."
    ),
)


def _wrap(fn, *args, **kwargs) -> dict[str, Any]:
    """Run a service call and convert failures into structured tool output."""
    try:
        return fn(*args, **kwargs)
    except (ValueError, FileNotFoundError, XStudioError) as exc:
        return {"ok": False, "error": str(exc)}
    except Exception as exc:  # noqa: BLE001 - tools must never crash the server
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


# --------------------------------------------------------------------- status
@server.tool(description="Report whether X Studio is running, which project is open, "
                         "visible dialogs, the last status message, and catalog size.")
def xstudio_status() -> dict[str, Any]:
    return _wrap(service.status)


@server.tool(description="List the available AI singers (name -> id/colour) that can be "
                         "assigned to tracks.")
def xstudio_list_singers() -> dict[str, Any]:
    catalog = service.singers()
    return {
        "ok": True,
        "count": len(catalog),
        "singers": [{"name": name, "id": meta["id"], "color": meta.get("color")}
                    for name, meta in catalog.items()],
        "default": model.DEFAULT_SINGER_NAME,
    }


# -------------------------------------------------------------------- authoring
@server.tool(description=(
    "Create a .svip3 project file. Each track needs a singer and either explicit "
    "notes [{lyric, pitch, beat, beats, tone}] or lyrics+melody. Optionally opens it "
    "in the app so it becomes audible/exportable."
))
def xstudio_create_project(
    path: str,
    tracks: list[dict[str, Any]] | None = None,
    bpm: float = 120.0,
    beats: str = "4/4",
    tone: str = "-",
    bars: int = 8,
    open_in_app: bool = True,
) -> dict[str, Any]:
    def run() -> dict[str, Any]:
        info = service.create_project(path, tracks or [], bpm=bpm, beats=beats,
                                      tone=tone, bars=bars)
        result: dict[str, Any] = {"ok": True, "created": os.path.abspath(path), "project": info}
        if open_in_app:
            result["opened"] = service.open_project(path)
        return result

    return _wrap(run)


@server.tool(description=(
    "One-shot song sketch: lyrics string + melody (e.g. 'C4 D4 E4 F4') + rhythm in "
    "beats -> writes the project, opens it, ready for export. Spaces in the lyrics "
    "group syllables; every other character is one note."
))
def xstudio_compose(
    path: str,
    lyrics: str,
    melody: str = "C4",
    rhythm: str | None = None,
    singer: str | None = None,
    bpm: float = 120.0,
    beats: str = "4/4",
    tone: str = "-",
    start_beat: float = 0.0,
    bars: int = 0,
    open_in_app: bool = True,
) -> dict[str, Any]:
    def run() -> dict[str, Any]:
        notes = service.compose_notes(lyrics, melody, rhythm, start_beat)
        track = service.build_track("", singer, notes)
        num, _, den = beats.partition("/")
        per_bar = model.ticks_per_bar(int(num or 4), int(den or 4))
        spec_bars = bars or max(1, -(-max(n.start_pos + n.width_pos for n in notes) // per_bar))
        info = service.create_project(
            path,
            [{"name": track.name, "singer": singer, "notes": [
                {"lyric": n.lyric, "pitch": n.key_index,
                 "beat": n.start_pos / model.TICKS_PER_BEAT,
                 "beats": n.width_pos / model.TICKS_PER_BEAT}
                for n in notes]}],
            bpm=bpm, beats=beats, tone=tone, bars=spec_bars,
        )
        result: dict[str, Any] = {
            "ok": True, "created": os.path.abspath(path), "note_count": len(notes),
            "singer": track.name, "bpm": bpm, "project": info,
        }
        if open_in_app:
            result["opened"] = service.open_project(path)
        return result

    return _wrap(run)


@server.tool(description="Open a .svip3 project in the app. Reopening the active project "
                         "forces a reload so on-disk edits become visible.")
def xstudio_open_project(path: str, force_reload: bool = True,
                         on_unsaved: str = "save") -> dict[str, Any]:
    return _wrap(service.open_project, path, force_reload=force_reload, on_unsaved=on_unsaved)


@server.tool(description=(
    "Decode a .svip3 project: tempo, meter (with beats_per_bar and duration in beats), "
    "tracks, singers, notes (positions in beats). Set include_notes=False for long "
    "scores to get counts only."
))
def xstudio_project_info(path: str, include_notes: bool = True) -> dict[str, Any]:
    return _wrap(lambda: {"ok": True,
                          "project": service.read_project(path, include_notes=include_notes)})


@server.tool(description=(
    "Replace or append notes on one track of an existing project. Pass either explicit "
    "notes [{lyric, pitch, beat, beats}] or plain lyrics plus a melody string. Writes "
    "the file; call xstudio_open_project afterwards to refresh the app."
))
def xstudio_set_notes(
    path: str,
    notes: list[dict[str, Any]] | None = None,
    lyrics: str | None = None,
    melody: str | None = None,
    rhythm: str | None = None,
    track_index: int = 0,
    pattern_index: int = 0,
    mode: str = "replace",
    start_beat: float = 0.0,
) -> dict[str, Any]:
    def run() -> dict[str, Any]:
        if lyrics:
            payload: Any = lyrics
        elif notes:
            payload = notes
        else:
            raise ValueError("provide either notes or lyrics")
        info = service.set_notes(path, payload, track_index=track_index,
                                 pattern_index=pattern_index, mode=mode,
                                 start_beat=start_beat, melody=melody, rhythm=rhythm)
        return {"ok": True, "project": info}

    return _wrap(run)


@server.tool(description="Append an empty singing track with the given singer.")
def xstudio_add_track(path: str, singer: str | None = None, name: str = "") -> dict[str, Any]:
    return _wrap(lambda: {"ok": True, "project": service.add_track(path, singer, name)})


@server.tool(description="Delete a track by index.")
def xstudio_remove_track(path: str, track_index: int) -> dict[str, Any]:
    return _wrap(lambda: {"ok": True, "project": service.remove_track(path, track_index)})


@server.tool(description="Set tempo (bpm), time signature ('4/4') and/or key tone ('-', "
                         "'C', 'G#'...) of a project file.")
def xstudio_set_tempo(path: str, bpm: float | None = None, beats: str | None = None,
                      tone: str | None = None) -> dict[str, Any]:
    return _wrap(lambda: {"ok": True, "project": service.set_tempo(path, bpm, beats, tone)})


# ----------------------------------------------------------------------- output
@server.tool(description=(
    "Synthesize and export the open project to an audio file. The app must have the "
    "project open (pass project=... to open it first). format: mp3/wav/aac, channels: "
    "mono/stereo, scope: all/selection. ai_label=True (default) keeps the app's AI "
    "provenance mark; False selects the app's unlabeled variant and is the caller's "
    "responsibility."
))
def xstudio_export(
    output: str,
    format: str | None = None,
    bitrate: str = "192k bps",
    sample_rate: str = "48.000 kHz",
    channels: str = "stereo",
    scope: str = "all",
    ai_label: bool = True,
    project: str | None = None,
    timeout_seconds: float = 300.0,
) -> dict[str, Any]:
    return _wrap(service.export, output, fmt=format, bitrate=bitrate,
                 sample_rate=sample_rate, channels=channels, scope=scope,
                 ai_label=ai_label, project=project, timeout=timeout_seconds)


@server.tool(description="Start or resume playback of the open project.")
def xstudio_play() -> dict[str, Any]:
    return _wrap(service.play)


@server.tool(description="Stop playback.")
def xstudio_stop() -> dict[str, Any]:
    return _wrap(service.stop)


@server.tool(description="Save the open project in place (no file dialog).")
def xstudio_save() -> dict[str, Any]:
    return _wrap(service.save)


@server.tool(description="Capture the app window to a PNG so you can inspect the piano "
                         "roll. region: full/piano/track/singer.")
def xstudio_screenshot(path: str, region: str = "full") -> dict[str, Any]:
    return _wrap(service.screenshot, path, region)


def main() -> None:
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
