"""Setup page — the onboarding script must stay one coherent scope.

WOUND (found 2026-10-22): tower/templates/setup.html declared
``function goToMovement2`` TWICE — once as the consent-guarded forward path
from movement 1, and once (later in the same <script>) as the unguarded
"back" path from movement 3. A redeclaration in one scope silently overrides
the earlier one, so the SECOND definition won and the Body Terms consent
checkbox was never enforced: a user could click "Continue" with consent
unchecked and advance to the brain picker. The end-to-end browser test
(test_local_onboarding_browser.py) caught it as a empty #msg1.

The invariant is about the whole page script: top-level function names are
globals, so any name declared twice is a silent override waiting to breed the
next such wound. This guard is static and offline on purpose.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SETUP = ROOT / "tower" / "templates" / "setup.html"


def _script_text() -> str:
    html = SETUP.read_text(encoding="utf-8")
    # All <script> bodies joined — function declarations live in the page scope.
    return "\n".join(re.findall(r"<script\b[^>]*>(.*?)</script>", html, re.S))


def test_no_duplicate_function_declarations():
    """No top-level function name may be declared twice in the setup script:
    a redeclaration silently overrides, and the override already cost us the
    consent guard once (2026-10-22)."""
    src = _script_text()
    names = re.findall(r"\bfunction\s+([A-Za-z_$][\w$]*)\s*\(", src)
    dupes = sorted({n for n in names if names.count(n) > 1})
    assert not dupes, (
        "duplicate function declarations in setup.html — a redeclaration "
        f"silently overrides the earlier one: {dupes}"
    )


def test_forward_path_enforces_body_terms_consent():
    """The movement-1 'Continue' button must route through a handler that
    refuses to advance while the consent box is unchecked."""
    src = _script_text()
    # the button
    assert re.search(r'id="btnProceedToBrain"[^>]*onclick="([A-Za-z_$][\w$]*)\(',
                     SETUP.read_text(encoding="utf-8")), "Continue button has no handler"
    handler = re.search(r'id="btnProceedToBrain"[^>]*onclick="([A-Za-z_$][\w$]*)\(',
                        SETUP.read_text(encoding="utf-8")).group(1)
    start = src.find(f"function {handler}(")
    assert start != -1, f"handler {handler} not found in script"
    # scan to the matching close brace (a naive .*?} stops at the first guard)
    depth = 0
    body = ""
    for ch in src[start:]:
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                break
        body += ch
    assert "consent" in body and "checked" in body, (
        f"{handler} does not guard on the consent checkbox"
    )


def test_consent_guard_actually_reachable_once():
    """Exactly one definition of the forward handler — the guard cannot be
    shadowed by a later redeclaration."""
    src = _script_text()
    assert len(re.findall(r"\bfunction\s+goToMovement2\s*\(", src)) == 1
