"""Fixture for tests/test_channel_stderr.py: writes a marker to stderr, then
behaves exactly like channel_echo.py."""
import runpy
import sys
from pathlib import Path

sys.stderr.write("STDERR-MARKER channel woke\n")
sys.stderr.flush()
runpy.run_path(str(Path(__file__).with_name("channel_echo.py")), run_name="__main__")
