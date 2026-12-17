"""THE SPILL (docs/SPEC_spill.md)."""
import asyncio
import hashlib
import os
import sqlite3
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from harness import spill

ROOT = Path(__file__).resolve().parent.parent


def _big(n=20000):
    lines = [f"line {i:05d} alpha" for i in range(n // 17 + 1)]
    return "\n".join(lines)[:n]


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv("AEDELGARD_SPILL", raising=False)
    monkeypatch.delenv("AEDELGARD_SPILL_THRESHOLD", raising=False)


def test_small_and_nonstr_unchanged(tmp_path):
    assert spill.maybe_spill(tmp_path, "short") == "short"
    blocks = [{"type": "image"}]
    assert spill.maybe_spill(tmp_path, blocks) is blocks
    assert not (tmp_path / "local" / "spill.sqlite3").exists()


def test_big_result_keeps_head_tail_handle(tmp_path):
    text = _big()
    sid = hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]
    out = spill.maybe_spill(tmp_path, text, tool="run_shell")
    assert out.startswith(text[:2000]) and out.endswith(text[-1500:])
    assert f"SPILL {sid}" in out and f"{len(text):,}" in out and "spill_read" in out
    assert len(out) < 4000
    assert (tmp_path / "local" / "spill.sqlite3").exists()


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX mode bits")
def test_store_is_private(tmp_path):
    spill.maybe_spill(tmp_path, _big())
    mode = os.stat(tmp_path / "local" / "spill.sqlite3").st_mode & 0o777
    assert mode == 0o600


def test_threshold_env_and_off_switch(tmp_path, monkeypatch):
    text = "x" * 7000
    assert "SPILL" in spill.maybe_spill(tmp_path, text)
    monkeypatch.setenv("AEDELGARD_SPILL_THRESHOLD", "8000")
    assert spill.maybe_spill(tmp_path, text) == text
    assert "SPILL" in spill.maybe_spill(tmp_path, text, threshold=100)
    monkeypatch.setenv("AEDELGARD_SPILL", "0")
    assert spill.maybe_spill(tmp_path, text, threshold=100) == text


def test_same_text_one_row(tmp_path):
    text = _big()
    spill.maybe_spill(tmp_path, text)
    spill.maybe_spill(tmp_path, text)
    assert spill.stats(tmp_path) == {"count": 1, "chars": len(text),
                                     "reads": 0, "read_spills": 0}


def test_never_raises(tmp_path):
    blocker = tmp_path / "local"
    blocker.write_text("not a dir")
    text = _big()
    assert spill.maybe_spill(tmp_path, text) == text
    assert spill.read(tmp_path, "abc").startswith("[spill] no spill abc")
    assert spill.stats(tmp_path) == {"count": 0, "chars": 0,
                                     "reads": 0, "read_spills": 0}


def test_read_slice_and_clamps(tmp_path):
    text = _big()
    sid = hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]
    spill.maybe_spill(tmp_path, text)
    out = spill.read(tmp_path, sid, offset=2000, length=500)
    head, body = out.split("\n", 1)
    assert head == f"[spill {sid} chars 2000-2500 of {len(text)}]"
    assert body == text[2000:2500]
    big = spill.read(tmp_path, sid, offset=-5, length=10**6)
    assert big.split("\n", 1)[1] == text[0:12000]
    assert spill.read(tmp_path, "000000000000").startswith("[spill] no spill 000000000000")


def test_read_find(tmp_path):
    text = _big()
    sid = hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]
    spill.maybe_spill(tmp_path, text)
    out = spill.read(tmp_path, sid, find="LINE 00042")
    assert "43: line 00042 alpha" in out
    assert "no line matches" in spill.read(tmp_path, sid, find="zebra")
    many = spill.read(tmp_path, sid, find="alpha")
    assert sum(1 for ln in many.splitlines() if ": line " in ln) == 200


def test_prune_by_age(tmp_path):
    spill.maybe_spill(tmp_path, _big())
    assert spill.prune(tmp_path, max_age_days=14, now=time.time()) == 0
    assert spill.prune(tmp_path, max_age_days=14, now=time.time() + 15 * 86400) == 1
    assert spill.stats(tmp_path)["count"] == 0


def test_store_is_not_part_of_the_mind(tmp_path):
    from harness import mind_sync
    (tmp_path / "memory").mkdir()
    (tmp_path / "memory" / "2026-10-26.md").write_text("x")
    spill.maybe_spill(tmp_path, _big())
    rels = [rel.as_posix() for _f, rel in mind_sync.iter_mind_files(tmp_path)]
    assert "memory/2026-10-26.md" in rels
    assert not any(r.startswith("local/") for r in rels)


# ── agent ─────────────────────────────────────────────────────────────────

def _agent(tmp_path):
    from harness import agent as ag
    a = object.__new__(ag.GaladrielAgent)
    (tmp_path / "memory").mkdir(exist_ok=True)
    a.memory = SimpleNamespace(memory_dir=str(tmp_path / "memory"))
    return a


def test_shape_spills_and_falls_back(tmp_path, monkeypatch):
    a = _agent(tmp_path)
    text = _big()
    out = a._shape_tool_result("run_shell", text, "t1", "tower")
    assert "SPILL" in out and len(out) < 4000
    assert a._shape_tool_result("run_shell", "ok", "t1", "tower") == "ok"
    img = [{"type": "image"}]
    assert a._shape_tool_result("look", img, "t1", "tower") is img
    monkeypatch.setenv("AEDELGARD_SPILL", "0")
    cut = a._shape_tool_result("run_shell", text, "t1", "tower")
    assert cut == text[:15000] + "\n...[truncated]"


def test_spill_read_is_never_spilled(tmp_path):
    a = _agent(tmp_path)
    text = "y" * 11000
    assert a._shape_tool_result("spill_read", text, "t1", "tower") == text


def test_loop_uses_shape():
    src = (ROOT / "harness" / "agent.py").read_text(encoding="utf-8")
    assert "self._shape_tool_result(" in src
    loop = src.split("THE VEIL: secrets never enter history", 1)[1][:3000]
    assert "result[:15000]" not in loop


# ── tool ──────────────────────────────────────────────────────────────────

def test_tool_defined_and_executes(tmp_path):
    from harness import tools
    names = [t["name"] for t in tools.visible_tool_definitions()]
    assert "spill_read" in names
    d = next(t for t in tools.TOOL_DEFINITIONS if t["name"] == "spill_read")
    assert d["input_schema"]["required"] == ["id"]
    assert set(d["input_schema"]["properties"]) >= {"id", "offset", "length", "find"}
    (tmp_path / "memory").mkdir()
    text = _big()
    sid = hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]
    spill.maybe_spill(tmp_path, text)
    mm = SimpleNamespace(memory_dir=str(tmp_path / "memory"))
    out = asyncio.run(tools.execute_tool("spill_read", {"id": sid, "offset": 0, "length": 100},
                                         memory_manager=mm))
    assert out.split("\n", 1)[1] == text[:100]


# ── per-model threshold, read-back log ────────────────────────────────────

def test_threshold_for_cached_brains(monkeypatch):
    assert spill.threshold_for("automatic") == 15000
    assert spill.threshold_for("none") is None
    assert spill.threshold_for("explicit_unwired") is None
    assert spill.threshold_for(None) is None
    monkeypatch.setenv("AEDELGARD_SPILL_THRESHOLD", "9000")
    assert spill.threshold_for("automatic") is None  # env always wins


def test_cached_threshold_never_exceeds_the_hard_cut():
    src = (ROOT / "harness" / "agent.py").read_text(encoding="utf-8")
    assert "len(result) > 15000" in src
    assert spill._CACHED_THRESHOLD <= 15000


def test_is_spilled():
    assert not spill.is_spilled("short")
    assert spill.is_spilled("head\n\n[SPILL 0c94358099d9] 5,000 chars")
    assert not spill.is_spilled("[SPILL] no spill abc")
    assert not spill.is_spilled(None)


def test_reads_are_logged_and_counted(tmp_path):
    a, b = _big(), _big(9000)
    sa = hashlib.sha256(a.encode("utf-8")).hexdigest()[:12]
    spill.maybe_spill(tmp_path, a)
    spill.maybe_spill(tmp_path, b)
    spill.read(tmp_path, sa, offset=2000)
    spill.read(tmp_path, sa, find="alpha")
    spill.read(tmp_path, "000000000000")  # unknown id: not a read-back
    st = spill.stats(tmp_path)
    assert st["count"] == 2 and st["reads"] == 2 and st["read_spills"] == 1
    conn = sqlite3.connect(str(tmp_path / "local" / "spill.sqlite3"))
    kinds = [r[0] for r in conn.execute("SELECT kind FROM reads ORDER BY rowid")]
    conn.close()
    assert kinds == ["page", "find"]


def test_prune_drops_old_reads(tmp_path):
    text = _big()
    sid = hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]
    spill.maybe_spill(tmp_path, text)
    spill.read(tmp_path, sid)
    spill.prune(tmp_path, max_age_days=14, now=time.time() + 15 * 86400)
    conn = sqlite3.connect(str(tmp_path / "local" / "spill.sqlite3"))
    assert conn.execute("SELECT COUNT(*) FROM reads").fetchone()[0] == 0
    conn.close()


def test_shape_uses_cached_threshold_from_aedelsten(tmp_path, monkeypatch):
    from harness import agent as ag
    a = _agent(tmp_path)
    a.model = "claude-opus-5-5"
    text = _big(12000)
    monkeypatch.setitem(ag._DISCOVERED_CACHING, "claude-opus-5-5", "automatic")
    assert a._shape_tool_result("run_shell", text, "t1", "tower") == text
    monkeypatch.setitem(ag._DISCOVERED_CACHING, "claude-opus-5-5", "none")
    assert "SPILL" in a._shape_tool_result("run_shell", text, "t1", "tower")
    a.model = "llama3.2:3b"  # not in the catalogue: the default
    assert "SPILL" in a._shape_tool_result("run_shell", text, "t1", "tower")


def test_shape_falls_back_to_prompt_anatomy_for_implicit_caching(tmp_path, monkeypatch):
    """When _DISCOVERED_CACHING has no entry (e.g. Aedelsten returned caching=None
    or discovery hasn't run), _shape_tool_result derives caching from
    prompt_anatomy so implicit-caching brains like gemini-4-neon use the
    15,000-char cached threshold instead of spilling at 4,500."""
    from harness import agent as ag
    monkeypatch.setattr(ag, "_DISCOVERED_CACHING", {})
    a = _agent(tmp_path)
    text = _big(12000)

    a.model = "gemini-4-neon"
    assert a._shape_tool_result("run_shell", text, "t1", "tower") == text

    a.model = "gpt-6.3-astra"
    assert a._shape_tool_result("run_shell", text, "t1", "tower") == text

    # Populated catalogue for an unrelated model must NOT block per-model fallback.
    ag._DISCOVERED_CACHING["unrelated-model"] = "none"
    a.model = "gemini-4-neon"
    assert a._shape_tool_result("run_shell", text, "t1", "tower") == text

    # Explicit _DISCOVERED_CACHING override for this model must still win.
    ag._DISCOVERED_CACHING["gemini-4-neon"] = "none"
    assert "SPILL" in a._shape_tool_result("run_shell", text, "t1", "tower")

    # Non-implicit model still falls back to the 4,500-char default.
    a.model = "llama3.2:3b"
    assert "SPILL" in a._shape_tool_result("run_shell", text, "t1", "tower")


def test_model_discovery_derives_caching_when_aedelsten_omits_it(monkeypatch):
    """_run_model_discovery derives caching via prompt_anatomy when an Aedelsten
    row has caching=None, while keeping an explicit caching string verbatim."""
    import io, json
    from harness import agent as ag

    payload = json.dumps({
        "models": [
            {"id": "gemini-4-neon", "provider": "google", "context_window": 1048576, "caching": None},
            {"id": "custom-uncached", "provider": "google", "context_window": 128000, "caching": "none"},
        ]
    }).encode()

    class _Resp(io.BytesIO):
        def __enter__(self): return self
        def __exit__(self, *a): return False

    for k in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(ag, "_DISCOVERY_DONE", False)
    monkeypatch.setattr(ag, "_DISCOVERED_CACHING", {})
    monkeypatch.setattr("urllib.request.urlopen", lambda *a, **kw: _Resp(payload))

    ag._run_model_discovery()

    assert ag._DISCOVERED_CACHING.get("gemini-4-neon") == "automatic"
    assert ag._DISCOVERED_CACHING.get("custom-uncached") == "none"
