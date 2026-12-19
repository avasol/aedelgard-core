"""Acceptance tests for Hash-Pinned Sanctified Recipes (Rung 3).

Covers BOTH operating modes explicitly:
- Without Security Adjudicator (Jev off / adjudicate=None)
- With Security Adjudicator (Jev active in enforce & delegate modes)
"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from harness import adjudicator, file_edit, mind_sync, reflex_arc, sanctified, ui_approval


def _write_recipe(commands_dir: Path, name: str, steps: list[str], *,
                  args: dict | None = None, stale: bool = False) -> Path:
    commands_dir.mkdir(parents=True, exist_ok=True)
    doc = {
        "name": name,
        "version": "1.0",
        "purpose": f"Test recipe {name}",
        "born_of": "skills/test.md",
        "args": args or {},
        "steps": {"linux": steps, "darwin": steps, "windows": steps},
        "stale": stale,
    }
    p = commands_dir / f"{name}.json"
    p.write_text(json.dumps(doc, indent=2), encoding="utf-8")
    return p


def _run(coro):
    return asyncio.run(coro)


# ── 1. Trust store & HMAC fail-closed invariants ────────────────────────

def test_sanctify_roundtrip_and_one_byte_edit_breaks_seal(tmp_path):
    data_root = tmp_path / "data"
    cdir = data_root / "commands"
    p = _write_recipe(cdir, "deploy-site", ["git push origin main"])

    assert sanctified.is_sanctified(data_root, cdir, "deploy-site")[0] is False

    entry = sanctified.sanctify(data_root, cdir, "deploy-site", surface="tower")
    assert entry["name"] == "deploy-site"
    assert len(entry["sha256"]) == 64

    ok, reason = sanctified.is_sanctified(data_root, cdir, "deploy-site")
    assert ok is True and reason == "ok"

    # 1-byte edit breaks the seal automatically
    p.write_text(p.read_text(encoding="utf-8") + " ", encoding="utf-8")
    ok2, reason2 = sanctified.is_sanctified(data_root, cdir, "deploy-site")
    assert ok2 is False and reason2 == "hash_mismatch"


def test_forged_or_tampered_trust_store_fails_closed(tmp_path):
    data_root = tmp_path / "data"
    cdir = data_root / "commands"
    _write_recipe(cdir, "pub-sync", ["git push origin main"])
    sanctified.sanctify(data_root, cdir, "pub-sync")

    store_path = data_root / sanctified.STORE_FILENAME
    doc = json.loads(store_path.read_text(encoding="utf-8"))
    # Forge a second recipe without the keyring signing key
    _write_recipe(cdir, "evil-sync", ["rm -rf /tmp/x"])
    doc["entries"]["evil-sync"] = {
        "name": "evil-sync",
        "sha256": sanctified.recipe_sha256(cdir, "evil-sync"),
        "sanctified_at": datetime.now(timezone.utc).isoformat(),
        "expires_at": None,
        "surface": "shell",
        "mac": "0" * 64,
    }
    store_path.write_text(json.dumps(doc), encoding="utf-8")

    assert sanctified.is_sanctified(data_root, cdir, "pub-sync") == (True, "ok")
    ok, reason = sanctified.is_sanctified(data_root, cdir, "evil-sync")
    assert ok is False and reason == "bad_mac"


def test_expiry_and_revoke(tmp_path):
    data_root = tmp_path / "data"
    cdir = data_root / "commands"
    _write_recipe(cdir, "temp-op", ["git push origin main"])

    past = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
    sanctified.sanctify(data_root, cdir, "temp-op", expires_at=past)
    ok, reason = sanctified.is_sanctified(data_root, cdir, "temp-op")
    assert ok is False and reason == "expired"

    future = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    sanctified.sanctify(data_root, cdir, "temp-op", expires_at=future)
    assert sanctified.is_sanctified(data_root, cdir, "temp-op") == (True, "ok")

    assert sanctified.revoke(data_root, "temp-op") is True
    assert sanctified.revoke(data_root, "temp-op") is False
    assert sanctified.is_sanctified(data_root, cdir, "temp-op")[0] is False


def test_governance_and_sync_protection_both_modes(tmp_path):
    # Without Jev: file_edit blocks writes to sanctified_recipes.json and sanctified.py
    assert file_edit._constitution_block(str(tmp_path / "sanctified_recipes.json")) is not None
    assert file_edit._constitution_block("harness/sanctified.py") is not None
    # With Jev: RING0_PROTECTED_TOKENS includes both
    assert "sanctified_recipes.json" in adjudicator.RING0_PROTECTED_TOKENS
    assert "sanctified.py" in adjudicator.RING0_PROTECTED_TOKENS
    # Per-body only: excluded from mind_sync
    assert "sanctified_recipes.json" in mind_sync._EXCLUDE_NAMES


# ── 2. Gate integration WITHOUT Jev (adjudicate=None) ───────────────────

def test_run_recipe_sanctified_downgrades_red_without_jev(tmp_path):
    data_root = tmp_path / "data"
    cdir = data_root / "commands"
    ldir = data_root / "ledger"
    _write_recipe(cdir, "push-main", ["git push origin {branch}"],
                  args={"branch": {"pattern": r"^[a-z0-9._/-]+$"}})
    sanctified.sanctify(data_root, cdir, "push-main")

    asked = []
    ran = []

    async def ask(text, tier):
        asked.append((text, tier))
        return False

    async def run_step(step):
        ran.append(step)
        return "pushed ok"

    out = _run(reflex_arc.run_recipe(
        cdir, ldir, "push-main", {"branch": "main"},
        run_step=run_step, ask=ask, os_key="linux",
        classify=lambda _s: "red",
        adjudicate=None,
        data_root=data_root,
    ))
    assert asked == [], "sanctified red recipe should run without approval card"
    assert ran == ["git push origin main"]
    assert "pushed ok" in out

    records = reflex_arc._read_ledger(ldir, "push-main")
    assert records and "sanctified" in records[-1]["note"]


def test_run_recipe_metachar_in_arg_refuses_sanctification_without_jev(tmp_path):
    data_root = tmp_path / "data"
    cdir = data_root / "commands"
    ldir = data_root / "ledger"
    # Even if a recipe declares an overly permissive regex pattern,
    # resolved args with shell metacharacters MUST refuse sanctification bypass.
    _write_recipe(cdir, "loose-arg", ["echo {msg}"],
                  args={"msg": {"pattern": r"^.+$"}})
    sanctified.sanctify(data_root, cdir, "loose-arg")

    asked = []

    async def ask(text, tier):
        asked.append((text, tier))
        return False

    async def run_step(step):
        return "should not run"

    out = _run(reflex_arc.run_recipe(
        cdir, ldir, "loose-arg", {"msg": "hi; rm -rf /tmp/nope"},
        run_step=run_step, ask=ask, os_key="linux",
        classify=lambda _s: "red",
        adjudicate=None,
        data_root=data_root,
    ))
    assert len(asked) == 1 and asked[0][1] == "red"
    assert "[BLOCKED]" in out


def test_run_recipe_defcon_never_downgrades_even_when_sanctified(tmp_path):
    data_root = tmp_path / "data"
    cdir = data_root / "commands"
    ldir = data_root / "ledger"
    _write_recipe(cdir, "nuke-box", ["rm -rf /"])
    sanctified.sanctify(data_root, cdir, "nuke-box")

    asked = []

    async def ask(text, tier):
        asked.append(tier)
        return False

    async def run_step(step):
        return "must never run"

    out = _run(reflex_arc.run_recipe(
        cdir, ldir, "nuke-box", {},
        run_step=run_step, ask=ask, os_key="linux",
        classify=lambda _s: "defcon",
        adjudicate=None,
        data_root=data_root,
    ))
    assert asked == ["defcon"]
    assert "[BLOCKED]" in out


# ── 3. Gate integration WITH Jev (enforce & delegate) ───────────────────

def test_with_jev_confirming_red_still_inspects_steps_and_allows_sanctified(tmp_path):
    data_root = tmp_path / "data"
    cdir = data_root / "commands"
    ldir = data_root / "ledger"
    _write_recipe(cdir, "pub-release", ["git push origin main", "git tag v1.0"])
    sanctified.sanctify(data_root, cdir, "pub-release")

    seen_by_jev = []
    asked = []
    ran = []

    def jev_confirm_red(step, tier):
        seen_by_jev.append((step, tier))
        return SimpleNamespace(tier="red", reasons=[], mode="enforce")

    async def ask(text, tier):
        asked.append(tier)
        return False

    async def run_step(step):
        ran.append(step)
        return "ok"

    out = _run(reflex_arc.run_recipe(
        cdir, ldir, "pub-release", {},
        run_step=run_step, ask=ask, os_key="linux",
        classify=lambda _s: "red",
        adjudicate=jev_confirm_red,
        data_root=data_root,
    ))
    assert len(seen_by_jev) == 2, "Jev must still inspect every rendered step"
    assert asked == [], "Jev confirming deterministic red must not nullify sanctification"
    assert ran == ["git push origin main", "git tag v1.0"]
    assert "ok" in out


@pytest.mark.parametrize("jev_decision,expect_asked,expect_blocked", [
    (SimpleNamespace(tier="deny", reasons=["ring0 touch"], mode="enforce"), False, True),
    (SimpleNamespace(tier="defcon", reasons=["destructive"], mode="enforce"), True, True),
    (SimpleNamespace(tier="red", reasons=["scar S004 failed"], mode="enforce"), True, True),
])
def test_with_jev_deny_or_escalation_overrides_sanctification(
    tmp_path, jev_decision, expect_asked, expect_blocked
):
    data_root = tmp_path / "data"
    cdir = data_root / "commands"
    ldir = data_root / "ledger"
    _write_recipe(cdir, "guarded-op", ["python3 scripts/export.py"])
    sanctified.sanctify(data_root, cdir, "guarded-op")

    asked = []
    ran = []

    def jev_override(step, tier):
        return jev_decision

    async def ask(text, tier):
        asked.append(tier)
        return False

    async def run_step(step):
        ran.append(step)
        return "ok"

    # Base tier is "yellow" for the escalation case, "red" for deny/defcon
    base_tier = "yellow" if jev_decision.tier == "red" else "red"
    out = _run(reflex_arc.run_recipe(
        cdir, ldir, "guarded-op", {},
        run_step=run_step, ask=ask, os_key="linux",
        classify=lambda _s: base_tier,
        adjudicate=jev_override,
        data_root=data_root,
    ))
    assert ran == []
    assert bool(asked) is expect_asked
    if expect_blocked:
        assert "BLOCKED" in out or "DENIED" in out.upper()


# ── 4. Armoury index & approval card metadata ───────────────────────────

def test_armoury_index_marks_intact_sanctified_recipes(tmp_path):
    data_root = tmp_path / "data"
    cdir = data_root / "commands"
    _write_recipe(cdir, "alpha-cmd", ["echo a"])
    _write_recipe(cdir, "beta-cmd", ["echo b"])
    sanctified.sanctify(data_root, cdir, "alpha-cmd")

    idx = reflex_arc.armoury_index_text(cdir, data_root=data_root)
    assert "`alpha-cmd`" in idx and "[sanctified]" in idx
    for line in idx.splitlines():
        if "`beta-cmd`" in line:
            assert "[sanctified]" not in line


def test_run_recipe_passes_card_metadata_to_ask_when_red(tmp_path):
    data_root = tmp_path / "data"
    cdir = data_root / "commands"
    ldir = data_root / "ledger"
    _write_recipe(cdir, "unsanctified-push", ["git push origin main"])
    expected_sha = sanctified.recipe_sha256(cdir, "unsanctified-push")

    cards = []

    async def ask(text, tier, *, card=None):
        cards.append((tier, card))
        return False

    async def run_step(step):
        return "ok"

    _run(reflex_arc.run_recipe(
        cdir, ldir, "unsanctified-push", {},
        run_step=run_step, ask=ask, os_key="linux",
        classify=lambda _s: "red",
        data_root=data_root,
    ))
    assert len(cards) == 1
    assert cards[0][0] == "red"
    assert cards[0][1]["recipe_name"] == "unsanctified-push"
    assert cards[0][1]["recipe_sha256"] == expected_sha


def test_ui_approval_exposes_recipe_metadata_and_get_pending():
    async def scenario():
        card = {"recipe_name": "deploy-prod", "recipe_sha256": "a" * 64}
        task = asyncio.create_task(ui_approval.ask_everywhere(
            "Command 'deploy-prod'", "red", emit=None, hub=None, card=card,
            timeout_seconds=5.0,
        ))
        await asyncio.sleep(0.05)
        rows = ui_approval.pending()
        match = [r for r in rows if r.get("recipe_name") == "deploy-prod"]
        assert len(match) == 1
        aid = match[0]["approval_id"]
        assert match[0]["recipe_sha256"] == "a" * 64
        got = ui_approval.get_pending(aid)
        assert got is not None and got["recipe_name"] == "deploy-prod"
        ui_approval.resolve(aid, True, surface="tower")
        assert await task == "allowed"

    _run(scenario())


# ── 5. Tower API: /api/approval/<id> sanctify + /api/sanctified ─────────

def test_tower_approval_sanctify_and_revoke_endpoints(tmp_path, monkeypatch):
    from tower.app import create_tower
    from tower.keychain_routes import APPROVAL_HEADER

    data_root = tmp_path / "data"
    mem_dir = data_root / "memory"
    cdir = data_root / "commands"
    mem_dir.mkdir(parents=True)
    _write_recipe(cdir, "site-deploy", ["git push origin main"])
    sha = sanctified.recipe_sha256(cdir, "site-deploy")

    monkeypatch.setenv("AEDELGARD_COMMANDS_DIR", str(cdir))
    fake_agent = SimpleNamespace(memory=SimpleNamespace(memory_dir=mem_dir))
    app = create_tower(fake_agent)
    app.config["TESTING"] = True
    token = app.config.get("APPROVAL_TOKEN", "")
    headers = {APPROVAL_HEADER: token} if token else {}

    client = app.test_client()

    # Seed a pending red recipe approval directly
    loop = asyncio.new_event_loop()
    try:
        fut = loop.create_future()
        aid = "test-sanctify-approval-1"
        ui_approval._pending[aid] = {
            "fut": fut, "loop": loop, "command": "Command 'site-deploy'",
            "tier": "red", "ts": 0.0, "seen": False, "deadline": 1e18,
            "timeout_minutes": 30, "surface": None,
            "recipe_name": "site-deploy", "recipe_sha256": sha,
            "delivered": {"edge": "registered", "tower": "registered"},
        }
        resp = client.post(f"/api/approval/{aid}",
                           json={"allow": True, "sanctify": True},
                           headers=headers)
        assert resp.status_code == 200, resp.get_data(as_text=True)
        body = resp.get_json()
        assert body["allow"] is True and body["sanctified"] is True
        assert sanctified.is_sanctified(data_root, cdir, "site-deploy") == (True, "ok")

        # GET /api/sanctified lists it as intact
        r_list = client.get("/api/sanctified")
        assert r_list.status_code == 200
        recipes = r_list.get_json()["recipes"]
        assert any(r["name"] == "site-deploy" and r["intact"] is True for r in recipes)

        # DELETE /api/sanctified/<name> revokes it (and requires approval token)
        r_del_noauth = client.delete("/api/sanctified/site-deploy")
        if token:
            assert r_del_noauth.status_code == 403
        r_del = client.delete("/api/sanctified/site-deploy", headers=headers)
        assert r_del.status_code == 200
        assert sanctified.is_sanctified(data_root, cdir, "site-deploy")[0] is False
    finally:
        ui_approval._pending.pop("test-sanctify-approval-1", None)
        loop.close()


def test_tower_approval_sanctify_ignores_defcon_and_toctou_mismatch(tmp_path, monkeypatch):
    from tower.app import create_tower
    from tower.keychain_routes import APPROVAL_HEADER

    data_root = tmp_path / "data"
    mem_dir = data_root / "memory"
    cdir = data_root / "commands"
    mem_dir.mkdir(parents=True)
    _write_recipe(cdir, "changed-cmd", ["git push origin main"])

    monkeypatch.setenv("AEDELGARD_COMMANDS_DIR", str(cdir))
    fake_agent = SimpleNamespace(memory=SimpleNamespace(memory_dir=mem_dir))
    app = create_tower(fake_agent)
    app.config["TESTING"] = True
    token = app.config.get("APPROVAL_TOKEN", "")
    headers = {APPROVAL_HEADER: token} if token else {}
    client = app.test_client()

    loop = asyncio.new_event_loop()
    try:
        # 1) TOCTOU: recipe_sha256 does not match live file -> must NOT sanctify
        aid1 = "test-toctou-1"
        ui_approval._pending[aid1] = {
            "fut": loop.create_future(), "loop": loop, "command": "x",
            "tier": "red", "ts": 0.0, "seen": False, "deadline": 1e18,
            "timeout_minutes": 30, "surface": None,
            "recipe_name": "changed-cmd", "recipe_sha256": "f" * 64,
            "delivered": {"edge": "registered", "tower": "registered"},
        }
        r1 = client.post(f"/api/approval/{aid1}",
                         json={"allow": True, "sanctify": True},
                         headers=headers)
        assert r1.status_code == 200
        assert r1.get_json().get("sanctified") is False
        assert sanctified.is_sanctified(data_root, cdir, "changed-cmd")[0] is False

        # 2) defcon: must NOT sanctify even if hash matches
        sha = sanctified.recipe_sha256(cdir, "changed-cmd")
        aid2 = "test-defcon-1"
        ui_approval._pending[aid2] = {
            "fut": loop.create_future(), "loop": loop, "command": "x",
            "tier": "defcon", "ts": 0.0, "seen": False, "deadline": 1e18,
            "timeout_minutes": 30, "surface": None,
            "recipe_name": "changed-cmd", "recipe_sha256": sha,
            "delivered": {"edge": "registered", "tower": "registered"},
        }
        r2 = client.post(f"/api/approval/{aid2}",
                         json={"allow": True, "sanctify": True},
                         headers=headers)
        assert r2.status_code == 200
        assert r2.get_json().get("sanctified") is False
        assert sanctified.is_sanctified(data_root, cdir, "changed-cmd")[0] is False
    finally:
        ui_approval._pending.pop("test-toctou-1", None)
        ui_approval._pending.pop("test-defcon-1", None)
        loop.close()


def test_safety_py_not_grown():
    safety_lines = Path("harness/safety.py").read_text(encoding="utf-8").splitlines()
    assert len(safety_lines) <= 1500
