"""Acceptance tests for UTF-8 + LF integrity across palace_worker stdout and wake_up.md.

Guards against Windows locale-encoding corruption (cp1252 piped stdout decoded as
UTF-8 -> U+FFFD replacement characters) and double CRLF translation (\r\n from
worker + text-mode write_text -> \r\r\n in wake_up.md).
"""
from __future__ import annotations

import asyncio
import io
import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from harness import palace, palace_worker  # noqa: E402


def _create_utf8_palace_db(palace_dir: Path) -> Path:
    """Create a minimal Chroma SQLite palace with non-ASCII (Swedish + em-dash) drawers."""
    palace_dir.mkdir(parents=True, exist_ok=True)
    db_path = palace_dir / "chroma.sqlite3"
    conn = sqlite3.connect(str(db_path))
    cur = conn.cursor()
    cur.executescript(
        """
        CREATE TABLE collections (id TEXT PRIMARY KEY, name TEXT NOT NULL);
        CREATE TABLE segments (id TEXT PRIMARY KEY, collection TEXT NOT NULL);
        CREATE TABLE embeddings (
            id INTEGER PRIMARY KEY,
            segment_id TEXT NOT NULL,
            embedding_id TEXT NOT NULL
        );
        CREATE TABLE embedding_metadata (
            id INTEGER NOT NULL,
            key TEXT NOT NULL,
            string_value TEXT,
            int_value INTEGER,
            float_value REAL,
            bool_value INTEGER
        );
        """
    )
    cur.execute("INSERT INTO collections (id, name) VALUES ('col-1', 'mempalace_drawers')")
    cur.execute("INSERT INTO segments (id, collection) VALUES ('seg-1', 'col-1')")
    rows = [
        (1, "general", "doc1.md", "Avtalet förfaller på fredag — kör den vägen istället."),
        (2, "decisions", "doc2.md", "Återkommande påminnelse: överföring till ny plats."),
    ]
    for emb_id, room, source_file, doc in rows:
        cur.execute(
            "INSERT INTO embeddings (id, segment_id, embedding_id) VALUES (?, 'seg-1', ?)",
            (emb_id, f"emb-{emb_id}"),
        )
        for k, v in (
            ("chroma:document", doc),
            ("room", room),
            ("wing", "agent"),
            ("source_file", source_file),
            ("lifecycle_status", "active"),
        ):
            cur.execute(
                "INSERT INTO embedding_metadata (id, key, string_value) VALUES (?, ?, ?)",
                (emb_id, k, v),
            )
    conn.commit()
    conn.close()
    return db_path


def test_worker_stdout_writes_utf8_lf_even_on_cp1252_crlf_stream(tmp_path, monkeypatch):
    """palace_worker._stdout / run must emit UTF-8 + LF even when sys.stdout is cp1252 + CRLF."""
    palace_dir = tmp_path / "palace"
    _create_utf8_palace_db(palace_dir)

    raw = io.BytesIO()
    # Exact Windows piped stdout configuration: cp1252 encoding + \r\n newline translation.
    fake_stdout = io.TextIOWrapper(raw, encoding="cp1252", newline="\r\n")
    monkeypatch.setattr(sys, "stdout", fake_stdout)
    monkeypatch.setitem(sys.modules, "mempalace.cli", None)

    palace_worker.run({"args": ["wake-up"], "palace": str(palace_dir)})
    fake_stdout.flush()

    raw_bytes = raw.getvalue()
    assert b"\r" not in raw_bytes, f"unexpected CR in worker stdout bytes: {raw_bytes!r}"
    decoded = raw_bytes.decode("utf-8")  # strict UTF-8 — must not raise UnicodeDecodeError
    assert "\ufffd" not in decoded
    assert "förfaller" in decoded
    assert "kör den vägen" in decoded
    assert "Återkommande" in decoded


def test_worker_subprocess_emits_utf8_lf_under_cp1252_io_encoding(tmp_path):
    """Real palace_worker.py subprocess must emit strict UTF-8 + LF even under PYTHONIOENCODING=cp1252."""
    palace_dir = tmp_path / "palace"
    _create_utf8_palace_db(palace_dir)

    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "cp1252"
    env.pop("PYTHONUTF8", None)

    payload = json.dumps({"args": ["wake-up"], "palace": str(palace_dir)}).encode("utf-8")
    proc = subprocess.run(
        [sys.executable, str(ROOT / "harness" / "palace_worker.py")],
        input=payload,
        capture_output=True,
        env=env,
        timeout=30,
    )
    assert proc.returncode == 0, f"worker failed: {proc.stderr!r}"
    assert b"\r" not in proc.stdout, f"unexpected CR in subprocess stdout: {proc.stdout!r}"
    decoded = proc.stdout.decode("utf-8")  # strict UTF-8
    assert "\ufffd" not in decoded
    assert "förfaller" in decoded
    assert "kör den vägen" in decoded


def test_run_mempalace_passes_utf8_env_and_normalizes_crlf(monkeypatch):
    """_run_mempalace must pass PYTHONIOENCODING=utf-8 & PYTHONUTF8=1 and normalize CRLF to LF."""
    captured_env: dict[str, str] = {}

    class _FakeProc:
        returncode = 0

        def __init__(self, cmd, **kw):
            captured_env.update(kw.get("env") or {})

        def communicate(self, data):
            out = "Avtalet förfaller\r\nkör den vägen\r\n".encode("utf-8")
            err = "varning: överföring\r\n".encode("utf-8")
            return out, err

        def poll(self):
            return 0

        def wait(self):
            return 0

    monkeypatch.setattr(subprocess, "Popen", _FakeProc)
    rc, out, err = asyncio.run(palace._run_mempalace(["wake-up"], timeout=10))

    assert rc == 0
    assert captured_env.get("PYTHONIOENCODING") == "utf-8"
    assert captured_env.get("PYTHONUTF8") == "1"
    assert "\r" not in out
    assert "\r" not in err
    assert "förfaller\nkör den vägen\n" in out
    assert "överföring\n" in err


def test_refresh_wake_up_cache_preserves_utf8_and_lf_bytes(tmp_path, monkeypatch):
    """refresh_wake_up_cache(prefer_worker=True) writes strict UTF-8 with LF-only line endings."""
    data_root = tmp_path / "data"
    palace_dir = data_root / "palace"
    _create_utf8_palace_db(palace_dir)

    monkeypatch.setenv("MEMPALACE_PATH", str(palace_dir))
    monkeypatch.delenv("PALACE_WAKE_UP_FILE", raising=False)
    # Simulate an ambient non-UTF-8 encoding in parent env; _run_mempalace must override it.
    monkeypatch.setenv("PYTHONIOENCODING", "cp1252")
    monkeypatch.delenv("PYTHONUTF8", raising=False)

    ok = asyncio.run(palace.refresh_wake_up_cache(prefer_worker=True))
    assert ok is True

    wake_file = data_root / "wake_up.md"
    assert wake_file.is_file()
    raw = wake_file.read_bytes()
    assert b"\r" not in raw, f"CR found in wake_up.md bytes: {raw!r}"
    text = raw.decode("utf-8")
    assert "\ufffd" not in text
    assert "förfaller" in text
    assert "kör den vägen" in text
    assert "Återkommande" in text
