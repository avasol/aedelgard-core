"""The liveries: three complete colour sets, readable, remembered, and — for the
default — identical to the stylesheet's own values."""
from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from harness.livery_picker import DEFAULT_SKIN, TOKEN_KEYS, LiveryPickerStore, _contrast_ratio  # noqa: E402

SKINS = ("obsidian-gold", "starlight-silver", "forest-moss")


def test_three_liveries_each_declare_every_token():
    store = LiveryPickerStore("unused")
    skins = store.list_skins()
    assert tuple(s["id"] for s in skins) == SKINS
    assert [s["name"] for s in skins] == ["Obsidian Gold", "Starlight Silver", "Forest Moss"]
    for s in skins:
        # a livery that left a token out would inherit it from the one worn before
        assert tuple(k for k in s if k.startswith("--")) == TOKEN_KEYS, s["id"]
        r, g, b = (int(s["--amber"][i:i + 2], 16) for i in (1, 3, 5))
        assert s["--amber-rgb"] == f"{r},{g},{b}", s["id"]       # the rgb twin matches the hex


@pytest.mark.parametrize("skin", SKINS)
def test_every_livery_is_readable(skin):
    t = LiveryPickerStore("unused").tokens(skin)
    assert _contrast_ratio(t["--ink"], t["--bg"]) >= 7
    assert _contrast_ratio(t["--ink-strong"], t["--bg"]) >= 7
    assert _contrast_ratio(t["--ink-dim"], t["--panel"]) >= 4.5
    assert _contrast_ratio(t["--faint"], t["--panel"]) >= 4.5
    assert _contrast_ratio(t["--muted"], t["--bg"]) >= 4.5
    assert _contrast_ratio(t["--on-amber"], t["--amber"]) >= 7     # text on the accent
    assert _contrast_ratio(t["--amber"], t["--bg"]) >= 4.5         # the accent as text


def test_the_default_livery_is_the_stylesheets_own_values():
    """Obsidian Gold must change nothing: a body that never chooses looks as before."""
    css = (ROOT / "tower/static/aedelgard-uniform.css").read_text(encoding="utf-8")
    root = css[css.index(":root"):css.index("}", css.index(":root"))]
    declared = dict(re.findall(r"(--[a-z0-9-]+)\s*:\s*([^;]+);", root))
    tokens = LiveryPickerStore("unused").tokens(DEFAULT_SKIN)
    for key in TOKEN_KEYS:
        if key == "--col-max":
            continue                                               # declared by the chat sheet
        assert declared.get(key, "").strip().lower() == tokens[key].lower(), key


def test_the_choice_is_kept_and_a_bad_file_is_the_default(tmp_path):
    store = LiveryPickerStore(tmp_path)
    assert store.active() == DEFAULT_SKIN                          # nothing chosen yet
    got = store.select_skin("forest-moss")
    assert got["active_skin"] == "forest-moss" and got["tokens"]["--amber"] == "#a8d8a8"
    assert "--bg: #0a0f0a;" in got["css_text"]
    assert LiveryPickerStore(tmp_path).active() == "forest-moss"   # a new store reads it back
    assert LiveryPickerStore(tmp_path).tokens()["--bg"] == "#0a0f0a"
    (tmp_path / "config" / "livery.json").write_text("{not json", encoding="utf-8")
    assert LiveryPickerStore(tmp_path).active() == DEFAULT_SKIN
    (tmp_path / "config" / "livery.json").write_text('{"active_skin": "neon-pink"}', encoding="utf-8")
    assert LiveryPickerStore(tmp_path).active() == DEFAULT_SKIN
    with pytest.raises(ValueError):
        store.select_skin("neon-pink")


def test_the_api_says_which_livery_is_worn(tmp_path):
    from unittest.mock import MagicMock
    from tower.app import create_tower
    (tmp_path / "config").mkdir()
    (tmp_path / "memory").mkdir()
    agent = MagicMock()                                            # its data root is tmp_path
    agent.memory.config_dir, agent.memory.memory_dir = str(tmp_path / "config"), str(tmp_path / "memory")
    client = create_tower(agent=agent, scheduler=None).test_client()
    first = client.get("/api/next-ui/livery").get_json()
    assert [s["id"] for s in first["skins"]] == list(SKINS)
    assert first["active"] == DEFAULT_SKIN and first["tokens"]["--amber"] == "#e8b878"
    chosen = client.post("/api/next-ui/livery", json={"action": "select", "skin_id": "starlight-silver"}).get_json()
    assert chosen["active_skin"] == "starlight-silver"
    after = client.get("/api/next-ui/livery").get_json()
    assert after["active"] == "starlight-silver" and after["tokens"]["--amber"] == "#b8b0d8"
    assert (tmp_path / "config" / "livery.json").is_file()         # kept beside the body's other config


def test_the_logo_tile_follows_the_livery():
    chat = (ROOT / "tower/templates/chat.html").read_text(encoding="utf-8")
    css = (ROOT / "tower/static/aedelgard-uniform.css").read_text(encoding="utf-8")
    assert 'class="ae-logo ae-tile"' in chat                       # inline, so tokens reach it
    assert ".ae-tile rect{fill:var(--amber)}" in css
    assert "stroke:var(--bg)" in css[css.index(".ae-tile path"):css.index(".ae-tile circle")]
    tile = (ROOT / "tower/static/logo-tile.svg").read_text(encoding="utf-8")
    assert "M400 338H624L576 686H448Z" in tile                     # the same keystone as the mark
    assert "http://www.w3.org/2000/svg" in tile and tile.count("http") == 1


def test_pages_leave_the_body_already_dressed(tmp_path):
    """No flash of the default colours: the chosen livery is on the page when it arrives."""
    from unittest.mock import MagicMock
    from tower.app import create_tower
    (tmp_path / "config").mkdir()
    (tmp_path / "memory").mkdir()
    agent = MagicMock()
    agent.memory.config_dir, agent.memory.memory_dir = str(tmp_path / "config"), str(tmp_path / "memory")
    client = create_tower(agent=agent, scheduler=None).test_client()
    plain = client.get("/palace").get_data(as_text=True)
    assert '<html lang="en">' in plain and "data-livery" not in plain[:300]    # the default is left alone
    client.post("/api/next-ui/livery", json={"action": "select", "skin_id": "forest-moss"})
    worn = client.get("/palace").get_data(as_text=True)
    head = worn[:worn.index(">", worn.index("<html")) + 1]
    assert 'data-livery="forest-moss"' in head and "--bg:#0a0f0a" in head and "--amber:#a8d8a8" in head
    assert worn.count("<html") == 1
    api = client.get("/api/next-ui/livery")
    assert api.mimetype == "application/json" and "data-livery" not in api.get_data(as_text=True)
    client.post("/api/next-ui/livery", json={"action": "select", "skin_id": DEFAULT_SKIN})
    assert client.get("/palace").get_data(as_text=True) == plain               # and back, byte for byte
