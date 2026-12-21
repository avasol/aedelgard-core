"""The daily-log caps are the mind's own (harness/prompt_budget.py "caps"):
the uncached daily_context layer is cut, not told, at a size the mind sets in
config/prompt_budget.json. The files on disk are never changed."""
from __future__ import annotations

import datetime
import json

from _prompt_body import make_body, make_tower
from harness import daily_digest, prompt_budget


def _caps(root, caps):
    (root / "config" / "prompt_budget.json").write_text(json.dumps({"caps": caps}), encoding="utf-8")


def _long_today(root, n=60):
    name = datetime.datetime.now().strftime("%Y-%m-%d.md")
    text = "".join(f"\n- **{8 + i // 6:02d}:{(i % 6) * 10:02d}:** step {i:02d} " + "detail " * 60 + "\n"
                   for i in range(n))
    (root / "memory" / name).write_text(text, encoding="utf-8")
    return name, text


def _today_part(m, name):
    return next(t for lid, t in m._dynamic_parts()
                if lid == "daily_context" and f"# Daily Log ({name})" in t)


def test_the_caps_default_to_the_shipped_sizes_and_the_file_overrides_them():
    root, _ = make_body()
    assert prompt_budget.load_caps(root / "config") == {"daily_today": 8000, "daily_yesterday": 8000}
    _caps(root, {"daily_today": 3000, "daily_yesterday": 0, "soul": 5})
    assert prompt_budget.load_caps(root / "config") == {"daily_today": 3000}
    (root / "config" / "prompt_budget.json").write_text("{broken", encoding="utf-8")
    assert prompt_budget.load_caps(root / "config") == prompt_budget.DEFAULT_CAPS


def test_a_layer_budget_file_without_caps_keeps_the_default_caps():
    root, _ = make_body()
    (root / "config" / "prompt_budget.json").write_text(json.dumps({"layers": {"soul": 6000}}), encoding="utf-8")
    assert prompt_budget.load_caps(root / "config") == prompt_budget.DEFAULT_CAPS


def test_the_minds_cap_cuts_today_to_the_newest_part_and_names_the_file():
    root, m = make_body()
    name, text = _long_today(root)
    _caps(root, {"daily_today": 3000})
    part = _today_part(m, name)
    body = part.split("\n\n", 1)[1]
    assert len(body) <= 3000
    assert "step 59" in body and "step 00" not in body                # newest kept
    assert f"earlier entries omitted — verbatim in memory/{name})_" in body
    assert (root / "memory" / name).read_text(encoding="utf-8") == text  # disk untouched


def test_a_lifted_cap_lets_today_ride_whole():
    root, m = make_body()
    name, text = _long_today(root)
    _caps(root, {"daily_today": 0})
    assert len(_today_part(m, name)) > 8000
    assert "omitted" not in _today_part(m, name)


def test_lean_today_with_no_cap_keeps_every_entry():
    _head, entries = daily_digest.split_entries("".join(
        f"\n- **09:{i:02d}:** " + "x" * 500 + "\n" for i in range(40)))
    out = daily_digest.lean_today("".join(entries), max_chars=None)
    assert len(daily_digest.split_entries(out)[1]) == 40


def test_prompt_studio_shows_the_daily_caps():
    root, _memory, client = make_tower()
    _caps(root, {"daily_today": 4000})
    rows = {r["id"]: r for r in client.get("/api/prompt/anatomy").get_json()["layers"]}
    assert rows["daily_context"]["cap"] == {"today": 4000, "yesterday": 8000}
    assert "cap" not in rows["soul"]
