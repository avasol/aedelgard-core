"""Regression tests for the macOS DMG install/uninstall affordances.

Field wound (2026-09-30, the iMac): Operator could not uninstall OR replace
the macOS body — a running process held /Applications/Aedelgard Body.app open
and the LaunchAgent we arm at first run kept re-spawning it, so Finder refused
to move it to the Trash. The DMG offered no uninstaller and no quit path: the
volume contained ONLY the .app.

These tests guard the fix: the DMG must carry the app, a /Applications
drag-target, an uninstaller that stops the body + disarms autostart + removes
the app while LEAVING THE MIND, and a README that names all of it.

Run: python -m pytest tests/test_mac_install_uninstall.py -q
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MAC = ROOT / "packaging" / "mac"
BUILD = MAC / "build_app.sh"


def test_dmg_carries_the_app_and_drag_target():
    """The macOS install idiom: app + a symlink to /Applications."""
    s = BUILD.read_text(encoding="utf-8")
    assert 'ln -s /Applications "$STAGE/Applications"' in s, \
        "DMG must carry an /Applications drag-target"
    assert 'cp -R "$APP" "$STAGE/"' in s, "DMG must carry the .app"


def test_dmg_carries_the_uninstaller_and_readme():
    s = BUILD.read_text(encoding="utf-8")
    assert "Uninstall Aedelgard Body.command" in s
    assert "READ ME.txt" in s
    assert "chmod +x" in s, "the .command must be executable on the mounted volume"


def test_uninstaller_disarms_autostart_and_stops_the_body():
    """An uninstaller that leaves the LaunchAgent armed cannot uninstall."""
    u = (MAC / "Uninstall Aedelgard Body.command").read_text(encoding="utf-8")
    assert "com.millenion.aedelgard.body" in u, "must target the armed LaunchAgent"
    assert "launchctl bootout" in u
    assert "rm -f \"$PLIST\"" in u
    # it must kill the running process, which is what pins the bundle
    assert "pkill" in u
    assert "rm -rf \"$APP\"" in u or "rm -rf" in u


def test_uninstaller_never_touches_the_mind():
    """The mind outlives the body — the uninstaller must not delete it."""
    u = (MAC / "Uninstall Aedelgard Body.command").read_text(encoding="utf-8")
    # It may NAME the mind dir, but must never rm it.
    assert "Application Support/Aedelgard" in u, "must tell the user where the mind is"
    for line in u.splitlines():
        stripped = line.strip()
        if stripped.startswith("#") or "echo" in stripped:
            continue  # comments / messages may name it
        assert "rm -rf \"$MIND\"" not in stripped, "must NEVER delete the mind dir"


def test_readme_names_install_update_uninstall_and_mind():
    r = (MAC / "READ ME.txt").read_text(encoding="utf-8")
    low = r.lower()
    for word in ("install", "update", "uninstall", "mind"):
        assert word in low, f"READ ME must cover {word}"
    assert "Application Support/Aedelgard" in r
