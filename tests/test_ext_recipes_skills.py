"""EXTENSIONS P1b — commands and skills inside extensions (planner-written, protected).

Contract: SPEC_extensions.md §5.4 (amended 2026-10-07).
  * An enabled extension's commands/<recipe>.json run as `<ext>:<recipe>`, listed in
    the Armoury marked "from extension <ext>". Staleness lives in the extension's
    unhashed local/stale.json (keyed to the extension hash), so marking a recipe
    stale never touches the approved files and never revokes approval.
  * An enabled extension's skills/<slug>.md appear in the skills index as
    `<ext>:<slug>`, read-only. A same-slug skill in the mind's own skills/ wins
    (the fork). The bench works on `<ext>:<slug>`. fork_skill copies the playbook
    into the mind's own skills/ with a provenance line.
  * Nothing changes for a body with no such extensions (byte-identical prompt).
"""
import asyncio
import json
from pathlib import Path

from harness import extensions as ex
from harness import reflex_arc as ra
from harness.memory import MemoryManager


SKILL_MD = """# Skill: tidy-desk — v1.2
* Status: active

## When to use
When the desk is cluttered.

## Steps
1. Tidy.
"""

STALE_SKILL = """# Skill: old-way — v1.0
* Status: stale

## When to use
Never.
"""


def _recipe(name="tidy", **over):
    r = {
        "name": name, "version": "1.0", "born_of": "skill:tidy-desk v1.2",
        "purpose": "Tidy the scratch folder",
        "success": "no old files; count printed",
        "rollback": "n/a",
        "steps": {"windows": ["echo win"], "posix": ["echo posix"]},
    }
    r.update(over)
    return r


def _ext(root: Path, name="kit", recipes=(), skills=None, broken_recipes=(), enable=True,
         version="2.0.0"):
    d = root / "extensions" / name
    d.mkdir(parents=True, exist_ok=True)
    man = {
        "name": name, "version": version, "title": name.title(), "description": "t",
        "kind": "declarative", "body_min": "0.0.0",
        "contributes": {"layers": [], "routines": [], "tools": [], "routes": [], "hooks": []},
        "keyring_slots": [], "requires": [],
    }
    (d / "extension.json").write_text(json.dumps(man), encoding="utf-8")
    for r in recipes:
        (d / "commands").mkdir(exist_ok=True)
        (d / "commands" / f"{r['name']}.json").write_text(json.dumps(r), encoding="utf-8")
    for b in broken_recipes:
        (d / "commands").mkdir(exist_ok=True)
        (d / "commands" / f"{b}.json").write_text("{}", encoding="utf-8")
    for slug, text in (skills or {}).items():
        (d / "skills").mkdir(exist_ok=True)
        (d / "skills" / f"{slug}.md").write_text(text, encoding="utf-8")
    if enable:
        ex.approve(root, name)
    return d


def _mm(root: Path):
    cfg = root / "config"
    cfg.mkdir(exist_ok=True)
    return MemoryManager(config_dir=str(cfg), memory_dir=str(root / "memory"))


# ── names ─────────────────────────────────────────────────────────────

def test_split_qualified():
    assert ex.split_qualified("kit:tidy") == ("kit", "tidy")
    assert ex.split_qualified("tidy") is None
    assert ex.split_qualified("kit:") is None
    assert ex.split_qualified(":tidy") is None
    assert ex.split_qualified("../x:tidy") is None
    assert ex.split_qualified("kit:../tidy") is None
    assert ex.split_qualified("kit:tidy:more") is None
    assert ex.split_qualified(None) is None


# ── discovery reports contents ────────────────────────────────────────

def test_discover_lists_recipes_and_skills(tmp_path):
    _ext(tmp_path, recipes=[_recipe("tidy"), _recipe("sweep")],
         skills={"tidy-desk": SKILL_MD}, enable=False)
    rec = {e["name"]: e for e in ex.discover(tmp_path)}["kit"]
    assert rec["recipes"] == ["sweep", "tidy"]
    assert rec["skills"] == ["tidy-desk"]


def test_discover_without_folders_gives_empty_lists(tmp_path):
    _ext(tmp_path, enable=False)
    rec = {e["name"]: e for e in ex.discover(tmp_path)}["kit"]
    assert rec["recipes"] == [] and rec["skills"] == []


# ── recipes ───────────────────────────────────────────────────────────

def test_command_dir_only_when_enabled(tmp_path):
    _ext(tmp_path, recipes=[_recipe()], enable=False)
    assert ex.extension_command_dir(tmp_path, "kit") is None
    ex.approve(tmp_path, "kit")
    assert ex.extension_command_dir(tmp_path, "kit") == tmp_path / "extensions" / "kit" / "commands"
    assert ex.extension_command_dir(tmp_path, "nope") is None
    assert ex.extension_command_dir(tmp_path, "../kit") is None


def test_recipe_index_skips_broken_and_disabled(tmp_path):
    _ext(tmp_path, name="kit", recipes=[_recipe("tidy")], broken_recipes=("bad",))
    _ext(tmp_path, name="off", recipes=[_recipe("tidy")], enable=False)
    idx = ex.extension_recipe_index(tmp_path)
    assert [e["name"] for e in idx] == ["kit:tidy"]
    e = idx[0]
    assert e["ext"] == "kit" and e["purpose"] == "Tidy the scratch folder"
    assert e["success"].startswith("no old files") and e["stale"] is False


def test_mark_stale_keeps_approval_and_resets_on_new_version(tmp_path):
    d = _ext(tmp_path, recipes=[_recipe("tidy")])
    before = ex.extension_hash(d)
    assert ex.recipe_is_stale(tmp_path, "kit", "tidy") is False
    ex.mark_recipe_stale(tmp_path, "kit", "tidy")
    assert ex.recipe_is_stale(tmp_path, "kit", "tidy") is True
    assert (d / "local" / "stale.json").is_file()
    assert ex.extension_hash(d) == before
    assert {e["name"]: e for e in ex.discover(tmp_path)}["kit"]["state"] == "enabled"
    assert ex.extension_recipe_index(tmp_path)[0]["stale"] is True
    # the recipe file itself is untouched
    assert "stale" not in json.loads((d / "commands" / "tidy.json").read_text())
    # a new version (different hash) starts fresh
    (d / "commands" / "tidy.json").write_text(json.dumps(_recipe("tidy", version="1.1")),
                                             encoding="utf-8")
    assert ex.recipe_is_stale(tmp_path, "kit", "tidy") is False


def test_armoury_extra_entries():
    extra = [{"name": "kit:tidy", "ext": "kit", "purpose": "Tidy it",
              "success": "clean; done", "stale": False},
             {"name": "kit:old", "ext": "kit", "purpose": "Old", "success": "x",
              "stale": True}]
    text = ra.armoury_index_text(Path("/nonexistent-cmds"), extra=extra)
    assert text.startswith("# The Armoury")
    assert "- `kit:tidy` — Tidy it — success: clean — from extension kit" in text
    assert "`kit:old`" in text and "⚠ STALE" in text.split("`kit:old`")[1]
    assert ra.armoury_index_text(Path("/nonexistent-cmds")) == ""
    assert ra.armoury_index_text(Path("/nonexistent-cmds"), extra=[]) == ""


def test_armoury_own_index_unchanged_without_extra(tmp_path):
    cdir = tmp_path / "commands"
    cdir.mkdir()
    (cdir / "tidy.json").write_text(json.dumps(_recipe("tidy")), encoding="utf-8")
    assert ra.armoury_index_text(cdir) == ra.armoury_index_text(cdir, extra=None)


def _run(cdir, ldir, name, **kw):
    out_text = kw.pop("_out", "ok")

    async def run_step(cmd):
        return out_text

    async def ask(text, tier):
        return True

    return asyncio.run(ra.run_recipe(cdir, ldir, name, {}, run_step=run_step, ask=ask,
                                     os_key="posix", classify=lambda c: "green", **kw))


def test_run_recipe_ledger_name_and_external_staleness(tmp_path):
    d = _ext(tmp_path, recipes=[_recipe("tidy")])
    cdir, ldir = d / "commands", tmp_path / "memory" / "command_ledger"
    out = _run(cdir, ldir, "tidy", ledger_name="kit.tidy")
    assert "posix" in out
    assert (ldir / "kit.tidy.jsonl").is_file()
    assert not (ldir / "tidy.jsonl").exists()
    rec = json.loads((ldir / "kit.tidy.jsonl").read_text().splitlines()[-1])
    assert rec["name"] == "kit.tidy" and rec["verdict"] == "ok"
    # stale override refuses
    out = _run(cdir, ldir, "tidy", ledger_name="kit.tidy", stale=True)
    assert out.startswith("[refused]") and "stale" in out


def test_two_fails_call_the_hook_not_the_file(tmp_path):
    d = _ext(tmp_path, recipes=[_recipe("tidy")])
    cdir, ldir = d / "commands", tmp_path / "memory" / "command_ledger"
    calls = []
    for _ in range(2):
        _run(cdir, ldir, "tidy", ledger_name="kit.tidy",
             mark_stale=lambda: calls.append(1), _out="[error] boom")
    assert calls == [1]
    assert "stale" not in json.loads((cdir / "tidy.json").read_text())


# ── skills ────────────────────────────────────────────────────────────

def test_extension_skills_listing(tmp_path):
    _ext(tmp_path, skills={"tidy-desk": SKILL_MD, "DRAFT_x": SKILL_MD,
                           "Bad Name": SKILL_MD, "huge": "x" * 70000})
    _ext(tmp_path, name="off", skills={"tidy-desk": SKILL_MD}, enable=False)
    sk = ex.extension_skills(tmp_path)
    assert [s["name"] for s in sk] == ["kit:tidy-desk"]
    s = sk[0]
    assert s["ext"] == "kit" and s["slug"] == "tidy-desk" and s["version"] == "2.0.0"
    assert Path(s["path"]) == tmp_path / "extensions" / "kit" / "skills" / "tidy-desk.md"


def test_skill_index_includes_extension_skills(tmp_path):
    mm = _mm(tmp_path)
    _ext(tmp_path, skills={"tidy-desk": SKILL_MD, "old-way": STALE_SKILL})
    idx = mm._load_skill_index() or ""
    assert "- kit:tidy-desk (v1.2, active, from extension kit; read extensions/kit/skills/tidy-desk.md): When the desk is cluttered." in idx
    assert "old-way" not in idx


def test_no_extension_skills_means_no_index(tmp_path):
    mm = _mm(tmp_path)
    _ext(tmp_path, recipes=[_recipe()])
    assert mm._load_skill_index() is None


def test_own_skill_wins_over_extension_skill(tmp_path):
    mm = _mm(tmp_path)
    _ext(tmp_path, skills={"tidy-desk": SKILL_MD})
    (mm.skills_dir / "tidy-desk.md").write_text(SKILL_MD, encoding="utf-8")
    idx = mm._load_skill_index() or ""
    assert "kit:tidy-desk" not in idx
    assert "- tidy-desk (v1.2, active)" in idx
    inv = {s["slug"]: s for s in mm.skill_inventory()}
    assert inv["kit:tidy-desk"]["forked"] is True
    assert inv["kit:tidy-desk"]["in_prompt"] is False


def test_inventory_marks_source(tmp_path):
    mm = _mm(tmp_path)
    (mm.skills_dir / "mine.md").write_text(SKILL_MD.replace("tidy-desk", "mine"), encoding="utf-8")
    _ext(tmp_path, skills={"tidy-desk": SKILL_MD})
    inv = {s["slug"]: s for s in mm.skill_inventory()}
    assert inv["mine"]["source"] == ""
    e = inv["kit:tidy-desk"]
    assert e["source"] == "kit" and e["in_prompt"] is True and e["forked"] is False
    assert e["path"] == "extensions/kit/skills/tidy-desk.md"
    assert e["version"] == "1.2" and e["trigger"].startswith("When the desk")


def test_bench_extension_skill(tmp_path):
    mm = _mm(tmp_path)
    _ext(tmp_path, skills={"tidy-desk": SKILL_MD})
    assert mm.set_skill_bench("kit:tidy-desk", True) is True
    assert mm._load_skill_index() is None
    assert mm.set_skill_bench("kit:ghost", True) is False
    assert mm.set_skill_bench("kit:tidy-desk", False) is True
    assert "kit:tidy-desk" in (mm._load_skill_index() or "")


def test_fork_skill(tmp_path):
    mm = _mm(tmp_path)
    _ext(tmp_path, skills={"tidy-desk": SKILL_MD})
    assert mm.fork_skill("kit:tidy-desk") is True
    own = (mm.skills_dir / "tidy-desk.md").read_text(encoding="utf-8")
    assert own.startswith("<!-- forked from extension kit v2.0.0 -->\n")
    assert SKILL_MD in own
    assert mm.fork_skill("kit:tidy-desk") is False   # already forked
    assert mm.fork_skill("kit:ghost") is False
    assert mm.fork_skill("tidy-desk") is False       # not qualified
    idx = mm._load_skill_index() or ""
    assert "- tidy-desk (v1.2, active)" in idx and "kit:tidy-desk" not in idx


def test_stable_prompt_armoury_lists_extension_recipes(tmp_path):
    mm = _mm(tmp_path)
    _ext(tmp_path, recipes=[_recipe("tidy")])
    text = mm.build_stable_text()
    assert "`kit:tidy`" in text and "from extension kit" in text


# ── review fix: nothing outside the extension folder rides in ───────────

def test_symlinked_skill_or_commands_outside_are_ignored(tmp_path):
    import os
    secret = tmp_path / "outside.md"
    secret.write_text(SKILL_MD.replace("tidy-desk", "leak"), encoding="utf-8")
    outside_cmds = tmp_path / "outside_cmds"
    outside_cmds.mkdir()
    (outside_cmds / "tidy.json").write_text(json.dumps(_recipe("tidy")), encoding="utf-8")
    d = _ext(tmp_path, skills={"ok": SKILL_MD}, enable=False)
    os.symlink(secret, d / "skills" / "leak.md")
    os.symlink(outside_cmds, d / "commands")
    ex.approve(tmp_path, "kit")
    assert [s["slug"] for s in ex.extension_skills(tmp_path)] == ["ok"]
    assert ex.extension_command_dir(tmp_path, "kit") is None
    assert ex.extension_recipe_index(tmp_path) == []
