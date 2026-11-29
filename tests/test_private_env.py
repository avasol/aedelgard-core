"""THE PRIVATE ENV — acceptance tests (written before the change).

Field finding (crossing rehearsal 2026-10-12): the body's .env on Linux was
-rw-r--r-- (0644) while holding AEDELGARD_AEDK and provider keys, readable by
every local user. local_keyring.write_config already chmods 0600; the other
three writers did not. Fix: one helper, harness.keyring.write_private(path,
text), creates/rewrites the file owner-only (0600) and every .env writer uses it.
"""
import os
import stat
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
posix = pytest.mark.skipif(sys.platform == "win32", reason="POSIX modes")


def _mode(p):
    return stat.S_IMODE(os.stat(p).st_mode)


@posix
def test_write_private_new_file_is_0600(tmp_path):
    from harness.keyring import write_private
    p = tmp_path / ".env"
    write_private(p, "A=1\n")
    assert p.read_text() == "A=1\n"
    assert _mode(p) == 0o600


@posix
def test_write_private_tightens_an_existing_0644(tmp_path):
    from harness.keyring import write_private
    p = tmp_path / ".env"
    p.write_text("old\n")
    os.chmod(p, 0o644)
    write_private(p, "new\n")
    assert p.read_text() == "new\n"
    assert _mode(p) == 0o600


@posix
def test_rewrite_env_leaves_the_file_owner_only(tmp_path):
    from harness import keyring as kr
    p = tmp_path / ".env"
    p.write_text("TOWER_PORT=8080\n")
    os.chmod(p, 0o644)
    kr.rewrite_env(p, {}, "aedk_test", "https://hq.example")
    assert "AEDELGARD_AEDK=aedk_test" in p.read_text()
    assert _mode(p) == 0o600


@posix
def test_boot_healing_upsert_is_owner_only(tmp_path):
    from harness.boot_healing import _upsert_env_file
    p = tmp_path / ".env"
    _upsert_env_file(p, {"A": "1"})
    assert _mode(p) == 0o600
    os.chmod(p, 0o644)
    _upsert_env_file(p, {"B": "2"})
    assert "B=2" in p.read_text() and _mode(p) == 0o600


def test_every_env_writer_uses_the_helper():
    app = (ROOT / "tower" / "app.py").read_text(encoding="utf-8")
    i = app.index("other lines. The env file is the body's own local config.")
    assert "write_private(" in app[i:i + 1200]
    heal = (ROOT / "harness" / "boot_healing.py").read_text(encoding="utf-8")
    j = heal.index("def _upsert_env_file")
    body = heal[j:j + 1800]
    assert "write_private(" in body and ".write_text(" not in body
