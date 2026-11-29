"""THE KEPT DAWN (v0.21.1) — upgraded installs rise at logon too.

THE FAITHFUL DAWN (v0.17.0) flipped the manifest to Enabled=true, but Windows
PRESERVES the recorded per-user StartupTask state across MSIX updates — the
manifest attribute is read only on a FRESH install. Every machine that
installed a pre-v0.17.0 body carries a sticky Disabled state no manifest flip
can cure. The heal (_heal_msix_startup_task) aligns that recorded state with
the manifest default at interactive launch, respecting DisabledByUser.

Guards the three legs so none can silently go hollow (the v0.6.0 lesson):

1. The heal runs UNGATED on the MSIX route — before/without the retired MSI
   opt-in marker (_autostart_desired) that reads False on every MSIX install.
2. The heal enables ONLY StartupTaskState.DISABLED (DisabledByUser sovereign)
   and is exception-safe (never fatal without WinRT/package identity).
3. The winrt projection is actually SHIPPED: pip-installed (requirements) AND
   collected (spec) — hiddenimports bundle nothing pip never installed.
"""

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

_LAUNCHER = (ROOT / "packaging/common/body_launch.py").read_text(encoding="utf-8")
_REQS = (ROOT / "requirements.txt").read_text(encoding="utf-8")
_SPEC = (ROOT / "packaging/common/aedelgard_body.spec").read_text(encoding="utf-8")


def _function_body(name: str) -> str:
    m = re.search(rf"\ndef {name}\(\) -> None:\n(.*?)(?=\n\ndef |\n\nclass |\n\n# )",
                  _LAUNCHER, re.S)
    assert m, f"{name} not found in body_launch.py"
    body = m.group(1)
    # Strip the docstring — prose may name the very gates the CODE must not.
    return re.sub(r'^\s*""".*?"""', "", body, count=1, flags=re.S)


# ── Leg 1: the MSIX route is not starved by the retired opt-in marker ────────

def test_msix_heal_is_not_gated_by_the_retired_msi_marker():
    body = _function_body("_maybe_self_register_autostart")
    msix = body.index("_running_as_msix()")
    gate = body.index("_autostart_desired()")
    assert msix < gate, (
        "MSIX heal must route BEFORE the _autostart_desired() marker gate — "
        "the HKCU marker was only ever written by the retired MSI, so gating "
        "on it starves the heal on every MSIX install."
    )
    # The MSIX branch must return without falling through to the legacy gate.
    msix_branch = body[body.index("_running_as_msix()"):body.index("_autostart_desired()")]
    assert "_heal_msix_startup_task()" in msix_branch
    assert "return" in msix_branch


def test_legacy_schtasks_path_keeps_its_opt_in_gate():
    body = _function_body("_maybe_self_register_autostart")
    assert "_autostart_desired()" in body
    assert "_register_logon_task()" in body


def test_logon_runs_never_self_register():
    body = _function_body("_maybe_self_register_autostart")
    assert '"--logon" in sys.argv' in body


# ── Leg 2: the heal itself is surgical and sovereign ─────────────────────────

def test_heal_enables_only_the_plain_disabled_state():
    body = _function_body("_heal_msix_startup_task")
    assert "state != StartupTaskState.DISABLED" in body, (
        "The heal must bail on anything but StartupTaskState.DISABLED — "
        "DisabledByUser (the Settings toggle) is sovereign."
    )
    assert "request_enable_async" in body


def test_heal_is_exception_safe():
    body = _function_body("_heal_msix_startup_task")
    assert "except Exception" in body, (
        "Without WinRT projection or package identity the heal must degrade "
        "to a log line, never kill the launch."
    )


def test_heal_task_id_matches_the_manifest():
    import xml.etree.ElementTree as ET
    uap5 = "http://schemas.microsoft.com/appx/manifest/uap/windows10/5"
    root = ET.parse(ROOT / "packaging/windows/msix/AppxManifest.xml").getroot()
    ids = [t.get("TaskId") for t in root.iter(f"{{{uap5}}}StartupTask")]
    m = re.search(r'_MSIX_STARTUP_TASK_ID = "([^"]+)"', _LAUNCHER)
    assert m and m.group(1) in ids


# ── Leg 3: the projection actually ships (pip AND spec) ──────────────────────

def test_winrt_wheels_are_in_requirements_for_windows():
    for wheel in ("winrt-runtime", "winrt-Windows.ApplicationModel",
                  "winrt-Windows.Foundation"):
        assert re.search(rf'^{re.escape(wheel)};\s*sys_platform == "win32"\s*$',
                         _REQS, re.M), f"{wheel} missing from requirements.txt"


def test_spec_collects_the_winrt_namespace():
    assert '"winrt"' in _SPEC, (
        "aedelgard_body.spec must collect_submodules('winrt') — the projection "
        "is compiled .pyd namespace packages PyInstaller cannot see."
    )


def test_spec_collects_cryptography_for_the_dead_drop():
    """kin_drop imports cryptography's hpke lazily; a frozen Shell must carry it."""
    assert '"cryptography"' in _SPEC
    for mod in ("harness.kin_drop", "harness.kinlink", "harness.kin_watch"):
        assert f'"{mod}"' in _SPEC
