"""Acceptance tests — The Lean Daily (docs/SPEC_lean_daily.md)."""
from datetime import datetime, timedelta

import pytest

from harness import daily_digest as dd

TODAY = (
    "\n- **10:00:** Resumed work on the bell.\n"
    "\n- **10:10:** [chat:tower] User: Proceed please....\n"
    "\n- **10:11:** [chat:drone] User: [SYSTEM:DRONE_DONE] Background drone job(s) have ended.\n\n-...\n"
    "\n- **10:20:** Merged 074e8db; suite 3706 pass.\n"
)

CRIER = ("**THE CRIER — this body updated itself to v1.28.22-mind THE VOLATILE TAIL.** "
         "Lower running cost: the parts of the prompt that change every turn now travel at the end.")
LONG = "word " * 100

YESTERDAY = (
    "\n- **08:00:** " + CRIER + "\n"
    "\n- **10:10:** [chat:tower] User: Proceed please....\n"
    "\n- **11:42:** rollover on drone: 2 exchange(s) carried, ~147497 → ~4759 tokens\n"
    "\n- **12:30:** " + LONG + "\n"
    "\n- **13:00:** Short milestone kept.\n"
)


def test_split_entries_counts_and_continuations():
    head, entries = dd.split_entries(TODAY)
    assert len(entries) == 4
    assert "-..." in entries[2]          # continuation stays with its entry
    assert head.strip() == ""


def test_lean_today_drops_chat_entries_whole():
    out = dd.lean_today(TODAY)
    assert "[chat:" not in out
    assert "DRONE_DONE" not in out
    assert "-...\n" not in out.replace("_(", "")  # continuation gone too


def test_lean_today_keeps_other_entries_verbatim_in_order():
    out = dd.lean_today(TODAY)
    a = out.index("- **10:00:** Resumed work on the bell.")
    b = out.index("- **10:20:** Merged 074e8db; suite 3706 pass.")
    assert a < b


def test_lean_today_omission_note():
    out = dd.lean_today(TODAY)
    assert "_(2 chat echo lines omitted — verbatim in memory/journal/)_" in out


def test_lean_today_no_note_when_nothing_dropped():
    text = "\n- **10:00:** only work.\n"
    out = dd.lean_today(text)
    assert "omitted" not in out
    assert "- **10:00:** only work." in out


def test_digest_drops_chat_and_rollover():
    out = dd.digest_yesterday(YESTERDAY, "2026-10-24.md")
    assert "[chat:" not in out
    assert "rollover on" not in out
    assert "Short milestone kept." in out


def test_digest_cuts_crier_to_title():
    out = dd.digest_yesterday(YESTERDAY, "2026-10-24.md")
    assert "v1.28.22-mind THE VOLATILE TAIL.**" in out
    assert "Lower running cost" not in out


def test_digest_caps_long_entries():
    out = dd.digest_yesterday(YESTERDAY, "2026-10-24.md")
    line = [l for l in out.splitlines() if l.startswith("- **12:30:**")][0]
    body = line[len("- **12:30:** "):]
    assert len(body) <= 241
    assert body.endswith("…")
    assert "  " not in body


def test_digest_way_back_pointer():
    out = dd.digest_yesterday(YESTERDAY, "2026-10-24.md")
    assert out.lstrip().startswith("_Digest — full text: memory/2026-10-24.md_")


@pytest.mark.parametrize("fn", ["lean_today", "digest_yesterday"])
def test_never_raises_on_odd_input(fn):
    f = getattr(dd, fn)
    args = ("",) if fn == "lean_today" else ("", "x.md")
    assert isinstance(f(*args), str)


# ── wiring ───────────────────────────────────────────────────────

def _mm(tmp_path, monkeypatch):
    monkeypatch.setenv("PALACE_WAKE_UP_INJECT", "0")
    from harness.memory import MemoryManager
    cfg = tmp_path / "config"; cfg.mkdir()
    mem = tmp_path / "memory"; mem.mkdir()
    now = datetime.now()
    (mem / now.strftime("%Y-%m-%d.md")).write_text(TODAY, encoding="utf-8")
    yname = (now - timedelta(days=1)).strftime("%Y-%m-%d.md")
    (mem / yname).write_text(YESTERDAY, encoding="utf-8")
    return MemoryManager(config_dir=str(cfg), memory_dir=str(mem)), mem, yname


def test_dynamic_text_is_lean(tmp_path, monkeypatch):
    monkeypatch.delenv("AEDELGARD_LEAN_DAILY", raising=False)
    m, mem, yname = _mm(tmp_path, monkeypatch)
    out = m.build_dynamic_text()
    assert "[chat:" not in out
    assert f"# Daily Log ({yname}, digest)" in out
    assert "Resumed work on the bell." in out


def test_files_on_disk_unchanged(tmp_path, monkeypatch):
    m, mem, yname = _mm(tmp_path, monkeypatch)
    m.build_dynamic_text()
    assert (mem / yname).read_text(encoding="utf-8") == YESTERDAY
    assert (mem / datetime.now().strftime("%Y-%m-%d.md")).read_text(encoding="utf-8") == TODAY


def test_opt_out_restores_verbatim(tmp_path, monkeypatch):
    monkeypatch.setenv("AEDELGARD_LEAN_DAILY", "0")
    m, mem, yname = _mm(tmp_path, monkeypatch)
    out = m.build_dynamic_text()
    assert "[chat:tower] User: Proceed please...." in out
    assert f"# Daily Log ({yname})" in out
    assert "digest" not in out


def test_falls_back_to_verbatim_if_digest_raises(tmp_path, monkeypatch):
    monkeypatch.delenv("AEDELGARD_LEAN_DAILY", raising=False)
    m, mem, yname = _mm(tmp_path, monkeypatch)

    def boom(*a, **k):
        raise RuntimeError("x")
    monkeypatch.setattr(dd, "lean_today", boom)
    monkeypatch.setattr(dd, "digest_yesterday", boom)
    out = m.build_dynamic_text()
    assert "[chat:tower] User: Proceed please...." in out
    assert "Resumed work on the bell." in out


# ── THE FACT KEEP (docs/SPEC_lean_daily.md) ─────────────────────────

def _capped_line(body):
    out = dd.digest_yesterday("- **09:00:** " + body + "\n", "y.md")
    return [l for l in out.splitlines() if l.startswith("- **09:00:**")][0][len("- **09:00:** "):]


def test_fact_keep_appends_cut_off_ids_in_order():
    body = "kept abc1234 " + "w " * 130 + "late v1.2.3-mind then fed4321 and abc1234 again"
    line = _capped_line(body)
    head, sep, ids = line.partition("… (ids: ")
    assert sep and len(head) <= 240
    assert ids == "v1.2.3-mind, fed4321)"


def test_fact_keep_nothing_lost_nothing_appended():
    line = _capped_line("abc1234 " + "w " * 200)
    assert line.endswith("…") and "(ids:" not in line


def test_fact_keep_short_entry_untouched():
    assert _capped_line("short abc1234") == "short abc1234"
