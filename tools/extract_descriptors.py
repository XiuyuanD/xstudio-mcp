#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Regenerate (or dump) the protobuf descriptors that X Studio embeds.

The MCP server does this automatically on first use; the CLI is for debugging and
for shipping a pre-built bundle to a user who cannot run the extraction (for
example when the app lives on another machine).

Examples
--------
Dump the recovered schema as text::

    python tools/extract_descriptors.py --dump

Write a bundle to an explicit path::

    python tools/extract_descriptors.py --out build/descriptors.bin
"""
from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from google.protobuf.descriptor_pb2 import FileDescriptorProto  # noqa: E402

from xstudio_mcp import paths, schema  # noqa: E402

TYPE_NAMES = {
    1: "double", 2: "float", 3: "int64", 4: "uint64", 5: "int32", 6: "fixed64",
    7: "fixed32", 8: "bool", 9: "string", 10: "group", 11: "message",
    12: "bytes", 13: "uint32", 14: "enum", 15: "sfixed32", 16: "sfixed64",
    17: "sint32", 18: "sint64",
}
LABELS = {1: "", 2: "optional ", 3: "repeated "}


def format_message(message, depth: int = 0) -> str:
    pad = "  " * depth
    lines = [f"{pad}message {message.name} {{\n"]
    for field in message.field:
        type_name = TYPE_NAMES.get(field.type, str(field.type))
        if field.type in (11, 14):
            type_name = field.type_name.lstrip(".")
        extra = f" = {field.number}"
        if field.default_value:
            extra += f" [default={field.default_value}]"
        lines.append(f"{pad}  {LABELS.get(field.label, '')}{type_name} {field.name}{extra};\n")
    for nested in message.nested_type:
        lines.append(format_message(nested, depth + 1))
    for enum in message.enum_type:
        values = ", ".join(f"{v.name}={v.number}" for v in enum.value)
        lines.append(f"{pad}  enum {enum.name} {{ {values} }}\n")
    lines.append(f"{pad}}}\n")
    return "".join(lines)


def dump(bundle_path: str) -> str:
    out = []
    for blob in schema.load_bundle(bundle_path):
        descriptor = FileDescriptorProto()
        descriptor.ParseFromString(blob)
        out.append(f"\n=== {descriptor.name}  package={descriptor.package!r} "
                   f"syntax={descriptor.syntax!r} bytes={len(blob)} ===\n")
        for message in descriptor.message_type:
            out.append(format_message(message))
        for enum in descriptor.enum_type:
            values = ", ".join(f"{v.name}={v.number}" for v in enum.value)
            out.append(f"enum {enum.name} {{ {values} }}\n")
    return "".join(out)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--exe", help="path to the X Studio executable (default: auto-discover)")
    parser.add_argument("--out", help="write the bundle here instead of the cache")
    parser.add_argument("--dump", action="store_true", help="print the recovered schema as text")
    parser.add_argument("--force", action="store_true", help="rebuild even if a bundle already exists")
    args = parser.parse_args(argv)

    exe = args.exe or paths.find_exe()
    if not exe:
        print("error: X Studio not found; pass --exe or set XSTUDIO_EXE", file=sys.stderr)
        return 2

    target = args.out or schema.cache_path()
    if os.path.isfile(target) and not args.force and not args.dump:
        print(f"bundle already present: {target} (use --force to rebuild)")
    else:
        payload, count = schema.build_bundle(exe)
        os.makedirs(os.path.dirname(os.path.abspath(target)), exist_ok=True)
        with open(target, "wb") as handle:
            handle.write(payload)
        print(f"wrote {count} descriptors ({len(payload):,} bytes) -> {target}")

    if args.dump:
        print(dump(target))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
