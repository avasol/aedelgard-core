"""THE REFLEX ARC — self-made commands for the body (SPEC_reflex_arc.md).

Acceptance tests, written before the build. They pin:
  - recipe resolution (names, traversal, schema),
  - argument validation (the shell-injection guard),
  - the safety gate: every step classified, any red step asks first,
  - per-OS availability, the outcome ledger, automatic staleness,
  - writes into commands/ treated as red,
  - sync (commands/ rides the mind zip), the goodnight digest, the armoury index,
  - the newborn: zero commands, prompt unchanged.
"""
import asyncio
import io
import json
import zipfile
from datetime import date, datetime
from pathlib import Path

import pytest

from harness import reflex_arc as ra

ROOT = Path(__file__).resolve().parent.parent


def _recipe(name="tidy", **over):
    r = {
        "name": name,
        "version": "1.0",
        "born_of": "skill:tidy v1.2",
        "purpose": "Tidy the scratch folder",
        "success": "scratch folder holds no files older than N days; count printed",
        "rollback": "n/a",
        "stale": False,
        "args": {"days": {"pattern": "^[0-9]{1,3}$", "default": "30"}},
        "steps": {
            "windows": ["echo win {days}"],
            "posix": ["echo posix {days}", "echo second"],
        },
    }
    r.update(over)
    return r


def _write(cdir: Path, recipe: dict) -> Path:
    cdir.mkdir(parents=True, exist_ok=True)
    p = cdir / f"{recipe['name']}.json"
    p.write_text(json.dumps(recipe), encoding="utf-8")
    return p


def _ledger(ldir: Path, name: str) -> list[dict]:
    p = ldir / f"{name}.jsonl"
    if not p.exists():
        return []
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]


def _run(cdir, ldir, name, args=None, *, outputs=None, approve=True, tiers=None,
         os_key="posix"):
    """Drive run_recipe with fake step runner + fake approval."""
    ran, asked = [], []
    outputs = list(outputs or [])

    async def run_step(cmd):
        ran.append(cmd)
        return outputs.pop(0) if outputs else "ok"

    async def ask(text, tier):
        asked.append((text, tier))
        return approve

    def classify(cmd):
        return (tiers or {}).get(cmd, "green")

    result = asyncio.run(ra.run_recipe(
        cdir, ldir, name, args or {}, run_step=run_step, ask=ask,
        os_key=os_key, classify=classify))
    return result, ran, asked


# ── 1. resolution ───────────────────────────────────────────────────

@pytest.mark.parametrize("bad", ["../evil", "a/b", "A", "x", "-lead", "a" * 41,
                                 "tidy.json", "..", "a\\b", ""])
def test_bad_names_refused(tmp_path, bad):
    with pytest.raises(ra.RecipeError):
        ra.load_recipe(tmp_path / "commands", bad)


def test_missing_recipe_refused(tmp_path):
    with pytest.raises(ra.RecipeError):
        ra.load_recipe(tmp_path / "commands", "nope")


def test_invalid_schema_refused(tmp_path):
    cdir = tmp_path / "commands"
    cdir.mkdir()
    (cdir / "broken.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(ra.RecipeError):
        ra.load_recipe(cdir, "broken")
    _write(cdir, {"name": "nosteps", "version": "1.0"})
    with pytest.raises(ra.RecipeError):
        ra.load_recipe(cdir, "nosteps")


def test_file_name_must_match_declared_name(tmp_path):
    cdir = tmp_path / "commands"
    cdir.mkdir()
    (cdir / "alpha.json").write_text(json.dumps(_recipe("beta")), encoding="utf-8")
    with pytest.raises(ra.RecipeError):
        ra.load_recipe(cdir, "alpha")


# ── 2. arguments: the injection guard ───────────────────────────────

def test_default_and_valid_args_render(tmp_path):
    r = _recipe()
    assert ra.render_steps(r, {}, "posix") == ["echo posix 30", "echo second"]
    assert ra.render_steps(r, {"days": "7"}, "posix")[0] == "echo posix 7"


@pytest.mark.parametrize("evil", ["7; rm -rf ~", "$(whoami)", "7 && x", "`id`",
                                  "7\nrm", "1234", ""])
def test_arg_pattern_mismatch_refused(evil):
    with pytest.raises(ra.RecipeError):
        ra.render_steps(_recipe(), {"days": evil}, "posix")


def test_undeclared_arg_refused():
    with pytest.raises(ra.RecipeError):
        ra.render_steps(_recipe(), {"other": "1"}, "posix")


def test_unknown_placeholder_refused():
    r = _recipe(steps={"posix": ["echo {nope}"]})
    with pytest.raises(ra.RecipeError):
        ra.render_steps(r, {}, "posix")


def test_default_pattern_is_conservative():
    r = _recipe(args={"path": {}}, steps={"posix": ["ls {path}"]})
    assert ra.render_steps(r, {"path": "docs/notes.md"}, "posix") == ["ls docs/notes.md"]
    for evil in ("a b", "a;b", "a|b", "$x", "a'b", 'a"b', "a&b", "x" * 201):
        with pytest.raises(ra.RecipeError):
            ra.render_steps(r, {"path": evil}, "posix")


def test_required_arg_without_default_refused():
    r = _recipe(args={"path": {}}, steps={"posix": ["ls {path}"]})
    with pytest.raises(ra.RecipeError):
        ra.render_steps(r, {}, "posix")


def test_verify_step_appended_last():
    r = _recipe(verify={"posix": "echo verify {days}"})
    assert ra.render_steps(r, {}, "posix")[-1] == "echo verify 30"


# ── 3. the safety gate ──────────────────────────────────────────────

def test_green_recipe_runs_without_asking(tmp_path):
    cdir, ldir = tmp_path / "commands", tmp_path / "memory" / "command_ledger"
    _write(cdir, _recipe())
    result, ran, asked = _run(cdir, ldir, "tidy")
    assert ran == ["echo posix 30", "echo second"]
    assert asked == []
    assert _ledger(ldir, "tidy")[-1]["verdict"] == "ok"


def test_red_step_asks_once_showing_every_step_before_anything_runs(tmp_path):
    cdir, ldir = tmp_path / "commands", tmp_path / "memory" / "command_ledger"
    _write(cdir, _recipe())
    result, ran, asked = _run(cdir, ldir, "tidy", tiers={"echo second": "red"})
    assert len(asked) == 1
    text, tier = asked[0]
    assert tier == "red"
    assert "echo posix 30" in text and "echo second" in text
    assert ran == ["echo posix 30", "echo second"]


def test_denied_red_runs_nothing_and_records_refused(tmp_path):
    cdir, ldir = tmp_path / "commands", tmp_path / "memory" / "command_ledger"
    _write(cdir, _recipe())
    result, ran, asked = _run(cdir, ldir, "tidy", tiers={"echo second": "red"},
                              approve=False)
    assert ran == []
    assert "BLOCKED" in result
    assert _ledger(ldir, "tidy")[-1]["verdict"] == "refused"


def test_gate_uses_real_classifier_by_default(tmp_path):
    from harness.safety import classify_command
    assert ra.highest_tier(["echo hi"]) == classify_command("echo hi")
    # /tmp deletion is scratch-green since 2026-10-13 (THE WARDEN'S FLOOR);
    # a non-scratch path still proves the real classifier is wired in.
    assert ra.highest_tier(["echo hi", "rm -rf /opt/x"]) == "red"


def test_stops_on_first_failing_step(tmp_path):
    cdir, ldir = tmp_path / "commands", tmp_path / "memory" / "command_ledger"
    _write(cdir, _recipe())
    result, ran, _ = _run(cdir, ldir, "tidy", outputs=["boom\n[exit code: 2]"])
    assert ran == ["echo posix 30"]
    rec = _ledger(ldir, "tidy")[-1]
    assert rec["verdict"] == "fail" and rec["steps_run"] == 1


@pytest.mark.parametrize("out", ["[error] nope", "x\n[exit code: 1]",
                                 "[BLOCKED] Denied"])
def test_failure_detection(out):
    assert ra.is_failed_output(out)
    assert not ra.is_failed_output("all fine\n3 files")


def test_bad_args_record_refused_and_run_nothing(tmp_path):
    cdir, ldir = tmp_path / "commands", tmp_path / "memory" / "command_ledger"
    _write(cdir, _recipe())
    result, ran, asked = _run(cdir, ldir, "tidy", {"days": "1; rm -rf ~"})
    assert ran == [] and asked == []
    assert _ledger(ldir, "tidy")[-1]["verdict"] == "refused"


# ── 4. per-OS availability ──────────────────────────────────────────

def test_missing_os_steps_is_unavailable_not_failure(tmp_path):
    cdir, ldir = tmp_path / "commands", tmp_path / "memory" / "command_ledger"
    _write(cdir, _recipe(steps={"windows": ["echo win"]}))
    for _ in range(3):
        result, ran, _ = _run(cdir, ldir, "tidy", os_key="posix")
        assert ran == [] and "not available" in result
    recs = _ledger(ldir, "tidy")
    assert all(r["verdict"] == "unavailable" for r in recs)
    assert ra.load_recipe(cdir, "tidy")["stale"] is False


def test_os_key_mapping():
    assert ra.os_key("Windows") == "windows"
    assert ra.os_key("Linux") == "posix"
    assert ra.os_key("Darwin") == "posix"


# ── 5. ledger + automatic staleness ─────────────────────────────────

def test_two_consecutive_fails_mark_stale_and_stale_refuses(tmp_path):
    cdir, ldir = tmp_path / "commands", tmp_path / "memory" / "command_ledger"
    _write(cdir, _recipe())
    _run(cdir, ldir, "tidy", outputs=["[exit code: 1]"])
    assert ra.load_recipe(cdir, "tidy")["stale"] is False
    _run(cdir, ldir, "tidy", outputs=["[exit code: 1]"])
    assert ra.load_recipe(cdir, "tidy")["stale"] is True
    result, ran, _ = _run(cdir, ldir, "tidy")
    assert ran == []
    assert "skill:tidy v1.2" in result  # points back to its playbook
    assert _ledger(ldir, "tidy")[-1]["verdict"] == "refused"


def test_success_between_fails_resets_the_count(tmp_path):
    cdir, ldir = tmp_path / "commands", tmp_path / "memory" / "command_ledger"
    _write(cdir, _recipe())
    _run(cdir, ldir, "tidy", outputs=["[exit code: 1]"])
    _run(cdir, ldir, "tidy")
    _run(cdir, ldir, "tidy", outputs=["[exit code: 1]"])
    assert ra.load_recipe(cdir, "tidy")["stale"] is False


def test_refused_and_unavailable_do_not_break_a_fail_streak(tmp_path):
    cdir, ldir = tmp_path / "commands", tmp_path / "memory" / "command_ledger"
    _write(cdir, _recipe())
    _run(cdir, ldir, "tidy", outputs=["[exit code: 1]"])
    _run(cdir, ldir, "tidy", {"days": "bad;"})
    _run(cdir, ldir, "tidy", outputs=["[exit code: 1]"])
    assert ra.load_recipe(cdir, "tidy")["stale"] is True


def test_ledger_record_shape(tmp_path):
    cdir, ldir = tmp_path / "commands", tmp_path / "memory" / "command_ledger"
    _write(cdir, _recipe())
    _run(cdir, ldir, "tidy", {"days": "5"})
    rec = _ledger(ldir, "tidy")[-1]
    for k in ("ts", "name", "version", "args", "os", "steps_run", "verdict"):
        assert k in rec
    assert rec["args"] == {"days": "5"} and rec["os"] == "posix"
    datetime.fromisoformat(rec["ts"])


# ── 6. writes into commands/ are red ────────────────────────────────

def test_is_command_path(tmp_path):
    cdir = tmp_path / "commands"
    cdir.mkdir()
    assert ra.is_command_path(str(cdir / "x.json"), cdir)
    assert ra.is_command_path(str(tmp_path / "memory" / ".." / "commands" / "y.json"), cdir)
    assert not ra.is_command_path(str(tmp_path / "skills" / "x.md"), cdir)
    assert not ra.is_command_path(str(tmp_path / "commandsX" / "x.json"), cdir)


def test_agent_routes_run_command_and_command_writes_through_the_gate():
    src = (ROOT / "harness" / "agent.py").read_text(encoding="utf-8")
    assert '"run_command"' in src
    assert "reflex_arc.run_recipe" in src
    assert "reflex_arc.is_command_path" in src


def test_recipes_are_advertised_through_run_shell():
    from harness.tool_aliases import canonical
    from harness.tools import TOOL_DEFINITIONS
    assert "run_command" not in {t["name"] for t in TOOL_DEFINITIONS}
    tool = next(t for t in TOOL_DEFINITIONS if t["name"] == "run_shell")
    props = tool["input_schema"]["properties"]
    assert "recipe" in props and "args" in props
    assert canonical("run_shell", {"recipe": "deploy", "args": {"x": 1}}) == (
        "run_command", {"name": "deploy", "args": {"x": 1}})


# ── 7. sync ─────────────────────────────────────────────────────────

def test_commands_ride_the_mind_zip(tmp_path):
    from harness import mind_sync
    assert "commands" in mind_sync._INCLUDE_AREAS
    root = tmp_path / "data"
    (root / "memory").mkdir(parents=True)
    _write(root / "commands", _recipe())
    blob = mind_sync.build_mind_zip(root)
    names = zipfile.ZipFile(io.BytesIO(blob)).namelist()
    assert any(n.endswith("commands/tidy.json") for n in names)


# ── 8. goodnight digest ─────────────────────────────────────────────

def test_ledger_digest(tmp_path):
    cdir, ldir = tmp_path / "commands", tmp_path / "memory" / "command_ledger"
    assert ra.ledger_digest(ldir, date.today()) == ""
    _write(cdir, _recipe())
    _run(cdir, ldir, "tidy")
    d = ra.ledger_digest(ldir, date.today())
    assert ra.DIGEST_MARKER in d and "tidy" in d and "ok" in d
    assert ra.ledger_digest(ldir, date(2000, 1, 1)) == ""


def test_digest_is_capped(tmp_path):
    ldir = tmp_path / "memory" / "command_ledger"
    ldir.mkdir(parents=True)
    now = datetime.now().isoformat(timespec="seconds")
    lines = [json.dumps({"ts": now, "name": "x", "version": "1", "args": {},
                         "os": "posix", "steps_run": 1, "verdict": "ok"})
             for _ in range(100)]
    (ldir / "x.jsonl").write_text("\n".join(lines), encoding="utf-8")
    d = ra.ledger_digest(ldir, date.today())
    assert d.count("\n") <= ra.MAX_DIGEST_RECORDS + 3


def test_goodnight_digests_into_the_real_memory_dir():
    src = (ROOT / "harness" / "scheduler.py").read_text(encoding="utf-8")
    assert "reflex_arc" in src and "self._memory_dir" in src


# ── 9. armoury index ────────────────────────────────────────────────

def test_armoury_empty_when_no_commands(tmp_path):
    assert ra.armoury_index_text(tmp_path / "commands") == ""
    (tmp_path / "commands").mkdir()
    assert ra.armoury_index_text(tmp_path / "commands") == ""


def test_armoury_lists_and_flags_stale(tmp_path):
    cdir = tmp_path / "commands"
    _write(cdir, _recipe("alpha"))
    _write(cdir, _recipe("beta", stale=True))
    txt = ra.armoury_index_text(cdir)
    assert "alpha" in txt and "beta" in txt and "STALE" in txt
    assert "Tidy the scratch folder" in txt


def test_armoury_caps(tmp_path):
    cdir = tmp_path / "commands"
    for i in range(50):
        _write(cdir, _recipe(f"cmd-{i:02d}", purpose="p" * 500))
    txt = ra.armoury_index_text(cdir)
    assert len(txt.encode("utf-8")) <= ra.MAX_INDEX_BYTES
    assert sum(1 for ln in txt.splitlines() if ln.startswith("- ")) <= ra.MAX_INDEX_ENTRIES


def test_armoury_skips_broken_recipes_without_raising(tmp_path):
    cdir = tmp_path / "commands"
    cdir.mkdir()
    (cdir / "broken.json").write_text("{nope", encoding="utf-8")
    _write(cdir, _recipe("good"))
    txt = ra.armoury_index_text(cdir)
    assert "good" in txt


# ── 10. the newborn ─────────────────────────────────────────────────

def _mm(tmp_path):
    from harness.memory import MemoryManager
    (tmp_path / "config").mkdir(parents=True, exist_ok=True)
    (tmp_path / "config" / "SOUL.md").write_text("# soul", encoding="utf-8")
    return MemoryManager(config_dir=str(tmp_path / "config"),
                         memory_dir=str(tmp_path / "memory"))


def test_newborn_prompt_unchanged_by_empty_commands(tmp_path):
    mm = _mm(tmp_path)
    cdir = tmp_path / "commands"
    assert cdir.is_dir()               # created at boot, like skills/
    with_empty = mm.build_stable_text()
    cdir.rmdir()                       # simulate a pre-reflex-arc body
    assert mm.build_stable_text() == with_empty
    assert "Armoury" not in with_empty


def test_memory_manager_indexes_commands(tmp_path):
    mm = _mm(tmp_path)
    _write(tmp_path / "commands", _recipe("alpha"))
    assert "alpha" in mm.build_stable_text()


def test_no_commands_ship_in_the_repo():
    shipped = ROOT / "commands"
    assert not shipped.exists() or not any(shipped.glob("*.json"))


def test_digest_survives_mixed_naive_and_offset_timestamps(tmp_path):
    """Goodnight 2026-12-22: one ledger line with an offset made the sort raise
    "can't compare offset-naive and offset-aware datetimes" and the digest was lost."""
    ldir = tmp_path / "memory" / "command_ledger"
    ldir.mkdir(parents=True)
    today = date.today().isoformat()
    (ldir / "x.jsonl").write_text(
        json.dumps({"ts": f"{today}T12:00:00", "name": "naive", "verdict": "ok"}) + "\n"
        + json.dumps({"ts": f"{today}T12:00:00+00:00", "name": "aware", "verdict": "ok"}) + "\n",
        encoding="utf-8")
    d = ra.ledger_digest(ldir, date.today())
    assert "naive" in d
