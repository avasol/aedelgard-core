"""Acceptance contract, part 2: the SecurityAdjudicator WIRED into the body.

Rulings (operator, 2026-11-06): (1) the key's home is a built-in extension
that declares the `typesafe` capability slot; (2) adopt Jev in SHADOW mode,
PREFLIGHT only; (3) enforcement is proposed only after 500 assessed commands
and an agreement report.

These tests drive the REAL paths: the real extension discovery and seeding,
the real agent tool loop (fake model, patched executor), and the real recipe
runner. The provider is always a fake: no network, no key leaves the test.
"""
import asyncio
import json
import shutil
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from harness import adjudicator as adj
from harness import capabilities
from harness import extensions as ex
from harness import reflex_arc as ra
from harness.adjudicator import Assessment

ROOT = Path(__file__).resolve().parent.parent
BUILTIN = ROOT / "extensions_builtin" / "aedelgard-adjudicator"
WIN = {"body_id": "b1", "os": "windows", "name": "desk"}
ENV = "AEDELGARD_KEY_TYPESAFE"


@pytest.fixture(autouse=True)
def _no_ambient_key(monkeypatch):
    monkeypatch.delenv(ENV, raising=False)


class Fake:
    name, model_version = "fake", "fake-1"

    def __init__(self):
        self.seen = []

    def assess(self, evidence):
        self.seen.append(evidence)
        return Assessment(provider="fake", model_version="fake-1",
                          action="allow", action_conf=0.9, risk=1,
                          injection=0.0, exfiltration=0.0, latency_ms=1)


def _rows(d: Path):
    if not d.exists():
        return []
    return [json.loads(l) for f in sorted(d.glob("*.jsonl"))
            for l in f.read_text(encoding="utf-8").splitlines() if l.strip()]


def _wait_rows(d: Path, n=1, timeout=4.0):
    deadline = time.monotonic() + timeout
    while len(_rows(d)) < n and time.monotonic() < deadline:
        time.sleep(0.05)
    return _rows(d)


# ── ruling 1: the key lives in a built-in extension's declared slot ─────

def test_builtin_package_is_a_valid_extension_declaring_typesafe(tmp_path):
    shutil.copytree(BUILTIN, tmp_path / "extensions" / "aedelgard-adjudicator")
    rec = next(r for r in ex.discover(tmp_path, body=WIN)
               if r["name"] == "aedelgard-adjudicator")
    assert rec["state"] == "awaiting_approval", rec.get("error")
    slots = rec["keyring_slots"]
    assert [s["slot"] for s in slots] == ["typesafe"]
    entry = slots[0]
    assert entry["get_url"].startswith("https://")
    why = entry["why"].lower()
    # the card must tell the truth about what leaves the machine
    assert "command" in why and ("retain" in why or "keep" in why)
    # it executes nothing: no tools, no routes, no MCP server
    manifest = json.loads((BUILTIN / "extension.json").read_text(encoding="utf-8"))
    contributes = manifest.get("contributes") or {}
    assert not contributes.get("tools") and not contributes.get("routes")
    assert "mcp" not in contributes


def test_seeded_builtin_is_enabled_but_dormant_without_a_key(tmp_path):
    ex.seed_builtin(tmp_path, body=WIN)
    rec = next(r for r in ex.discover(tmp_path, body=WIN)
               if r["name"] == "aedelgard-adjudicator")
    assert rec["state"] == "enabled", rec.get("error")
    assert rec["dormant"] == ["typesafe"]


def test_keys_page_accepts_the_typesafe_slot(tmp_path):
    # /api/keys builds its capability catalogue from exactly this call
    ex.seed_builtin(tmp_path, body=WIN)
    cards = capabilities.capability_cards(ex.discover(tmp_path, body=WIN), {})
    assert "typesafe" in {c["slot"] for c in cards}
    assert capabilities.env_var("typesafe") == ENV


def test_no_extension_or_no_key_means_no_provider(tmp_path):
    assert adj.active_provider(tmp_path, environ={ENV: "k"}) is None  # not seeded
    ex.seed_builtin(tmp_path, body=WIN)
    assert adj.active_provider(tmp_path, environ={}) is None          # no key


def test_extension_plus_key_yields_jev_pinned(tmp_path):
    ex.seed_builtin(tmp_path, body=WIN)
    p = adj.active_provider(tmp_path, environ={ENV: "k"})
    assert p is not None and p.name == "jev"
    assert p.model_version == "jev-1.13.0"


# ── the single entry point: preflight() ─────────────────────────────────

def test_preflight_without_provider_makes_no_call_and_writes_nothing(tmp_path):
    t0 = time.monotonic()
    assert adj.preflight("pip install x", "yellow", data_root=tmp_path,
                         environ={}) is None
    assert time.monotonic() - t0 < 0.2
    time.sleep(0.2)
    assert _rows(tmp_path / "memory" / "adjudicator") == []


def test_preflight_observes_in_shadow_into_the_data_roots_audit(tmp_path):
    fake = Fake()
    adj.preflight("pip install x", "yellow", data_root=tmp_path, provider=fake)
    rows = _wait_rows(tmp_path / "memory" / "adjudicator")
    assert len(rows) == 1
    assert rows[0]["mode"] == "shadow" and rows[0]["phase"] == "preflight"
    assert rows[0]["decision"] == "yellow"
    assert fake.seen and fake.seen[0].stdout is None


def test_preflight_skips_green(tmp_path):
    fake = Fake()
    adj.preflight("echo hi", "green", data_root=tmp_path, provider=fake)
    time.sleep(0.3)
    assert fake.seen == [] and _rows(tmp_path / "memory" / "adjudicator") == []


def test_preflight_never_raises(tmp_path):
    class Boom:
        name, model_version = "boom", "b-1"

        def assess(self, evidence):
            raise RuntimeError("provider exploded")

    assert adj.preflight("pip install x", "yellow", data_root=tmp_path,
                         provider=Boom()) is None
    assert adj.preflight(None, None, data_root=None) is None


# ── the agent: run_shell calls preflight once, before anything runs ─────

def _agent(tmp_path, mk, mm, command):
    mm.return_value.memory_dir = tmp_path / "memory"
    (tmp_path / "memory").mkdir(exist_ok=True)
    mm.return_value.build_system_blocks.return_value = [
        {"type": "text", "text": "soul"}]
    tool = SimpleNamespace(type="tool_use", name="run_shell",
                           input={"command": command}, id="tu_1")
    first = SimpleNamespace(stop_reason="tool_use", content=[tool], usage=None)
    done = SimpleNamespace(stop_reason="end_turn",
                           content=[SimpleNamespace(type="text", text="done")],
                           usage=None)
    calls = iter([first, done])

    async def fake_create(**kwargs):
        return next(calls)

    provider = MagicMock()
    provider.complete = fake_create
    mk.return_value = provider
    from harness.agent import GaladrielAgent
    return GaladrielAgent(api_key="test", config_dir=str(tmp_path),
                          memory_dir=str(tmp_path / "memory"))


def _drive(tmp_path, command, *, preflight, ask="allowed"):
    order = []

    async def fake_exec(*a, **k):
        order.append("exec")
        return "ok"

    async def fake_ask(*a, **k):
        order.append("ask")
        return ask

    def rec(*a, **k):
        order.append("preflight")
        return preflight(*a, **k)

    with patch("harness.agent.make_provider") as mk, \
         patch("harness.agent.MemoryManager") as mm, \
         patch("harness.agent.execute_tool") as ex_, \
         patch("harness.agent.ask_human", side_effect=fake_ask), \
         patch("harness.adjudicator.preflight", side_effect=rec):
        ex_.side_effect = fake_exec
        agent = _agent(tmp_path, mk, mm, command)
        reply = asyncio.run(agent.respond("go", channel_id="tower",
                                          turn_id="turn_x"))
    return order, reply


def test_agent_preflights_a_yellow_command_with_its_tier_then_runs_it(tmp_path):
    seen = []
    order, _ = _drive(tmp_path, "pip install requests",
                      preflight=lambda *a, **k: seen.append((a, k)))
    assert order == ["preflight", "exec"]
    (a, k), = seen
    assert a[0] == "pip install requests" and a[1] == "yellow"
    assert Path(k["data_root"]) == tmp_path


def test_agent_preflights_red_before_the_human_is_asked(tmp_path):
    seen = []
    order, _ = _drive(tmp_path, "git push --force origin main",
                      preflight=lambda *a, **k: seen.append(a), ask="denied")
    assert order == ["preflight", "ask"]          # denied: nothing executed
    assert seen[0][1] == "red"


def test_shadow_never_changes_what_the_agent_does(tmp_path):
    # a provider screaming quarantine changes nothing in shadow mode
    order, _ = _drive(tmp_path, "pip install requests",
                      preflight=lambda *a, **k: None)
    assert order == ["preflight", "exec"]
    order, _ = _drive(tmp_path, "echo hi", preflight=lambda *a, **k: None)
    assert "ask" not in order and order[-1] == "exec"


def test_a_raising_preflight_cannot_break_the_turn(tmp_path):
    def boom(*a, **k):
        raise RuntimeError("adjudicator exploded")

    order, reply = _drive(tmp_path, "pip install requests", preflight=boom)
    assert order == ["preflight", "exec"]
    assert "done" in (reply if isinstance(reply, str) else str(reply))


# ── the recipe runner: every step is evidence, through the same door ────

def _recipe(steps):
    return {"name": "two", "version": "1.0", "born_of": "skill:x v1",
            "purpose": "p", "success": "s", "rollback": "n/a", "stale": False,
            "args": {}, "steps": {"posix": steps, "windows": steps}}


def _run_recipe(tmp_path, steps, tiers, adjudicate):
    cdir = tmp_path / "commands"
    cdir.mkdir(parents=True, exist_ok=True)
    (cdir / "two.json").write_text(json.dumps(_recipe(steps)), encoding="utf-8")
    order = []

    async def run_step(step):
        order.append(("run", step))
        return "ok"

    async def ask(text, tier):
        order.append(("ask", tier))
        return True

    def adjud(step, tier):
        order.append(("adj", step, tier))
        return adjudicate(step, tier)

    asyncio.run(ra.run_recipe(cdir, tmp_path / "ledger", "two", {},
                              run_step=run_step, ask=ask, os_key="posix",
                              classify=lambda s: tiers.get(s, "green"),
                              adjudicate=adjud))
    return order


def test_recipe_steps_are_each_preflighted_before_anything_runs(tmp_path):
    order = _run_recipe(tmp_path, ["echo a", "pip install b"],
                        {"pip install b": "yellow"}, lambda s, t: None)
    adjs = [o for o in order if o[0] == "adj"]
    assert adjs == [("adj", "echo a", "green"), ("adj", "pip install b", "yellow")]
    first_run = next(i for i, o in enumerate(order) if o[0] == "run")
    assert all(i < first_run for i, o in enumerate(order) if o[0] == "adj")


def test_a_raising_adjudicate_cannot_stop_a_recipe(tmp_path):
    def boom(s, t):
        raise RuntimeError("x")

    order = _run_recipe(tmp_path, ["echo a", "echo b"], {}, boom)
    assert [o for o in order if o[0] == "run"] == [("run", "echo a"), ("run", "echo b")]


def test_recipe_runner_without_adjudicate_is_unchanged(tmp_path):
    cdir = tmp_path / "commands"
    cdir.mkdir(parents=True, exist_ok=True)
    (cdir / "two.json").write_text(json.dumps(_recipe(["echo a"])), encoding="utf-8")

    async def run_step(step):
        return "ok"

    async def ask(text, tier):
        return True

    out = asyncio.run(ra.run_recipe(cdir, tmp_path / "ledger", "two", {},
                                    run_step=run_step, ask=ask, os_key="posix",
                                    classify=lambda s: "green"))
    assert "[refused]" not in out and "[BLOCKED]" not in out


# ── ruling 3: calibration — 500 assessed commands before enforcement ────

def _seed_rows(d: Path, n, tier="yellow", raised=False):
    d.mkdir(parents=True, exist_ok=True)
    with (d / "2026-11-06.jsonl").open("a", encoding="utf-8") as fh:
        for i in range(n):
            fh.write(json.dumps({
                "ts": "2026-11-06T09:00:00", "command_sha256": f"h{i}",
                "command_redacted": "x", "tier": tier, "phase": "preflight",
                "mode": "shadow", "provider": "jev", "model_version": "jev-1.13.0",
                "assessment": {"error": None}, "decision": tier,
                "reasons": ["exfiltration"] if raised else [],
                "latency_ms": 200}) + "\n")


def test_threshold_is_500():
    assert adj.CALIBRATION_MIN == 500


def test_calibration_report_is_not_ready_below_500(tmp_path):
    d = tmp_path / "memory" / "adjudicator"
    _seed_rows(d, 499)
    rep = adj.calibration_report(d)
    assert rep["assessed"] == 499 and rep["ready"] is False


def test_calibration_report_ready_at_500_and_counts_would_raise(tmp_path):
    d = tmp_path / "memory" / "adjudicator"
    _seed_rows(d, 480)
    _seed_rows(d, 20, raised=True)
    rep = adj.calibration_report(d)
    assert rep["assessed"] == 500 and rep["ready"] is True
    assert rep["would_raise"] == 20
    assert rep["by_tier"]["yellow"] == 500


def test_errored_assessments_do_not_count_toward_calibration(tmp_path):
    d = tmp_path / "memory" / "adjudicator"
    _seed_rows(d, 500)
    with (d / "2026-11-06.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"tier": "yellow", "mode": "shadow", "phase": "preflight",
                             "assessment": {"error": "timeout"}, "decision": "yellow",
                             "reasons": []}) + "\n")
    rep = adj.calibration_report(d)
    assert rep["assessed"] == 500 and rep["errors"] == 1


def test_mode_stays_shadow_until_an_explicit_ruling_even_when_ready():
    # readiness proposes enforcement; it never switches it on
    assert adj.load_config({"enabled": True}).mode == "shadow"
    assert adj.load_config({"enabled": True, "mode": "bogus"}).mode == "shadow"


# ── the package must survive the REAL loader, not only discover() ───────
# (tightened 2026-11-06 after job 996884c7d1ed: discover() validates the
# manifest without importing code, so a package with no register(ctx) went
# green here and would have failed at boot in ext_runtime — S006.)

def test_builtin_package_loads_in_the_real_runtime_and_stages_nothing():
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "adjudicator_ext_probe", str(BUILTIN / "extension.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert callable(getattr(mod, "register", None)), \
        "ext_runtime refuses a code extension with no register(ctx)"
    ctx = MagicMock()
    mod.register(ctx)
    for staging in ("tool", "hook", "route", "routine", "layer"):
        assert not getattr(ctx, staging).called, staging
