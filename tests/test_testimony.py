"""THE TESTIMONY — the body's auto-generated per-machine self-manifest.

Guards: content carries the observable truths; secret VALUES never appear;
the file overwrites on each write; it is excluded from identity sync (a
desktop and laptop sharing one mind each keep their own body's truth).
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from harness import testimony


def test_compose_carries_the_observable_truths(monkeypatch):
    monkeypatch.setenv("AEDELGARD_BODY_VERSION", "v9.9.9")
    monkeypatch.setenv("AGENT_PROVIDER", "aedelgard")
    monkeypatch.setenv("AGENT_MODEL", "test-model-1")
    monkeypatch.setenv("TOWER_PORT", "8123")
    text = testimony.compose()
    assert "v9.9.9" in text
    assert "aedelgard" in text
    assert "test-model-1" in text
    assert "127.0.0.1:8123" in text
    assert "auto-generated" in text
    assert "Does NOT Have" in text  # the negative-space clause


def test_secret_values_never_leak(monkeypatch):
    """Key VARIABLES may shape behaviour; their VALUES must appear nowhere."""
    secret = "sk-ant-EXTREMELY-SECRET-VALUE-12345"
    monkeypatch.setenv("ANTHROPIC_API_KEY", secret)
    monkeypatch.setenv("AEDELGARD_AEDK", "aedk-ALSO-SECRET-98765")
    monkeypatch.setenv("DISCORD_BOT_TOKEN", "discord-token-SECRET")
    text = testimony.compose()
    assert secret not in text
    assert "aedk-ALSO-SECRET-98765" not in text
    assert "discord-token-SECRET" not in text
    # presence may be described, value never:
    assert "enabled" in text  # discord face reported as enabled


def test_write_creates_and_overwrites(tmp_path, monkeypatch):
    monkeypatch.setenv("AEDELGARD_BODY_VERSION", "v1.0.0")
    p1 = testimony.write(tmp_path)
    assert p1 is not None and p1.name == "BODY.md"
    first = p1.read_text(encoding="utf-8")
    assert "v1.0.0" in first
    monkeypatch.setenv("AEDELGARD_BODY_VERSION", "v2.0.0")
    p2 = testimony.write(tmp_path)
    second = p2.read_text(encoding="utf-8")
    assert "v2.0.0" in second and "v1.0.0" not in second


def test_write_never_raises_on_bad_dir():
    # a path that cannot be a directory (a file stands in the way)
    import tempfile
    with tempfile.NamedTemporaryFile() as f:
        assert testimony.write(Path(f.name) / "config") is None


def test_testimony_is_not_identity_syncable():
    """Per-machine truth must never overwrite another body's via the vault.

    (Read as text: the local packaging/ dir collides with the pip module of
    the same name, so importing it here is unreliable — same technique as
    test_kept_dawn.)"""
    src = (Path(__file__).resolve().parents[1]
           / "packaging" / "common" / "identity_sync.py").read_text(encoding="utf-8")
    import re
    m = re.search(r"SYNCABLE\s*=\s*\(([^)]*)\)", src)
    assert m, "SYNCABLE whitelist not found"
    assert testimony.TESTIMONY_NAME not in m.group(1)


def test_install_mode_source_here():
    mode, desc = testimony._install_mode()
    assert mode in ("source", "docker")
    assert desc


def test_boot_writes_testimony(tmp_path, monkeypatch):
    """build_agent regenerates BODY.md before the mind first speaks."""
    import unittest.mock as um
    with um.patch("harness.boot.GaladrielAgent", create=True), \
         um.patch("harness.agent.GaladrielAgent") as A, \
         um.patch("harness.scheduler.Scheduler"), \
         um.patch("harness.job_watcher.JobWatcher"):
        A.return_value.model = "m"
        from harness.boot import build_agent
        cfg = tmp_path / "config"
        mem = tmp_path / "memory"
        cfg.mkdir(); mem.mkdir()
        build_agent(str(cfg), str(mem), str(tmp_path))
        assert (cfg / "BODY.md").exists()
