"""Retired broker UI residue guards. Runtime retirement: test_switch_capacity.py."""
from pathlib import Path

def test_selectmodel_surfaces_errors():
    """Every branch of /api/model must have a UI outcome — no click may be
    silent. Regression guard: before v0.25.3, `else if(d.ok)` was followed
    by nothing, so a {ok:false, error:...} response was swallowed and the
    picker looked frozen. The template must now bubble the error string."""
    tpl = (Path(__file__).resolve().parent.parent
           / "tower" / "templates" / "chat.html").read_text(encoding="utf-8")
    # Locate the selectModel function body
    i = tpl.index("function selectModel(")
    j = tpl.index("\n    }", i)
    body = tpl[i:j]
    assert "bubble(" in body, (
        "selectModel must surface failures via bubble() — a silent "
        ".catch(function(){}) is the wound this test guards."
    )
    # And .catch must not be an empty function anymore
    assert ".catch(function(){})" not in body, (
        "selectModel still has an empty .catch — a network error will "
        "render as 'nothing happened on click' again."
    )


def test_keys_page_renders_provider_keys():
    """Local-first sovereignty: provider cards represent genuine model providers
    (Claude, OpenAI, Gemini, etc.). Aedelgard cloud sync is decoupled to /backup."""
    tpl = (Path(__file__).resolve().parent.parent
           / "tower" / "templates" / "keys.html").read_text(encoding="utf-8")
    i = tpl.index("document.getElementById('providers').innerHTML")
    end = tpl.index(";", i)
    block = tpl[i:end]
    assert "provider_keys" in block
    assert "brokerCard" not in block
