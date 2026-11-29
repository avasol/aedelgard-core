"""Tiny logon-start entry point for the MSIX StartupTask.

WHY THIS EXISTS: the Windows 11 MSIX `windows.startupTask` extension launches a
packaged executable at logon but — by schema — CANNOT pass command-line
arguments. The body distinguishes "silent, dreaming, tray-only" (logon) from
"interactive, show a window" (double-click) purely via `--logon` in argv. So the
StartupTask points at THIS exe, which does nothing but re-exec the real body exe
with `--logon` injected. Deterministic, testable, no WinRT projection needed.

It is the exact analogue of the old schtasks `/TR "body.exe --logon"` line, now
expressed as a packaged launcher because MSIX startup tasks carry no arguments.
"""
import os
import sys


def main() -> None:
    here = os.path.dirname(os.path.abspath(sys.executable))
    # The real body exe sits beside this launcher in the same onedir.
    body = os.path.join(here, "aedelgard-body.exe")
    if not os.path.exists(body):
        # Non-frozen / dev fallback: run the module with --logon.
        body = sys.executable
        os.execv(body, [body, os.path.join(os.path.dirname(__file__),
                                           "body_launch.py"), "--logon"])
        return
    os.execv(body, [body, "--logon"])


if __name__ == "__main__":
    main()
