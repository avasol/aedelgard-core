"""An attachment must arrive with a name its receiver can open.

Found 2026-10-25: an image registered under a caption-like name (no suffix)
reached Discord as an extension-less file; the operator had to rename it to
.png by hand. The name is fixed where it crosses to the channel (scar S001:
verify the shape at the destination), from the record's own media_type.
"""
from pathlib import Path

import pytest

from harness import media

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("name, mt, want", [
    ("mock", "image/png", "mock.png"),
    ("20261025T093709_Readers_Digest_mock-up_2026-10-25", "image/png",
     "20261025T093709_Readers_Digest_mock-up_2026-10-25.png"),
    ("photo", "image/jpeg", "photo.jpg"),
    ("clip", "audio/mpeg", "clip.mp3"),
    ("card.png", "image/png", "card.png"),          # already right: untouched
    ("card.PNG", "image/png", "card.PNG"),          # case-insensitive match
    ("photo.jpeg", "image/jpeg", "photo.jpeg"),     # an accepted alias stays
    ("v1.2_notes", "image/png", "v1.2_notes.png"),  # a dot is not a suffix
    ("x.txt", "image/png", "x.txt.png"),            # wrong suffix: append
    ("thing", "application/x-unknown-zz", "thing"), # unknown type: unchanged
    ("thing", None, "thing"),
    ("", "image/png", "file.png"),
    (None, "image/png", "file.png"),
])
def test_attachment_name(name, mt, want):
    assert media.attachment_name(name, mt) == want


def test_channel_owner_uses_it_for_outgoing_attachments():
    src = (ROOT / "harness" / "channel_owners.py").read_text(encoding="utf-8")
    assert "attachment_name(" in src
    assert '"name": rec.get("name"),' not in src
