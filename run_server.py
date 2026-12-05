# -*- coding: utf-8 -*-
"""Launcher for the X Studio MCP server (stdio transport).

Point your MCP client at this file::

    {"command": "<python.exe>", "args": ["D:\\aaa\\xstudio-mcp\\run_server.py"]}
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from xstudio_mcp.server import main  # noqa: E402

if __name__ == "__main__":
    main()
