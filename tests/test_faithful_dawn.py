"""THE FAITHFUL DAWN (v0.17.0) — the body rises with the machine, renewed first.

Guards the three legs of auto-start so none can silently go hollow
(the v0.6.0 lesson, applied at the source):

1. The manifest StartupTask is Enabled=true and points at the logon shim.
2. The logon shim is actually BUILT (spec) and its source exists — a manifest
   pointing at an exe the package doesn't carry is a dead dawn.
3. The emitted .appinstaller blocks activation on update: an auto-starting
   body must never wake stale.
"""

import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

_UAP5 = "http://schemas.microsoft.com/appx/manifest/uap/windows10/5"


def _manifest():
    return ET.parse(ROOT / "packaging/windows/msix/AppxManifest.xml").getroot()


def _startup_tasks(root):
    return root.iter(f"{{{_UAP5}}}StartupTask")


def test_startup_task_enabled_by_default():
    tasks = list(_startup_tasks(_manifest()))
    assert len(tasks) == 1, "exactly one StartupTask expected"
    t = tasks[0]
    assert t.get("Enabled") == "true", "the dawn must be on by default"
    assert t.get("TaskId") == "AedelgardBodyLogon"


def test_startup_extension_points_at_the_logon_shim():
    root = _manifest()
    ext = None
    for e in root.iter(f"{{{_UAP5}}}Extension"):
        if e.get("Category") == "windows.startupTask":
            ext = e
    assert ext is not None
    assert ext.get("Executable", "").endswith("aedelgard-body-logon.exe")


def test_logon_shim_source_and_spec_target_exist():
    assert (ROOT / "packaging/common/body_logon.py").exists()
    spec = (ROOT / "packaging/common/aedelgard_body.spec").read_text(encoding="utf-8")
    assert 'name="aedelgard-body-logon"' in spec, \
        "spec no longer builds the logon shim — the manifest would point at nothing"
    assert "body_logon.py" in spec


def test_startup_task_needs_no_restricted_capability():
    """windows.startupTask is uap5, not rescap — the manifest pre-flight gate
    (v0.10.1 scar) codified: no new restricted capability may ride in
    unnoticed. Only the known unvirtualizedResources may be present."""
    root = _manifest()
    rescap = "http://schemas.microsoft.com/appx/manifest/foundation/windows10/restrictedcapabilities"
    caps = sorted(c.get("Name") for c in root.iter(f"{{{rescap}}}Capability"))
    assert caps == ["runFullTrust", "unvirtualizedResources"], \
        f"unexpected restricted caps: {caps}"


def test_appinstaller_updates_before_activation():
    driver_path = ROOT / "packaging/windows/ec2_build_sign.ps1"
    if not driver_path.exists():
        import pytest
        pytest.skip("ec2_build_sign.ps1 is excluded from public export")
    driver = driver_path.read_text(encoding="utf-8")
    m = re.search(r"<OnLaunch\s+([^/>]*)/>", driver)
    assert m, "OnLaunch element missing from the emitted appinstaller"
    attrs = m.group(1)
    assert 'UpdateBlocksActivation="true"' in attrs, \
        "an auto-starting body must never wake stale"
    assert 'HoursBetweenUpdateChecks="0"' in attrs, "check on every launch"
    assert 'ShowPrompt="true"' in attrs, "the update act stays visible"


def test_logon_mode_flag_still_understood():
    """The shim's whole purpose is injecting --logon; the launcher must still
    read it (silent, tray-only boot)."""
    launcher = (ROOT / "packaging/common/body_launch.py").read_text(encoding="utf-8")
    assert '"--logon" in sys.argv' in launcher
