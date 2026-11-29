"""Acceptance tests for Job 7: tower/templates/chat.html links to /workspace and Prompt Studio."""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHAT = ROOT / "tower" / "templates" / "chat.html"


def test_chat_html_exposes_workspace_and_prompt_studio_entry_points():
    src = CHAT.read_text(encoding="utf-8")
    assert 'id="missionModeLink"' in src
    assert "/workspace" not in src              # the page is retired: both entries open the Mission door in place
    assert src.count("[data-door=mission]") >= 2
    assert 'id="aspWorkspace"' in src
    assert 'id="aspPromptStudio"' in src
    # Preserve single-quote invariant on <aside class="cachepanel" for test_helm.py
    assert '<aside class="cachepanel"' in src
