# Notice

`xstudio-mcp` is an **unofficial, community-built interoperability tool**. It is
not affiliated with, endorsed by, or supported by NetEase, Inc. or the authors of
NetEase Cloud Music X Studio.

## What this repository does and does not contain

This project contains **no code, no binaries, and no assets from X Studio**. It
ships only Python that reads and writes the **user's own** project files, plus
automation that operates the **user's own** installed copy of the application.

Two things are deliberately *not* bundled:

1. **The protobuf schema descriptors.** They are embedded inside the X Studio
   executable. The server recovers them from the locally installed copy at first
   run and caches the result under `%LOCALAPPDATA%\xstudio-mcp\descriptors.bin`.
   Nothing derived from the vendor's binary is redistributed here.
2. **Singer catalog assets.** `xstudio_mcp/data/singers.json` holds only
   name → id → colour triples observed in the application's own sidebar, which
   the tool needs in order to address a track. No artwork, audio or model data is
   included.

## Legal position

* Reading and writing a file format for interoperability is generally treated as
  permissible reverse engineering in many jurisdictions, but **you are responsible
  for complying with the license agreement of the software you installed** and
  with local law.
* The project does not bypass any copy protection, licensing check, or paywall. It
  drives the application's own public UI to synthesize and export. If you cannot
  legally run the application, you cannot use this tool.
* Reverse-engineered names such as "X Studio", "NetEase Cloud Music", and the
  names of individual virtual singers are trademarks of their owners and are used
  here only descriptively.

## Generated audio

Synthesized audio and exported files are produced by the vendor application under
its own terms. X Studio marks exported audio with an AI-provenance label; this
project **keeps that label by default** (`xstudio_export(ai_label=True)`). Turning
it off selects the application's own unlabeled variant and is entirely the
caller's responsibility — do not use it to misrepresent synthetic audio as a
human recording, and follow the disclosure rules that apply where you publish.

## Reporting a problem

If a rights holder believes this repository oversteps, please open an issue and it
will be addressed promptly.
