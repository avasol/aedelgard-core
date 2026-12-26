"""write_file puts on disk exactly the text it was given.

Python's text mode turned every LF into CRLF on Windows, so a shell script
written there would not run on Linux and the reported size was wrong. The
Linux gate cannot see that by itself, so the default is simulated here.
"""
from __future__ import annotations

import asyncio
import io

import pytest

from harness import tools


@pytest.fixture(params=["as here", "as on Windows"])
def platform_newlines(request, monkeypatch):
    if request.param == "as on Windows":
        real = io.open

        def windows_open(file, mode="r", buffering=-1, encoding=None, errors=None, newline=None, *a, **k):
            if newline is None and "b" not in mode and "w" in mode:
                newline = "\r\n"
            return real(file, mode, buffering, encoding, errors, newline, *a, **k)
        monkeypatch.setattr(io, "open", windows_open)


@pytest.mark.parametrize("text", ["#!/bin/sh\necho hi\n", "kept\r\nas given\r\n", "no end"])
def test_the_bytes_on_disk_are_the_text_given(tmp_path, text, platform_newlines):
    path = tmp_path / "run.sh"
    out = asyncio.run(tools.execute_tool("write_file", {"path": str(path), "content": text}))
    assert path.read_bytes() == text.encode("utf-8")
    assert f"Written {path.stat().st_size} bytes" in out
