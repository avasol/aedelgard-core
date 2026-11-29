"""THE STAGED UPDATE (2026-10-23): the live mind swap cannot rename a running
mind dir on Windows.

A directory with open handles cannot be renamed on Windows, so renaming `mind`
-> `mind.old` while the body is running fails every time ([WinError 32]).
Field report (a Windows body, 2026-10-23): the tray's live update died with
WinError 32 and then said "Update check failed (offline?)" though the network
was fine.

The fix: the tray STAGES the verified new mind to `mind.next` while the body
runs (a plain write, no rename of anything in use), and the body APPLIES it at
the next launch — before the mind is imported. Rollback is preserved: on a
failed apply the old `mind` is restored and the stage is kept for the next boot.
"""
import hashlib
import importlib.util
import io
import json
import zipfile
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
SRC = (REPO / "packaging" / "common" / "body_launch.py").read_text(encoding="utf-8")


def _load():
    spec = importlib.util.spec_from_file_location(
        "body_launch_staged", REPO / "packaging" / "common" / "body_launch.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _mind_zip():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("harness/agent.py", "# new mind\n")
    return buf.getvalue()


@pytest.fixture()
def upd(tmp_path, monkeypatch):
    mod = _load()
    monkeypatch.setattr(mod, "user_data_dir", lambda: tmp_path)
    mind = tmp_path / "mind"
    mind.mkdir()
    (mind / ".version").write_text("1.0.0", encoding="utf-8")
    (mind / "old.py").write_text("# old mind\n", encoding="utf-8")
    return mod, tmp_path


def _serve(monkeypatch, mod, manifest, payload=b""):
    import urllib.request

    def fake(url, timeout=None):
        return _Resp(json.dumps(manifest).encode() if url.endswith("manifest.json") else payload)

    monkeypatch.setattr(urllib.request, "urlopen", fake)


# ── staging: the live mind is NEVER touched while the body runs ─────────────
def test_update_stages_to_mind_next_and_leaves_the_live_mind_alone(upd, monkeypatch):
    mod, root = upd
    z = _mind_zip()
    _serve(monkeypatch, mod, {"version": "2.0.0", "url": "https://x/mind.zip",
                              "sha256": hashlib.sha256(z).hexdigest()}, z)
    staged, note = mod._perform_mind_update()
    assert staged == "2.0.0"
    assert "restart" in note.lower()
    # The live mind is untouched — no rename of anything in use:
    assert (root / "mind" / ".version").read_text(encoding="utf-8") == "1.0.0"
    assert (root / "mind" / "old.py").exists()
    # The new mind is staged, verified and ready for the next boot:
    assert (root / "mind.next" / ".version").read_text(encoding="utf-8") == "2.0.0"
    assert (root / "mind.next" / "harness" / "agent.py").exists()
    assert not (root / "mind.tmp").exists()


def test_bad_checksum_is_refused_and_live_mind_untouched(upd, monkeypatch):
    mod, root = upd
    _serve(monkeypatch, mod, {"version": "2.0.0", "url": "https://x/m.zip",
                              "sha256": "0" * 64}, _mind_zip())
    staged, note = mod._perform_mind_update()
    assert staged is None and "integrity" in note
    assert (root / "mind" / ".version").read_text(encoding="utf-8") == "1.0.0"
    assert not (root / "mind.next").exists()


def test_already_latest_says_so(upd, monkeypatch):
    mod, _ = upd
    _serve(monkeypatch, mod, {"version": "1.0.0"})
    staged, note = mod._perform_mind_update()
    assert staged is None and "Already on the latest Mind (1.0.0)" in note


def test_failure_names_the_real_cause_not_a_false_offline(upd, monkeypatch):
    """Defect 2: the tray said 'offline?' when the network was fine."""
    mod, _ = upd
    import urllib.request

    def boom(url, timeout=None):
        raise ValueError("manifest names no url")

    monkeypatch.setattr(urllib.request, "urlopen", boom)
    staged, note = mod._perform_mind_update()
    assert staged is None
    assert "offline" not in note.lower()
    assert "manifest names no url" in note


# ── applying: at boot, before the mind is imported ──────────────────────────
def test_apply_staged_swaps_in_place_and_discards_the_rollback(upd, monkeypatch):
    mod, root = upd
    nx = root / "mind.next"
    (nx / "harness").mkdir(parents=True)
    (nx / ".version").write_text("2.0.0", encoding="utf-8")
    (nx / "harness" / "agent.py").write_text("# new\n", encoding="utf-8")
    applied = mod._apply_staged_mind()
    assert applied == "2.0.0"
    assert (root / "mind" / ".version").read_text(encoding="utf-8") == "2.0.0"
    assert (root / "mind" / "harness" / "agent.py").exists()
    assert not (root / "mind.next").exists()
    assert not (root / "mind.old").exists()


def test_apply_staged_is_a_noop_when_nothing_staged(upd, monkeypatch):
    mod, root = upd
    assert mod._apply_staged_mind() is None
    assert (root / "mind" / ".version").read_text(encoding="utf-8") == "1.0.0"


def test_apply_staged_rolls_back_on_failure_and_keeps_the_stage(upd, monkeypatch):
    mod, root = upd
    nx = root / "mind.next"
    nx.mkdir()
    (nx / ".version").write_text("2.0.0", encoding="utf-8")
    real = Path.rename

    def flaky(self, target):
        if self.name == "mind.next":
            raise PermissionError("locked")
        return real(self, target)

    monkeypatch.setattr(Path, "rename", flaky)
    applied = mod._apply_staged_mind()
    assert applied is None
    assert (root / "mind" / ".version").read_text(encoding="utf-8") == "1.0.0"  # old mind restored
    assert nx.exists()  # the stage is kept for the next boot


def test_apply_staged_discards_a_stale_or_equal_stage(upd, monkeypatch):
    mod, root = upd
    nx = root / "mind.next"
    nx.mkdir()
    (nx / ".version").write_text("1.0.0", encoding="utf-8")  # equal, not newer
    assert mod._apply_staged_mind() is None
    assert not (root / "mind.next").exists()  # stale stage discarded
    assert (root / "mind" / ".version").read_text(encoding="utf-8") == "1.0.0"


# ── ordering: the swap happens at boot, before the mind is imported ─────────
def test_apply_runs_at_boot_before_the_mind_is_imported():
    call = SRC.index("\n    _apply_staged_mind()")
    assert call < SRC.index("import main as harness_main")
    assert call < SRC.index("data_dir = prepare_environment(")
