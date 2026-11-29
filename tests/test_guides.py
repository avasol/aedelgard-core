"""SPEC_guides.md: one guide record, two doors (site + app). Written first, by the planner."""
import json
import re
from pathlib import Path

import pytest

from harness import commands as cm
from harness import guides
from harness import keyring as kr

ROOT = Path(__file__).resolve().parent.parent
GDIR = ROOT / "tower" / "guides"


# ── the snapshot (§1, §2, §5) ───────────────────────────────────────────────

def test_snapshot_lives_inside_the_mind():
    assert guides.GUIDES_DIR.resolve() == GDIR.resolve()
    for name in ("channels.json", "providers.json"):
        assert (GDIR / name).is_file()


@pytest.mark.parametrize("kind", ["channels", "providers"])
def test_snapshot_is_well_formed(kind):
    doc = guides.load(kind)
    assert guides.validate(doc) == []
    assert doc["kind"] == ("channel-guides" if kind == "channels" else "provider-guides")
    for g in doc["guides"]:
        assert re.fullmatch(r"[a-z0-9-]+\.svg", g["logo"])
        assert (GDIR / "logos" / g["logo"]).is_file()
        assert g["web"] == f"https://aedelgard.com/{kind}#{g['id']}"
        for s in g["steps"]:
            for col in ("new", "daily", "how"):
                assert s[col].strip()
            url = (s.get("link") or {}).get("url")
            if url:
                assert url.startswith("https://") or url.startswith("http://127.0.0.1"), url


def test_provider_guide_slots_are_real_keyring_slots():
    for g in guides.load("providers")["guides"]:
        for k in g["keys"]:
            assert k["slot"] in kr.PROVIDER_SLOTS
        assert any(s.get("key") in kr.PROVIDER_SLOTS for s in g["steps"])


def test_berget_has_a_guide():
    g = guides.get("providers", "berget")
    assert g is not None and g["logo"] == "berget.svg"
    assert guides.get("providers", "nope") is None
    assert guides.get("bogus", "berget") is None


def test_validate_catches_bad_records():
    doc = json.loads((GDIR / "providers.json").read_text())
    doc["guides"][0]["logo"] = "../../etc/passwd"
    doc["guides"][1]["steps"][0]["link"] = {"label": "x", "url": "javascript:alert(1)"}
    del doc["guides"][2]["web"]
    errs = guides.validate(doc)
    assert len(errs) >= 3


def test_discord_guide_pairs_instead_of_asking_for_a_user_id():
    g = guides.get("channels", "discord")
    ids = [s["id"] for s in g["steps"]]
    assert "user-id" not in ids
    assert any(s.get("key") == "discord" for s in g["steps"])
    assert any(s.get("pair") for s in g["steps"])
    assert g["ext"] == "aedelgard-discord"


# ── /coms (§3.1) ────────────────────────────────────────────────────────────

class Ctx:
    def __init__(self, states=None, held=("anthropic",)):
        self._states = states or {}
        self._held = list(held)
    def held_providers(self): return list(self._held)
    def catalogue(self): return [{"id": "claude-x", "provider": "anthropic", "label": "Claude X",
                                  "tier": "flagship", "status": "active"}]
    def current_model(self): return ("anthropic", "claude-x")
    def channel_states(self): return dict(self._states)


def test_coms_is_a_registered_choice_command():
    names = [c.name for c in cm.registry()]
    assert "coms" in names
    assert {x["name"]: x["arg"] for x in cm.describe(cm.registry())}["coms"] == "choice"


def _run(name, args, ctx):
    cmd = {c.name: c for c in cm.registry()}[name]
    return cmd.handler(ctx, args)


def test_coms_lists_this_window_then_every_channel_guide():
    out = _run("coms", "", Ctx())
    assert out["kind"] == "choice"
    opts = out["options"]
    assert opts[0]["label"] == "This window" and opts[0]["hint"] == "always on"
    assert "href" not in opts[0]
    labels = [o["label"] for o in opts[1:]]
    assert labels == [g["title"] for g in guides.load("channels")["guides"]]


def test_coms_today_and_next_open_the_guide_planned_is_disabled():
    by = {o["label"]: o for o in _run("coms", "", Ctx())["options"]}
    for g in guides.load("channels")["guides"]:
        o = by[g["title"]]
        assert o["web"] == g["web"]
        if g["status"] in ("today", "next"):
            assert o["href"] == f"/guide/channels/{g['id']}"
            assert not o.get("disabled")
        else:
            assert o.get("disabled") is True
            assert "href" not in o
            assert "planned" in o["hint"]


def test_coms_shows_connected_from_the_runtime_and_tolerates_no_runtime():
    by = {o["label"]: o for o in _run("coms", "", Ctx(states={"aedelgard-discord": "connected"}))["options"]}
    assert "connected" in by["Discord"]["hint"]

    class Bare:  # a door without channel_states must still work
        def held_providers(self): return []
        def catalogue(self): return []
        def current_model(self): return None
    assert _run("coms", "", Bare())["kind"] == "choice"


def test_coms_with_an_id_answers_in_text_for_doors_without_pages():
    out = _run("coms", "discord", Ctx())
    assert out["kind"] == "text"
    assert "/guide/channels/discord" in out["text"]
    assert "https://aedelgard.com/channels#discord" in out["text"]


# ── /model add (§3.3) ───────────────────────────────────────────────────────

def test_model_offers_add_a_model_last():
    opts = _run("model", "", Ctx())["options"]
    assert opts[-1]["label"] == "Add a model…"
    assert opts[-1]["value"] == "model add"


def test_model_add_flow_and_provider_guides_say_model_not_brain():
    import json
    shown = json.dumps([_run("model", "", Ctx()), _run("model", "", Ctx(held=())),
                        _run("model", "add", Ctx(held=())), guides.load("providers")],
                       ensure_ascii=False)
    assert "brain" not in shown.lower()


def test_model_add_lists_unheld_provider_guides():
    out = _run("model", "add", Ctx(held=("anthropic",)))
    assert out["kind"] == "choice"
    hrefs = {o.get("href") for o in out["options"]}
    assert "/guide/providers/berget" in hrefs
    assert "/guide/providers/anthropic" not in hrefs
    for o in out["options"]:
        assert o["web"].startswith("https://aedelgard.com/providers#")


def test_model_add_with_everything_held_says_so():
    held = tuple(g["id"] for g in guides.load("providers")["guides"])
    out = _run("model", "add", Ctx(held=held))
    assert out["kind"] == "text"


# ── the app pages (§3.2, §3.3) ──────────────────────────────────────────────

@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.delenv("AEDELGARD_AEDK", raising=False)
    monkeypatch.setenv("AEDELGARD_DOTENV", str(tmp_path / ".env"))
    monkeypatch.setenv("AGENT_PROVIDER", "anthropic")
    (tmp_path / "consent.json").write_text(json.dumps({"accepted": True}))
    from tower.app import create_tower
    app = create_tower(agent=None, scheduler=None)
    app.config["TESTING"] = True
    return app.test_client()


def test_guide_page_for_berget(client):
    r = client.get("/guide/providers/berget")
    assert r.status_code == 200
    html = r.get_data(as_text=True)
    assert "Berget AI (Sweden)" in html
    assert '/guides/logos/berget.svg' in html
    assert "https://aedelgard.com/providers#berget" in html
    for col in ("New to this", "I use keys daily", "How and why it works"):
        assert col in html
    assert 'type="password"' in html
    assert 'data-slot="berget"' in html
    assert "/api/keys/berget/test" in html or "/test" in html


def test_guide_page_for_discord_has_pair(client):
    html = client.get("/guide/channels/discord").get_data(as_text=True)
    assert 'data-slot="discord"' in html
    assert "data-pair=\"aedelgard-discord\"" in html
    assert "Your mind does this" in html


def test_guide_page_unknown_is_404(client):
    assert client.get("/guide/providers/nope").status_code == 404
    assert client.get("/guide/bogus/berget").status_code == 404


def test_guide_text_is_escaped(client, monkeypatch):
    real = guides.get
    def evil(kind, gid):
        g = real(kind, gid)
        if g:
            g = json.loads(json.dumps(g))
            g["you_need"] = "<script>alert(1)</script>"
        return g
    monkeypatch.setattr(guides, "get", evil)
    html = client.get("/guide/providers/berget").get_data(as_text=True)
    assert "<script>alert(1)</script>" not in html


def test_logo_route(client):
    r = client.get("/guides/logos/berget.svg")
    assert r.status_code == 200
    assert r.mimetype == "image/svg+xml"
    assert r.headers.get("X-Content-Type-Options") == "nosniff"
    for bad in ("../channels.json", "..%2Fchannels.json", "BERGET.svg", "berget.png", "x.svg"):
        assert client.get(f"/guides/logos/{bad}").status_code == 404


def test_keys_page_drops_comms_and_links_guides(client):
    html = client.get("/keys").get_data(as_text=True)
    assert "Communication channels" not in html
    assert 'id="comms"' not in html
    assert "/guide/providers/" in html


def test_web_chat_follows_same_origin_href_only():
    js = (ROOT / "tower" / "templates" / "chat.html").read_text()
    assert "o.href" in js
    assert re.search(r"o\.href.{0,120}(startsWith\('/'\)|charAt\(0\)===?'/'|indexOf\('/'\)===?0)", js, re.S)
    assert re.search(r"o\.href[\s\S]{0,240}'//'", js)  # protocol-relative paths refused


# ── pairing on the in-core Discord adapter (§3.4) ───────────────────────────

def test_owner_gate_binding_or_env(tmp_path):
    from discord_bot import owner_gate as og
    from harness.channel_owners import Owners
    assert og.is_owner(tmp_path, 42, authorized_id=42)
    assert not og.is_owner(tmp_path, 7, authorized_id=42)
    assert not og.is_owner(tmp_path, 7, authorized_id=0)
    Owners(tmp_path).bind("aedelgard-discord", "7", name="owner_a")
    assert og.is_owner(tmp_path, 7, authorized_id=0)


def test_owner_gate_pairs_with_the_code_and_counts_strangers(tmp_path):
    from discord_bot import owner_gate as og
    from harness.channel_owners import Owners
    o = Owners(tmp_path)
    assert og.handle_stranger(tmp_path, 9, "hello there", conv="dm:9", name="x") is False
    assert o.strangers("aedelgard-discord")
    code = o.start_pairing("aedelgard-discord")
    assert og.handle_stranger(tmp_path, 9, "  " + code.upper() + " ", conv="dm:9", name="x") is True
    assert og.is_owner(tmp_path, 9, authorized_id=0)


def test_in_core_bot_uses_the_gate():
    src = (ROOT / "discord_bot" / "bot.py").read_text()
    assert "owner_gate" in src
    assert "handle_stranger" in src


def test_deliveries_reach_a_paired_owner_without_a_user_id(tmp_path):
    from discord_bot import owner_gate as og
    from harness.channel_owners import Owners
    assert og.owner_id(tmp_path, 42) == 42
    assert og.owner_id(tmp_path, 0) == 0
    Owners(tmp_path).bind("aedelgard-discord", "77", name="owner_a")
    assert og.owner_id(tmp_path, 0) == 77
    assert og.owner_id(tmp_path, 42) == 42
    src = (ROOT / "discord_bot" / "bot.py").read_text()
    assert "owner_gate.owner_id(" in src


def test_choices_carry_the_logo():
    for o in _run("coms", "", Ctx())["options"][1:]:
        assert re.fullmatch(r"/guides/logos/[a-z0-9-]+\.svg", o["icon"])
    for o in _run("model", "add", Ctx(held=()))["options"]:
        assert re.fullmatch(r"/guides/logos/[a-z0-9-]+\.svg", o["icon"])
    js = (ROOT / "tower" / "templates" / "chat.html").read_text()
    assert "o.icon" in js and "indexOf('/guides/logos/')===0" in js


def test_template_links_work_in_the_app_too(client):
    html = client.get("/guide/channels/discord").get_data(as_text=True)
    assert 'name="app_id"' in html
    assert 'pattern="^[0-9]{17,20}$"' in html
    assert 'data-template="https://discord.com/oauth2/authorize?client_id={app_id}&amp;scope=' in html
    assert "encodeURIComponent" in html
    assert "General Information" in html
