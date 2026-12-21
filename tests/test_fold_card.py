"""THE FOLD CARD (docs/SPEC_fold_card.md)."""
import datetime as dt
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

from harness import daily_digest
from harness import fold

ROOT = Path(__file__).resolve().parent.parent


def test_facts_versions_and_hex_ids_unique_in_order():
    text = ("Released v1.28.26-mind at aa564cf; drone 3d98bcc255cc; "
            "again aa564cf; word deadbeef has no digit? it does not: decade effaced; "
            "sha 1e876a91 and 1.2.3")
    assert fold.facts(text) == ["v1.28.26-mind", "aa564cf", "3d98bcc255cc",
                                "1e876a91", "1.2.3"]
    assert fold.facts(None) == []


def test_report_counts_and_lost_order():
    original = "commit abc1234 then v1.0.0 then 9999fff1 " + "x" * 58
    folded = "commit abc1234 then"
    r = fold.report(original, folded)
    assert set(r) == {"original_chars", "folded_chars", "cut_pct",
                      "facts_total", "facts_kept", "lost"}
    assert r["original_chars"] == len(original) and r["folded_chars"] == len(folded)
    assert r["cut_pct"] == round(100 * (1 - len(folded) / len(original)))
    assert (r["facts_total"], r["facts_kept"]) == (3, 1)
    assert r["lost"] == ["v1.0.0", "9999fff1"]


def test_report_never_raises():
    r = fold.report("", "")
    assert r["cut_pct"] == 0 and r["facts_total"] == 0 and r["lost"] == []
    r = fold.report(None, 5)
    assert r["original_chars"] == 0 and r["lost"] == []


def _logs(tmp_path):
    mem = tmp_path / "memory"
    mem.mkdir()
    y = ("- **10:00:** merged abc1234 " + "y" * 300 + " tail fed4321\n"
         "- **11:00:** [chat:1] User: hi 7777aaa\n")
    t = "- **09:00:** today 1234abc\n- **09:05:** [chat:1] User: echo 5555bbb\n"
    (mem / "2026-10-24.md").write_text(y, encoding="utf-8")
    (mem / "2026-10-25.md").write_text(t, encoding="utf-8")
    return mem, y, t


def test_daily_folds_yesterday_then_today(tmp_path):
    mem, y, t = _logs(tmp_path)
    out = fold.daily_folds(mem, today=dt.date(2026, 10, 25))
    assert [(i["date"], i["kind"], i["file"]) for i in out] == [
        ("2026-10-24", "digest", "2026-10-24.md"), ("2026-10-25", "lean", "2026-10-25.md")]
    exp_y = fold.report(y, daily_digest.digest_yesterday(y, "2026-10-24.md"))
    exp_t = fold.report(t, daily_digest.lean_today(t))
    assert {k: out[0][k] for k in exp_y} == exp_y
    assert {k: out[1][k] for k in exp_t} == exp_t
    assert "fed4321" not in out[0]["lost"]  # THE FACT KEEP
    assert "7777aaa" in out[0]["lost"] and "5555bbb" in out[1]["lost"]


def test_daily_folds_missing_and_bad(tmp_path):
    mem, _, _ = _logs(tmp_path)
    (mem / "2026-10-24.md").unlink()
    out = fold.daily_folds(mem, today=dt.date(2026, 10, 25))
    assert [i["kind"] for i in out] == ["lean"]
    assert fold.daily_folds(tmp_path / "nope", today=dt.date(2026, 10, 25)) == []
    assert fold.daily_folds(None) == []


def _client(tmp_path, monkeypatch, mem):
    from tower.app import create_tower
    env = tmp_path / "config" / ".env"
    env.parent.mkdir(parents=True, exist_ok=True)
    env.write_text("AGENT_MODEL=claude-opus-5\n", encoding="utf-8")
    monkeypatch.setenv("AEDELGARD_DOTENV", str(env))
    a = MagicMock()
    a.model = "claude-opus-5"
    a.provider = SimpleNamespace(name="anthropic", _last_used=None, _rungs=[], _active=0)
    a.memory.config_dir = str(env.parent)
    a.memory.memory_dir = str(mem)
    return create_tower(agent=a, scheduler=None).test_client()


def test_api_fold(tmp_path, monkeypatch):
    mem, _, _ = _logs(tmp_path)
    monkeypatch.setattr(fold, "daily_folds",
                        lambda d, today=None, caps=None: [{"date": "2026-10-25", "kind": "lean"}])
    c = _client(tmp_path, monkeypatch, mem)
    r = c.get("/api/fold")
    assert r.status_code == 200
    assert r.get_json() == {"folds": [{"date": "2026-10-25", "kind": "lean"}]}


def test_api_fold_no_agent():
    from tower.app import create_tower
    r = create_tower(agent=None, scheduler=None).test_client().get("/api/fold")
    assert r.status_code == 200 and r.get_json() == {"folds": []}


def test_fold_page(tmp_path, monkeypatch):
    mem, _, _ = _logs(tmp_path)
    item = dict(date="2026-10-24", kind="digest", file="2026-10-24.md",
                original_chars=100, folded_chars=40, cut_pct=60,
                facts_total=3, facts_kept=2, lost=["<b>x</b>"])
    monkeypatch.setattr(fold, "daily_folds", lambda d, today=None, caps=None: [item])
    html = _client(tmp_path, monkeypatch, mem).get("/fold").get_data(as_text=True)
    assert "Yesterday (digest)" in html and "60% cut" in html
    assert "checkable facts kept 2/3" in html
    assert "&lt;b&gt;x&lt;/b&gt;" in html and "<b>x</b>" not in html
    assert 'href="/api/memory?date=2026-10-24"' in html and "verbatim original" in html
    assert "no model" in html.lower()


def test_fold_page_empty(tmp_path, monkeypatch):
    mem, _, _ = _logs(tmp_path)
    monkeypatch.setattr(fold, "daily_folds", lambda d, today=None, caps=None: [])
    html = _client(tmp_path, monkeypatch, mem).get("/fold").get_data(as_text=True)
    assert "Nothing folded today." in html


def test_api_memory_date_guard(tmp_path, monkeypatch):
    mem, _, _ = _logs(tmp_path)
    c = _client(tmp_path, monkeypatch, mem)
    assert c.get("/api/memory?date=2026-10-25").status_code == 200
    assert c.get("/api/memory?date=../config/x").status_code == 400
    assert c.get("/api/memory?date=2026-10-2").status_code == 400


def test_status_report_no_longer_links_fold():
    # The link moved from the top bar to the Status report (THE QUIET WINDOW), and
    # left it on 2026-11-20 with the old shell: /fold is reachable by URL.
    app = (ROOT / "tower" / "app.py").read_text(encoding="utf-8")
    assert "[fold](/fold)" not in app
