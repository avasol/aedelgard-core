"""The tray must own a MAIN THREAD on macOS/Linux (AppKit/GTK rule).

Verified from pystray's own source: run() "MUST be called from the main
thread"; _darwin._run() calls NSApplication.run(); _win32._run() tolerates any
thread. The body hands the main thread to the harness, so the tray runs in a
CHILD process on macOS/Linux — the same pattern the native window already uses.

Defect found 2026-09-23: the macOS body had no tray at all (and could abort)
because run_tray was called from a daemon thread.
"""
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SRC = (REPO / "packaging" / "common" / "body_launch.py").read_text()

TRAY_THREAD = SRC.split("def _tray_thread")[1].split("threading.Thread(target=_window_thread")[0]


def test_platform_aware_tray_dispatch_exists():
    """_tray_thread must branch: Windows in-thread, macOS/Linux child process."""
    assert 'os.name == "nt"' in TRAY_THREAD, "Windows in-thread branch missing"
    assert "_spawn_tray_child" in TRAY_THREAD, "child-process branch missing"


def test_windows_keeps_in_thread_tray():
    """Windows must NOT be regressed to a child process — its Win32 backend
    runs fine on a background thread, and in-thread is already proven there."""
    nt_block = TRAY_THREAD.split('os.name == "nt"')[1].split("return", 1)[0]
    assert "run_tray(" in nt_block, "Windows should still use the in-thread run_tray"


def test_tray_child_owns_its_main_thread():
    """--tray-only dispatch must exist and run the tray on the main thread."""
    assert '"--tray-only" in sys.argv' in SRC
    assert "run_tray_child(tray_url" in SRC
    body = SRC.split("def run_tray_child")[1].split("\ndef ")[0]
    assert "icon.run()" in body


def test_parent_watchdog_handles_quit_and_restart():
    """The command file is the one boundary between tray child and body."""
    assert "def _tray_cmd_watchdog" in SRC
    wd = SRC.split("def _tray_cmd_watchdog")[1].split("\n    def ")[0]
    assert '"quit"' in wd and '"restart"' in wd


def test_headless_escape_hatch_exists():
    """A body with no tray must still work — AEDELGARD_NO_TRAY forces headless."""
    assert "AEDELGARD_NO_TRAY" in SRC


def test_call_site_is_inside_tray_thread():
    """The tray child is spawned only from _tray_thread, never at module scope.
    Exactly two occurrences (def + call), and the CALL is inside _tray_thread."""
    assert SRC.count("_spawn_tray_child") == 2, "expected def + one call"
    assert "_spawn_tray_child(url)" in TRAY_THREAD


def test_mind_update_logic_lives_in_one_place():
    """The update download/verify/swap must be shared, not duplicated between
    the in-thread tray and the tray child."""
    assert SRC.count("def _perform_mind_update") == 1
