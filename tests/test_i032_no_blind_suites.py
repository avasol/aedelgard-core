"""No browser suite may serve the app's page with its local assets stubbed out.

THE WOUND (I-032, filed 2026-11-05 beside I-031)
I-031 fixed the wound in ONE place: `tests/_fidelity.py` answered every unknown
path with `{}` and a JSON content-type, so every geometry assertion made
through that fixture measured a page with ZERO stylesheet rules applied.
Closing I-031 covered the FIXTURE. The class survived in sixteen other files:
each hand-rolls its own catch-all route ending in `payload = {}` +
`application/json`, and TWELVE of those serve the REAL
`tower/templates/chat.html` — a page that references `/static/aedelgard-chat.css`
and `/static/logo-mark.svg`. All twelve answered those with JSON `{}`.

MEASURED, NOT ASSUMED (2026-11-05)
Counted statically: 20 `tests/*_browser.py`; 16 hand-roll a route; 12 of those
render the real chat template. So a regression in the shared sheet could ship
with the release gate green — S005's class, inside the harness itself.

WHAT THIS FILE IS
A ratchet that inspects the suites as source text. It has two teeth:

  1. every suite that serves a template referencing `/static/` must route its
     assets through `tests/_assets.py` (the one source of truth);
  2. no suite may answer a `/static/` path with a JSON payload — the exact
     line that caused this.

It reads files, imports nothing heavy, and runs in milliseconds. It is
deliberately PROSE-BLIND: comments and docstrings explain the wound in several
of these files, and a gate that cannot tell an explanation from a violation
punishes the very notes that prevent the next one.
"""
import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TESTS = ROOT / "tests"
TEMPLATES = ROOT / "tower" / "templates"

# No name-list. The rule is structural: a suite that renders a template which
# pulls in /static/ must route its assets through tests/_assets.py. A suite
# that renders its own inline HTML, or a template with no /static reference,
# is not blind and needs nothing. `_fidelity.py` is the shared fixture, not a
# suite, and is checked separately below.

def _code_lines(src: str):
    """(lineno, text) for lines that are NOT comments or docstrings."""
    out = []
    tree = None
    try:
        tree = ast.parse(src)
    except SyntaxError:
        return [(i + 1, ln) for i, ln in enumerate(src.split("\n"))]
    skip = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Expr, ast.Assign)) and isinstance(
                getattr(node, "value", None), ast.Constant) and isinstance(
                node.value.value, str):
            for i in range(node.lineno, (node.end_lineno or node.lineno) + 1):
                skip.add(i)
    for i, ln in enumerate(src.split("\n"), 1):
        if i in skip or ln.lstrip().startswith("#"):
            continue
        out.append((i, ln))
    return out


def _browser_suites():
    return sorted(p for p in TESTS.glob("*_browser.py"))


def test_the_ratchet_has_something_to_bite():
    """A ratchet over an empty set always passes. Guard that."""
    suites = _browser_suites()
    assert len(suites) >= 15, f"only {len(suites)} browser suites found"
    assert (TESTS / "_assets.py").is_file(), "the shared asset helper is gone"


def _renders_a_template_with_assets(src: str) -> bool:
    """True if this suite renders a real template that links a /static asset."""
    for m in re.finditer(r'["\']([^"\']*templates/([\w-]+)\.html)["\']', src):
        tmpl = TEMPLATES / f"{m.group(2)}.html"
        if tmpl.is_file() and "/static/" in tmpl.read_text():
            return True
    return False


def test_suites_serving_the_chat_page_route_their_assets():
    """Every suite rendering a /static-linking template uses _assets.serve().

    This is the tooth that closes I-032. No suite is exempt by name: the test
    reads the TEMPLATE each suite renders and asks whether that page needs an
    asset it is not being given.
    """
    missing = []
    for p in _browser_suites():
        src = p.read_text()
        if not _renders_a_template_with_assets(src):
            continue
        if not re.search(r"\b(_assets\.serve|open_page|_fidelity\.run)\s*\(", src):
            missing.append(p.name)
    assert not missing, (
        "these suites render a template that pulls in /static/ but never route "
        "assets through tests/_assets.py::serve — the browser gets JSON instead "
        "of the stylesheet, and every geometry assertion in the file measures a "
        "page that does not exist:\n  " + "\n  ".join(missing))


def test_the_shared_fixture_uses_the_one_helper_too():
    """_fidelity.py serves assets the same way — one cure, not two.

    I-031 patched this fixture with its own inline copy of the asset logic.
    Two copies of a cure drift; the helper is the single source of truth.
    """
    for fixture in ("_fidelity.py", "_tower_page.py"):
        src = (TESTS / fixture).read_text()
        assert re.search(r"\b_assets\.serve\s*\(", src), (
            f"{fixture} has gone back to hand-rolling its asset route; it must "
            "call tests/_assets.py::serve")


def test_no_suite_serves_a_hand_rolled_static_stub():
    """The exact wound: a `/static/...` branch fulfilled with JSON."""
    offenders = []
    for p in _browser_suites():
        for lineno, ln in _code_lines(p.read_text()):
            if "static" in ln and "json" in ln and ("fulfill" in ln or "body" in ln):
                offenders.append(f"{p.name}:{lineno}: {ln.strip()}")
    assert not offenders, (
        "a /static/ path is answered with JSON — the browser cannot parse it:\n  "
        + "\n  ".join(offenders))


def test_the_helper_serves_real_bytes_and_honest_404s():
    """_assets.py must hand over the shipped sheet, and never a JSON 404."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("_assets_under_test",
                                                  TESTS / "_assets.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    status, ctype, body = mod.asset_response("/static/aedelgard-chat.css")
    assert status == 200, f"the shared sheet is not servable: {status}"
    assert ctype == "text/css", f"the sheet is served as {ctype}"
    assert body == (mod.STATIC_DIR / "aedelgard-chat.css").read_bytes(), (
        "the served sheet is not the shipped bytes")
    assert b".body" in body, "the served sheet carries none of the app's rules"

    status, ctype, _ = mod.asset_response("/static/nope.css")
    assert status == 404, f"a missing asset returned {status}"
    assert "json" not in ctype, f"a missing asset was answered with {ctype}"

    status, _, _ = mod.asset_response("/static/../../etc/passwd")
    assert status == 404, "traversal out of the static dir must be refused"


def test_the_real_chat_template_actually_references_the_sheet():
    """If chat.html ever stops linking the sheet, this whole ratchet is moot."""
    chat = (TEMPLATES / "chat.html").read_text()
    assert "/static/aedelgard-chat.css" in chat, (
        "chat.html no longer links the shared sheet — every geometry assertion "
        "in this suite would then be measuring nothing")


def test_the_sheet_does_not_cap_the_composer():
    """A hard `max-height` on the composer kills SPEC_convoy8 U5.4.

    U5.4 (docs/SPEC_convoy8.md): `#input` grows with content up to 40% of the
    viewport height, and 180 px is a FLOOR, never a cap. The shared sheet
    carried `.cwrap textarea{max-height:180px}` — and because a stylesheet rule
    out-specifies the JS helper's inline height, the box could never grow.
    Measured on the running Tower 2026-11-05: box **180** while a 60-line draft
    needed 1411, against a spec ceiling of 562.

    It went unseen for weeks because the suites that measure the composer did
    not load the sheet (I-032). This pins it.
    """
    import re

    sheet = (TESTS.parent / "tower" / "static" / "aedelgard-chat.css").read_text()
    m = re.search(r"\.cwrap\s+textarea\s*\{([^}]*)\}", sheet)
    assert m, "the sheet no longer styles .cwrap textarea — U5.4 sizing lost its owner"
    assert "max-height" not in m.group(1), (
        "the shared sheet caps the composer with max-height; U5.4 requires it to "
        "grow to 40% of the viewport (180px is a floor):\n  " + m.group(1))


def test_every_caller_of_the_helper_imports_it():
    """A `_assets.serve(...)` call with no import is a NameError at runtime.

    Learned the hard way while cutting this (2026-11-05): the first ratchet
    checked only that `serve(` appeared, so two suites passed the gate and then
    raised `NameError: name '_assets' is not defined` inside their route
    handler — a failure that only shows when the browser actually requests an
    asset. Existence is not enough; the name must be bound.
    """
    offenders = []
    for p in _browser_suites() + [TESTS / "_fidelity.py", TESTS / "_tower_page.py"]:
        src = p.read_text()
        code = "\n".join(ln for _, ln in _code_lines(src))
        if "_assets.serve" in code and not re.search(
                r"^\s*import _assets\b", src, re.M):
            offenders.append(p.name)
    assert not offenders, (
        "these files call _assets.serve without importing _assets:\n  "
        + "\n  ".join(offenders))
