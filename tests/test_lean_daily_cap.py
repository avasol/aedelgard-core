"""Acceptance tests — daily_context cap & earlier-today digest (harness/daily_digest.py)."""
from datetime import datetime, timedelta

from harness import daily_digest as dd


def _entry(hour: int, minute: int, body: str) -> str:
    return f"\n- **{hour:02d}:{minute:02d}:** {body}\n"


def _big_day(n_entries: int = 30, body_len: int = 600) -> str:
    parts = []
    for i in range(n_entries):
        h = 8 + (i // 4)
        m = (i % 4) * 15
        commit = f"{0xa000000 + i:07x}"
        filler = f"step-{i:02d} " + ("detail " * (body_len // 7))
        parts.append(_entry(h, m, f"Milestone {i:02d} {filler} landed {commit}"))
    return "".join(parts)


# ── digest_yesterday cap ──────────────────────────────────────────

def test_digest_yesterday_caps_total_chars_and_keeps_newest():
    raw = _big_day(n_entries=45, body_len=400)
    out = dd.digest_yesterday(raw, "2026-12-17.md", max_chars=2500)
    assert len(out) <= 2500
    assert out.lstrip().startswith("_Digest — full text: memory/2026-12-17.md_")
    assert "earlier entries omitted" in out
    assert "memory/2026-12-17.md" in out
    # Newest milestone is kept; oldest was dropped to fit the budget.
    assert "Milestone 44" in out
    assert "Milestone 00" not in out


def test_digest_yesterday_chronological_order_preserved_under_cap():
    raw = _big_day(n_entries=30, body_len=350)
    out = dd.digest_yesterday(raw, "2026-12-17.md", max_chars=2200)
    idx_prev = out.index("Milestone 28")
    idx_last = out.index("Milestone 29")
    assert idx_prev < idx_last


def test_digest_yesterday_default_cap_bounds_marathon_log():
    raw = _big_day(n_entries=70, body_len=450)
    out = dd.digest_yesterday(raw, "2026-12-17.md")
    assert len(out) <= dd._YESTERDAY_MAX_CHARS
    assert "Milestone 69" in out


def test_digest_yesterday_keeps_at_least_newest_entry_when_cap_tiny():
    raw = _big_day(n_entries=5, body_len=300)
    out = dd.digest_yesterday(raw, "2026-12-17.md", max_chars=100)
    assert "Milestone 04" in out


# ── lean_today digest + cap ───────────────────────────────────────

def test_lean_today_short_log_unchanged_byte_for_byte():
    text = (
        "\n- **09:00:** Started work.\n"
        "\n- **09:10:** [chat:tower] User: hi\n"
        "\n- **09:20:** Finished work.\n"
    )
    out = dd.lean_today(text)
    assert "Started work." in out
    assert "Finished work." in out
    assert "[chat:" not in out
    assert "earlier entries omitted" not in out
    assert "_(1 chat echo lines omitted — verbatim in memory/journal/)_" in out


def test_lean_today_compacts_older_entries_and_keeps_recent_tail_verbatim():
    entries = []
    for i in range(12):
        commit = f"{0xb000000 + i:07x}"
        # Make each entry ~550 chars so total (~6.6k) exceeds max_chars=3500
        body = f"Item {i:02d} " + ("alpha " * 80) + f"commit {commit}"
        entries.append(_entry(9 + (i // 2), (i % 2) * 30, body))
    raw = "".join(entries)

    out = dd.lean_today(raw, max_chars=3500, keep_recent=3)
    assert len(out) <= 3500
    # The newest 3 entries stay verbatim (full alpha text, no ellipsis).
    for i in (9, 10, 11):
        marker = f"Item {i:02d} " + ("alpha " * 80) + f"commit {0xb000000 + i:07x}"
        assert marker in out
    # Earlier kept entries are compacted (with Fact Keep preserving their commit hash).
    earlier_lines = [l for l in out.splitlines() if "Item 08 " in l]
    assert earlier_lines, "expected Item 08 to remain in compacted older slice"
    assert "…" in earlier_lines[0]
    assert f"{0xb000008:07x}" in earlier_lines[0]


def test_lean_today_drops_oldest_entries_when_still_over_budget():
    raw = _big_day(n_entries=45, body_len=600)
    out = dd.lean_today(raw, max_chars=3000, keep_recent=2)
    assert len(out) <= 3000
    assert "earlier entries omitted" in out
    assert "Milestone 44" in out
    assert "Milestone 00" not in out


def test_lean_today_default_cap_bounds_marathon_day():
    raw = _big_day(n_entries=45, body_len=700)
    out = dd.lean_today(raw)
    assert len(out) <= dd._TODAY_MAX_CHARS
    assert "Milestone 44" in out


def test_lean_today_preserves_chat_echo_omission_note_when_capped():
    raw = (
        _big_day(n_entries=20, body_len=600)
        + _entry(19, 5, "[chat:tower] User: ping")
        + _entry(19, 6, "[chat:tower] User: pong")
    )
    out = dd.lean_today(raw, max_chars=3000, keep_recent=2)
    assert "[chat:" not in out
    assert "_(2 chat echo lines omitted — verbatim in memory/journal/)_" in out
    assert len(out) <= 3000


def test_dynamic_text_stays_bounded_on_marathon_days(tmp_path, monkeypatch):
    monkeypatch.setenv("PALACE_WAKE_UP_INJECT", "0")
    monkeypatch.delenv("AEDELGARD_LEAN_DAILY", raising=False)
    from harness.memory import MemoryManager

    cfg = tmp_path / "config"
    cfg.mkdir()
    mem = tmp_path / "memory"
    mem.mkdir()
    now = datetime.now()
    today_name = now.strftime("%Y-%m-%d.md")
    y_name = (now - timedelta(days=1)).strftime("%Y-%m-%d.md")
    (mem / today_name).write_text(_big_day(n_entries=50, body_len=700), encoding="utf-8")
    (mem / y_name).write_text(_big_day(n_entries=50, body_len=700), encoding="utf-8")

    mm = MemoryManager(config_dir=str(cfg), memory_dir=str(mem))
    dyn = mm.build_dynamic_text()
    # Both logs together stay well under 18k chars (8k + 8k + headers + clock).
    assert len(dyn) <= 18_000
    assert "Milestone 49" in dyn
