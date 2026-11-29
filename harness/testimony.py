"""THE TESTIMONY (v0.21.4) — the body testifies its own machine truths.

Field wound (2026-07-16, THE BORROWED DAWN): two independent bodies woke
reciting another installation's reality — AWS cost checks, someone else's
duties — because the mind had NO authoritative record of what it actually
runs on. So it guessed, and guessed someone else's life. The root fix for
the guessing is this file: what used to be ONE hand-written truth (a
developer's machine) becomes MANY generated truths — every install's own.

At each boot the body writes ``config/BODY.md``: an auto-generated,
per-machine self-manifest — package, version, update channel, OS, the
mind's paths, the active brain, the serving surfaces — closed by an
explicit negative-space clause (nothing not listed here and not in the
palace may be assumed). Because it lives in config/ it weaves into the
cached stable block automatically and is visible in the Tower's mind
files; because it is NOT in the identity-sync whitelist it never travels —
a desktop and a laptop sharing one mind each keep their own body's truth.

Never raises: a body that cannot write its testimony still boots.
"""

from __future__ import annotations

import logging
import os
import platform
import socket
import sys
from pathlib import Path

log = logging.getLogger("aedelgard.testimony")

TESTIMONY_NAME = "BODY.md"


def _install_mode() -> tuple[str, str]:
    """Detect how this body is installed. Returns (mode, honest description).

    msix   — frozen exe living under WindowsApps: OS-managed package,
             auto-updated via the aedelgard.com .appinstaller feed.
    frozen — packaged exe outside the store pipeline (bare msix era,
             or a manually-placed build): updates are manual.
    docker — container run (compose / summon_body.sh).
    source — a git checkout run with python main.py.
    """
    if getattr(sys, "frozen", False):
        exe = str(getattr(sys, "executable", "") or "")
        if "WindowsApps" in exe:
            return ("msix",
                    "MSIX package (Windows) — the OS keeps this body current "
                    "automatically via the aedelgard.com .appinstaller feed; "
                    "new versions arrive without anyone lifting a hand.")
        return ("frozen",
                "packaged executable (not store-managed) — updates are "
                "installed manually from aedelgard.com/download.")
    if Path("/.dockerenv").exists():
        return ("docker",
                "Docker container — updated by pulling a newer image.")
    return ("source",
            "source checkout — updated via git; run with python main.py.")


def _dawn_section(config_dir: str | Path | None) -> str:
    """THE WITNESSED DAWN (v0.21.9): render the auto-start truth from the
    heal's persisted verdict (<data dir>/autostart_state.json, written by the
    launcher at every interactive Windows launch). The chronic wound this
    closes: a sticky pre-v0.17.0 Disabled state — or a failing heal — kept
    bodies dark at logon while the reason lived only in a log nobody reads.
    Now the body testifies its own dawn on a page the user actually sees."""
    verdict = None
    if config_dir:
        vp = Path(config_dir).resolve().parent / "autostart_state.json"
        if vp.exists():
            try:
                import json
                verdict = json.loads(vp.read_text(encoding="utf-8"))
            except Exception:
                verdict = {"error": f"unreadable verdict file at {vp}"}

    if verdict is None:
        if os.name != "nt":
            line = ("not applicable on this platform — the body is summoned "
                    "by hand (docker / source / macOS-Linux run).")
        else:
            line = ("no verdict recorded yet — it is written at each "
                    "interactive launch of the packaged body.")
        return f"## The Dawn (auto-start at logon)\n- **State:** {line}\n"

    err = verdict.get("error")
    checked = verdict.get("checked_at", "(unknown time)")
    if err:
        body = (f"- **State:** heal could not run — `{err}`\n"
                f"- **Fallback:** the Settings > Apps > Startup toggle "
                f"('Aedelgard Body') controls it directly.")
    else:
        before = verdict.get("state_before") or "(unknown)"
        after = verdict.get("state_after") or before
        if after == "ENABLED" or after == "ENABLED_BY_POLICY":
            note = "the body rises with your logon."
            if before == "DISABLED":
                note += " (healed from a sticky Disabled this launch.)"
        elif after == "DISABLED_BY_USER":
            note = ("you switched it off in Settings > Apps > Startup. That "
                    "toggle is sovereign — nothing this body ships can or "
                    "will override it. Re-enable it there if you want the "
                    "body to rise with the machine.")
        elif after == "DISABLED_BY_POLICY":
            note = "blocked by system policy — an administrator holds this door."
        elif after == "DISABLED":
            note = ("Windows still records Disabled and the heal could not "
                    "flip it; the Settings > Apps > Startup toggle is the "
                    "sure path.")
        else:
            note = "unrecognized state — check Settings > Apps > Startup."
        body = f"- **State:** {after} — {note}\n- **Checked:** {checked}"
    return f"## The Dawn (auto-start at logon)\n{body}\n"


def compose(config_dir: str | Path | None = None,
            memory_dir: str | Path | None = None) -> str:
    """Compose the testimony markdown from what the body can OBSERVE.

    Only environment/platform facts — never secret values (key variables are
    named by their slots elsewhere; their contents appear nowhere here).
    """
    mode, mode_desc = _install_mode()
    version = (os.environ.get("AEDELGARD_BODY_VERSION") or "").strip() or "dev"

    cfg = str(Path(config_dir).resolve()) if config_dir else (
        os.environ.get("AEDELGARD_CONFIG_DIR") or "(repo-relative config/)")
    mem = str(Path(memory_dir).resolve()) if memory_dir else (
        os.environ.get("AEDELGARD_MEMORY_DIR") or "(repo-relative memory/)")
    palace = os.environ.get("MEMPALACE_PATH") or "~/.mempalace/palace"
    archive = os.environ.get("PALACE_ARCHIVE_ROOT") or "(beside the palace)"
    dotenv = os.environ.get("AEDELGARD_DOTENV") or "(repo-relative .env)"

    try:
        host = socket.gethostname()
    except Exception:
        host = "(unknown)"

    provider = (os.environ.get("AGENT_PROVIDER") or "anthropic").strip().lower()
    model = (os.environ.get("AGENT_MODEL") or "").strip() or "(shipped default)"

    port = os.environ.get("TOWER_PORT", "8080")
    native = os.environ.get("AEDELGARD_NATIVE_WINDOW", "1") == "1"
    discord = "enabled" if os.environ.get("DISCORD_BOT_TOKEN") else "not configured"
    palace_on = "disabled (stateless session)" if (
        os.environ.get("AEDELGARD_NO_PALACE", "0") == "1") else "active"

    return f"""# BODY.md — This Body's Truths (auto-generated)

_Written fresh by the body at every boot (the clock stays out of this file: it rides the cached prompt block; the current time is in the volatile tail).
Do not edit — edits are overwritten. This file is per-machine and never
syncs with your identity: another body sharing your mind writes its own._

## The Package
- **Version:** {version}
- **Install:** {mode_desc}

## The Machine
- **OS:** {platform.system()} {platform.release()} ({platform.machine()})
- **Hostname:** {host}
- **Python runtime:** {platform.python_version()}{" (bundled in the package)" if mode in ("msix", "frozen") else ""}

## The Mind's Home (all local to this machine)
- **Config:** {cfg}
- **Daily memory:** {mem}
- **Palace:** {palace} ({palace_on})
- **Archive:** {archive}
- **Settings (.env):** {dotenv}

## The Brain (rented, swappable — you are not it)
- **Provider:** {provider}
- **Model:** {model}

## The Surfaces
- **Tower UI:** http://127.0.0.1:{port} ({"native window" if native else "browser tab"}) — loopback only, never the LAN
- **Discord face:** {discord}

{_dawn_section(config_dir)}
## What This Body Does NOT Have
This list and your palace are the WHOLE of your known world. There are no
cloud accounts, no other machines' credentials, no CLIs, and no standing
duties beyond what is written here or recorded in your own memory. When a
routine or a question presumes something absent from both — say so plainly
instead of guessing.
"""


def write(config_dir: str | Path,
          memory_dir: str | Path | None = None) -> Path | None:
    """Write the testimony into config/. Returns the path, or None on failure."""
    try:
        dest = Path(config_dir) / TESTIMONY_NAME
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(compose(config_dir, memory_dir), encoding="utf-8")
        log.info("Testimony written: %s", dest)
        return dest
    except Exception as e:
        log.warning("Testimony write failed (%s) — booting without it.", e)
        return None
