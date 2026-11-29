"""THE LIVERY L2 — rasterise a turn card to a PNG, locally, never an error.

The frozen core never imports Playwright. Rendering runs in the *toolshed's*
own python (``toolshed.venv_bin()``) as a child process: card HTML on stdin
(utf-8), PNG bytes on stdout, ``PLAYWRIGHT_BROWSERS_PATH`` in its env.

``rasterise()`` / ``card_png()`` NEVER raise: any absence or failure (no shed
python, non-zero exit, timeout, OSError, output that is not a PNG) returns
``None`` and the surface falls back to native text.

A timeout kills the child's whole process tree — no orphaned chromium.
"""
import os
import subprocess
import sys

from harness import livery, toolshed

_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def shed_python():
    """Path to the toolshed python, or None when the shed has no interpreter."""
    exe = "python.exe" if os.name == "nt" else "python"
    path = toolshed.venv_bin() / exe
    try:
        if path.exists():
            return str(path)
    except OSError:
        return None
    return None


# The child runs as ``[python, "-c", CHILD_SCRIPT, str(width)]``. It reads the
# card HTML from stdin (utf-8), screenshots the ``.card`` element and writes the
# PNG to stdout. Every network request is routed to abort; chromium runs without
# its sandbox (the body is a user-owned local process). No URL literal appears.
CHILD_SCRIPT = r'''
import sys

from playwright.sync_api import sync_playwright

html = sys.stdin.buffer.read().decode("utf-8")
width = int(sys.argv[1])
with sync_playwright() as p:
    browser = p.chromium.launch(chromium_sandbox=False, args=["--no-sandbox"])
    try:
        page = browser.new_page(
            viewport={"width": width, "height": 600},
            device_scale_factor=2,
        )
        page.route("**/*", lambda route: route.abort())
        page.set_content(html)
        png = page.locator(".card").first.screenshot()
        sys.stdout.buffer.write(png)
        sys.stdout.buffer.flush()
    finally:
        browser.close()
'''


def _kill_tree(proc):
    """Kill the child and everything it spawned."""
    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                timeout=5, capture_output=True,
            )
        except Exception:
            pass
        try:
            proc.kill()
        except Exception:
            pass
    else:
        import signal
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass


def _run_child(args, input_bytes, env, timeout):
    """Run a child in its own process group; return (returncode, stdout_bytes).

    On timeout the whole process tree is killed and ``subprocess.TimeoutExpired``
    is re-raised.
    """
    kwargs = {}
    if os.name == "nt":
        kwargs["creationflags"] = (
            subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
        )
    else:
        kwargs["start_new_session"] = True

    proc = subprocess.Popen(
        args,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        env=env,
        **kwargs,
    )
    try:
        out, _ = proc.communicate(input=input_bytes, timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_tree(proc)
        try:
            proc.communicate(timeout=5)
        except Exception:
            pass
        raise
    return proc.returncode, out


def rasterise(html, *, python=None, width=820, timeout=30.0):
    """Rasterise an HTML document to PNG bytes, or None on any failure."""
    try:
        if python is None:
            python = shed_python()
        if not python:
            return None
        env = dict(os.environ)
        env["PLAYWRIGHT_BROWSERS_PATH"] = str(toolshed.BROWSERS_DIR)
        args = [python, "-c", CHILD_SCRIPT, str(width)]
        rc, out = _run_child(args, html.encode("utf-8"), env, timeout)
        if rc == 0 and isinstance(out, (bytes, bytearray)) and bytes(out).startswith(_PNG_MAGIC):
            return out
        return None
    except Exception:
        return None


def card_png(env, skin=None, page=1, pages=1, **kw):
    """Rasterise a turn envelope's card, or None on any failure."""
    try:
        return rasterise(
            livery.render_html(env, skin=skin, page=page, pages=pages), **kw
        )
    except Exception:
        return None
