# -*- coding: utf-8 -*-
"""Recover the project schema from the X Studio executable.

``.svip3`` is protobuf, and the app carries its own serialized
``FileDescriptorProto`` set inside the PE image (the C++ protobuf runtime needs
it for reflection). We do not redistribute those bytes: the bundle is rebuilt
from the user's own installed copy on first use and cached.

Wire format of the cache file (little endian)::

    u32 count
    count * (u32 length, bytes serialized FileDescriptorProto)

Scanning is deliberately strict: a descriptor starts with
``0A <len> "<name>.proto"`` and is walked field by field using the tags a
FileDescriptorProto may legally contain, so we never have to guess a length
from surrounding noise.
"""
from __future__ import annotations

import os
import struct
import sys

from google.protobuf.descriptor_pb2 import FileDescriptorProto

from . import paths

#: tag -> wire types a FileDescriptorProto field may use
_EXPECTED = {
    1: {2}, 2: {2}, 3: {2}, 4: {2}, 5: {2}, 6: {2}, 7: {2},
    8: {2}, 9: {2}, 10: {0}, 11: {0}, 12: {2}, 14: {0},
}
_ENV_VAR = "XSTUDIO_DESCRIPTORS"


def read_varint(data: bytes, index: int) -> tuple[int, int]:
    shift = value = 0
    while True:
        if index >= len(data):
            raise ValueError("truncated varint")
        byte = data[index]
        index += 1
        value |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return value, index
        shift += 7
        if shift > 63:
            raise ValueError("varint too long")


def scan_end(data: bytes, start: int) -> int:
    """End offset of the FileDescriptorProto that begins at ``start``."""
    index = start
    while index < len(data):
        tag, index = read_varint(data, index)
        field, wire = tag >> 3, tag & 7
        if field not in _EXPECTED or wire not in _EXPECTED[field]:
            return index - 1
        if wire == 0:
            _, index = read_varint(data, index)
        else:
            length, index = read_varint(data, index)
            if length < 0 or index + length > len(data):
                return index - 1
            index += length
    return index


def find_descriptors(data: bytes) -> list[int]:
    """Offsets of every serialized FileDescriptorProto in ``data``."""
    starts: list[int] = []
    cursor = 0
    while True:
        hit = data.find(b".proto", cursor)
        if hit < 0:
            break
        cursor = hit + 1
        end = hit + len(b".proto")
        begin = end
        while begin > 0 and 32 <= data[begin - 1] < 127:
            begin -= 1
        name_len = end - begin
        if name_len < 8 or begin < 2:
            continue
        if data[begin - 1] != name_len or data[begin - 2] != 0x0A:
            continue
        starts.append(begin - 2)
    return sorted(set(starts))


def build_bundle(exe_path: str) -> tuple[bytes, int]:
    """Walk the executable and serialize every descriptor into one bundle."""
    with open(exe_path, "rb") as handle:
        data = handle.read()
    blobs: list[bytes] = []
    seen: set[tuple[str, str]] = set()
    for start in find_descriptors(data):
        blob = data[start:scan_end(data, start)]
        descriptor = FileDescriptorProto()
        try:
            descriptor.ParseFromString(blob)
        except Exception:  # noqa: BLE001 - not a descriptor after all
            continue
        key = (descriptor.name, descriptor.package)
        if not descriptor.name or key in seen:
            continue
        seen.add(key)
        blobs.append(blob)
    if not blobs:
        raise RuntimeError(
            f"no protobuf descriptors found in {exe_path}; is this an X Studio build?"
        )
    out = bytearray(struct.pack("<I", len(blobs)))
    for blob in blobs:
        out += struct.pack("<I", len(blob)) + blob
    return bytes(out), len(blobs)


def cache_path() -> str:
    """Where the generated bundle lives for this user."""
    explicit = os.environ.get(_ENV_VAR)
    if explicit:
        return explicit
    checkout = os.path.join(os.path.dirname(os.path.abspath(__file__)), "proto", "descriptors.bin")
    if os.path.isfile(checkout):
        return checkout  # developer checkout with a pre-built bundle
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
    else:  # pragma: no cover - the app is Windows only
        base = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
    return os.path.join(base, "xstudio-mcp", "descriptors.bin")


def ensure_bundle() -> str:
    """Path to a usable bundle, generating it from the installed app if needed."""
    path = cache_path()
    if os.path.isfile(path) and os.path.getsize(path) > 8:
        return path
    exe = paths.require_exe()
    payload, count = build_bundle(exe)
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "wb") as handle:
        handle.write(payload)
    os.replace(tmp, path)
    print(f"[xstudio-mcp] recovered {count} proto descriptors from {exe}", file=sys.stderr)
    return path


def load_bundle(path: str | None = None) -> list[bytes]:
    """Parse a bundle back into the individual FileDescriptorProto bytes."""
    with open(path or ensure_bundle(), "rb") as handle:
        raw = handle.read()
    count = int.from_bytes(raw[:4], "little")
    cursor, blobs = 4, []
    for _ in range(count):
        length = int.from_bytes(raw[cursor:cursor + 4], "little")
        cursor += 4
        blobs.append(raw[cursor:cursor + length])
        cursor += length
    return blobs
