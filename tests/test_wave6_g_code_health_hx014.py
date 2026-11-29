"""Wave 6 G acceptance tests: HX014 semicolon multi-statement line-packing lint in harness/code_health.py."""
from __future__ import annotations

from pathlib import Path

from harness import code_health as ch


def test_g_hx014_catches_semicolon_packed_statements_in_new_file(tmp_path: Path):
    (tmp_path / "harness").mkdir()
    bad = tmp_path / "harness" / "packed.py"
    bad.write_text(
        "def f(x):\n"
        "    a = x + 1; b = a * 2\n"
        "    return b\n",
        encoding="utf-8",
    )
    report = ch.check_tree(tmp_path)
    hx014 = [v for v in report["violations"] if "HX014" in v]
    assert len(hx014) == 1
    assert "packed.py" in hx014[0]


def test_g_hx014_ignores_semicolons_inside_strings_and_comments(tmp_path: Path):
    (tmp_path / "harness").mkdir()
    ok = tmp_path / "harness" / "clean_strings.py"
    ok.write_text(
        "SQL = 'SELECT 1; SELECT 2;'\n"
        "# comment with ; semicolon\n"
        "def f():\n"
        "    return 'a;b'\n",
        encoding="utf-8",
    )
    report = ch.check_tree(tmp_path)
    hx014 = [v for v in report["violations"] if "HX014" in v]
    assert hx014 == []


def test_g_hx014_honors_explicit_waiver_with_reason(tmp_path: Path):
    (tmp_path / "harness").mkdir()
    waived = tmp_path / "harness" / "waived.py"
    waived.write_text(
        "def f():\n"
        "    a = 1; b = 2  # health: allow HX014 -- compact fixture\n"
        "    return a + b\n",
        encoding="utf-8",
    )
    report = ch.check_tree(tmp_path)
    hx014 = [v for v in report["violations"] if "HX014" in v]
    assert hx014 == []


def test_g_hx014_live_repo_passes_with_frozen_legacy_ceilings():
    root = Path(__file__).resolve().parent.parent
    report = ch.check_tree(root)
    hx014 = [v for v in report["violations"] if "HX014" in v]
    assert hx014 == [], f"Unexpected HX014 findings on live repo: {hx014}"
