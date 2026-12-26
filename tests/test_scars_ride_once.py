"""Scars ride the stable prompt once, in their own Scar Tissue layer — never a
second time as a Project context file (found 2026-12-26: both copies rode)."""
from __future__ import annotations


from _prompt_body import make_body


def test_a_scar_rides_the_stable_block_exactly_once(monkeypatch):
    root, m = make_body()
    monkeypatch.setenv("AEDELGARD_CONFIG_DIR", str(root / "config"))
    monkeypatch.delenv("AEDELGARD_SCARS_FILE", raising=False)
    scar = "Never claim a test passed without running it."
    (root / "config" / "SCARS.md").write_text(
        "# Scars\n\n<!-- scars:begin -->\n"
        f"- [S001 | promoted 2026-12-01] {scar}\n"
        "<!-- scars:end -->\n", encoding="utf-8")
    (root / "config" / "CONTEXT.md").write_text("Project: the test garden.\n", encoding="utf-8")
    text = m.build_stable_text()
    assert text.count(scar) == 1
    assert "## SCARS.md" not in text
    assert "Project: the test garden." in text   # other config/*.md still load
