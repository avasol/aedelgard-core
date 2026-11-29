"""Wave 6 B5-docs acceptance test: honest docstring alignment in harness/thinking_preservation.py."""
from __future__ import annotations

from pathlib import Path


def test_b5_thinking_preservation_docstring_matches_drop_block_default():
    path = Path(__file__).resolve().parent.parent / "harness" / "thinking_preservation.py"
    text = path.read_text(encoding="utf-8")
    assert "dark by default" not in text.lower(), (
        "Docstring claims 'dark by default' while recovery_mode() defaults to 'drop_block'"
    )
    assert '``"error"`` (default)' not in text, (
        "recovery_mode() docstring claims '\"error\" (default)' while code defaults to 'drop_block'"
    )
