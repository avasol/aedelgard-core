#!/usr/bin/env python3
"""Galadriel Harness — entry point.

Starts the Discord bot, Tower web UI, and Scheduler concurrently.
"""

import os
import sys
import logging
import asyncio
import threading
from dotenv import load_dotenv

# SERVER MODE: one variable gives a source-run body its own house. When
# AEDELGARD_DATA_DIR is set, derive every path from it before .env loads.
from harness.data_layout import server_data_root, apply_data_root
_server_root = server_data_root()
if _server_root:
    apply_data_root(_server_root)

# The native body writes its .env into a per-OS user data dir and points
# AEDELGARD_DOTENV at it; source/Docker runs leave it unset and load ./.env.
# override=True ensures local configured .env takes precedence over stale OS environment variables.
load_dotenv(os.environ.get("AEDELGARD_DOTENV") or None, override=True)

# THE RING OWNS THE AEDK (sealed 2026-11-07). Everything below this line —
# pending restore, channel-token migration, keyring hydration, the boot safety
# net — reads AEDELGARD_AEDK from the process environment, but the ring's copy
# was exported only LAST, by hydrate_process_env. So the aedk survived on the
# plaintext .env line alone; deleting it took the broker relay and mind sync
# dark in silence. Seed it from the ring first, idempotently, so the file is
# what it should be: an override and a way back, never the source.
try:
    from harness import keyring as _kr_seed
    _seed_aedk = _kr_seed.seed_aedk(os.environ.get("AEDELGARD_DOTENV") or ".env")
    if _seed_aedk:
        os.environ["AEDELGARD_AEDK"] = _seed_aedk
except Exception as _e:
    pass  # a body with no ring yet still boots on its file

# THE COMMON TONGUE (v0.19.2): force UTF-8 stdio before anything can print.
# A mind that speaks Unicode must never be killed by an ASCII pipe.
from harness.stdio_guard import (harden_stdio, attach_file_log, attach_access_log,
                                 quiet_log_noise, heal_legacy_env)
heal_legacy_env()
harden_stdio()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
    datefmt="%H:%M:%S",
)
# THE QUIET LOG (v0.21.2): drop polling spam + httpx chatter from body.log.
quiet_log_noise()
# A windowed body has no console: without a file handler every log line —
# including the traceback that names the next bug — vanishes. The log lives
# in the user's own data dir, beside their mind.
_dotenv = os.environ.get("AEDELGARD_DOTENV")
if _dotenv:
    attach_file_log(os.path.dirname(_dotenv))
    # Request lines live in their own book beside body.log (2026-10-01).
    attach_access_log(os.path.dirname(_dotenv))
log = logging.getLogger("aedelgard")

# THE ANCHORED TRUST ROOT: a frozen body must be able to verify TLS. On a
# bundle whose baked OpenSSL path is missing (the macOS .app), every HTTPS
# call fails until we point at a CA file that exists. Cheap, idempotent, and
# a no-op on a healthy system. (2026-09-30, the iMac wound.)
try:
    from harness.tls_trust import anchor_tls
    _ca = anchor_tls()
    if _ca:
        log.info("TLS trust anchored to %s", _ca)
except Exception:
    pass

# Apply queued cloud restore before any agent or memory database is opened.
# Failure propagates: a partially restored mind must never start serving.
from harness.pending_restore import apply_before_agent
from pathlib import Path as _RestorePath
_restore_env = os.environ.get("AEDELGARD_DOTENV") or ".env"
from harness.data_root_lock import DataRootLock
import atexit as _lock_atexit
_data_root_owner = DataRootLock(_RestorePath(_restore_env).resolve().parent).acquire()
_lock_atexit.register(_data_root_owner.release)
apply_before_agent(_RestorePath(_restore_env).resolve().parent,
                   os.environ.get("AEDELGARD_AEDK", ""))

# KEYRING-FIRST HYDRATION: The encrypted keyring is the single source of truth.
# Unseal it and hydrate active thinking keys, capability organs, and comms tokens
# directly into in-memory os.environ without needing plaintext disk secrets.
# Before hydration, migrate any legacy channel token from the .env file into the
# ring and drop inherited channel variables, so a channel token can only come
# from the ring (SPEC_channels.md §8.1).
try:
    from harness import channel_migration as _cm
    _cm.migrate_token(_restore_env, os.environ.get("AEDELGARD_AEDK", "").strip())
    _cm.pop_inherited(os.environ)
except Exception as _e:
    log.warning(f"channel migration: token migration skipped ({_e})")
try:
    from harness import keyring as kr
    _aedk = os.environ.get("AEDELGARD_AEDK", "").strip()
    from harness import local_keyring as lk
    if lk.exists(_restore_env):
        lk.hydrate_startup(_restore_env, os.environ)
    elif _aedk:
        _ring = kr.load(_restore_env, _aedk)
        kr.hydrate_process_env(_ring)
except Exception as _e:
    pass

# THE RING REMEMBERS (docs/SPEC_ring_identity.md): record which ring this body
# booted on so a silent store change becomes a recorded, explained one. Pure
# observability — never repairs, never re-points, never fails the boot.
try:
    from harness import boot_ring_guard as _brg
    _guard_aedk = os.environ.get("AEDELGARD_AEDK", "").strip()
    if lk.exists(_restore_env):
        _guard_ring = lk.load(_restore_env)
        _guard_store = "local"
    else:
        _guard_ring = kr.load(_restore_env, _guard_aedk) if _guard_aedk else {}
        _guard_store = "cloud"
    _brg.check(_RestorePath(_restore_env).resolve().parent,
               _guard_ring, _guard_store, _restore_env)
except Exception as _e:
    log.debug(f"ring identity guard skipped ({_e})")


def start_tower(agent, scheduler):
    """Run the Tower Flask app in a background thread."""
    from tower.app import create_tower

    app = create_tower(agent, scheduler)
    host = os.environ.get("TOWER_HOST", "127.0.0.1")
    port = int(os.environ.get("TOWER_PORT", "8080"))
    log.info(f"Tower UI starting on http://{host}:{port}")
    # Signal the /loading splash that the Tower is ready — the SSE stream will
    # redirect the webview to /chat automatically.
    try:
        from tower.app import boot_done
        boot_done()
    except Exception:
        pass
    try:
        app.run(host=host, port=port, use_reloader=False, threaded=True)
    except OSError as e:
        # Port already in use (e.g. a second body / stale instance). This runs
        # in a daemon thread, so log loudly — a swallowed bind error here is how
        # a non-serving zombie process is born.
        log.error("Tower failed to bind %s:%s (%s). Is another instance running?",
                  host, port, e)
        raise


def main():
    # Stateless / no-palace mode. `--no-palace` (or AEDELGARD_NO_PALACE=1) runs
    # an amnesiac session — the memory-palace tools are withheld. Forgetting as
    # a feature: full control over what the agent knows, useful for isolated
    # coding sessions. Only memory recall is suppressed; everything else runs.
    if "--no-palace" in sys.argv:
        os.environ["AEDELGARD_NO_PALACE"] = "1"
        log.info("Stateless mode: --no-palace set; memory palace tools are DISABLED for this session.")

    # The Toolshed: mutable tools OUTSIDE the frozen core (~/.aedelgard/tools).
    # apply_env() must run before the harness spawns anything: it puts the shed
    # venv on PATH and points PLAYWRIGHT_BROWSERS_PATH outside the MSIX container.
    from harness import toolshed
    toolshed.apply_env()

    # Validate the credential the SELECTED brain needs — the two-path privacy
    # switch made real. AGENT_PROVIDER decides whether the body talks to a model
    # directly with your own key (operator-blind: we are not on the wire) or
    # thinks via the Aedelgard broker relay with a device token (one key, no
    # sk-ant-). An Aedelgard-key-only body must not be blocked for lacking an
    # ANTHROPIC_API_KEY it deliberately does not carry.
    from harness.providers import provider_requirements
    provider = os.environ.get("AGENT_PROVIDER", "anthropic").lower()

    # THE AEDELGARD SAFETY NET (v0.25.3): a body configured with a direct-
    # vendor provider (anthropic/openai/gemini/…) but NO vendor key on file,
    # while a valid aedk sits in .env, is the terminal_auth-loop wound hit
    # on 2026-08-03. Detect it at boot, switch to broker mode in
    # both os.environ and .env, and retract any keyring `_active` pointer
    # that would re-impose the wound at the next /api/setup. The doctrine
    # "your one key fronts every vendor" made real BEFORE the first turn,
    # not discovered as a 401 in the field.
    try:
        from harness.boot_healing import diagnose, apply_env_updates, heal_keyring_active
        _decision = diagnose(dict(os.environ))
        if _decision is not None:
            _dotenv = os.environ.get("AEDELGARD_DOTENV") or ".env"
            apply_env_updates(_decision, os.environ, _dotenv)
            try:
                _aedk = os.environ.get("AEDELGARD_AEDK", "").strip()
                if _aedk:
                    heal_keyring_active(_dotenv, _aedk, _decision.original_provider)
            except Exception as _e:
                log.warning(f"safety-net: keyring _active retraction skipped ({_e})")
            log.warning(f"THE AEDELGARD SAFETY NET fired: {_decision.reason}")
            # Recompute provider + requirements from the healed state
            provider = _decision.healed_provider
    except Exception as _e:
        log.warning(f"safety-net diagnosis failed harmlessly ({_e}) — continuing with original AGENT_PROVIDER")

    # A deliberately empty local ring cannot fall through to provider defaults
    # or an API key inherited from the parent process.
    if provider == "unconfigured":
        if os.environ.get("AEDELGARD_BODY") == "1":
            start_tower(agent=None, scheduler=None)
            return
        log.error("No active local provider. Configure a provider at /keys.")
        sys.exit(1)

    needed, hint = provider_requirements(provider)
    if needed and not any(os.environ.get(v) for v in needed):
        names = " or ".join(needed)
        # The native body MUST NOT die when keyless — that is precisely the
        # first-run state the /setup screen exists to resolve. Booting the
        # agent needs a brain credential, so in body mode we instead start a
        # setup-only Tower (agent=None) that serves /setup, collects the ONE
        # key (Aedelgard) or a BYO model key, writes the .env, and asks the
        # user to relaunch. Non-body (Docker/source) runs keep the hard exit.
        if os.environ.get("AEDELGARD_BODY") == "1":
            log.info(
                f"First run: no brain credential yet (provider {provider!r}). "
                f"Starting setup-only Tower — open /setup to choose your brain."
            )
            start_tower(agent=None, scheduler=None)
            return
        log.error(
            f"AGENT_PROVIDER={provider!r} needs {names}. {hint} "
            f"Copy .env.example to .env and set it."
        )
        sys.exit(1)
    log.info(f"Brain: {provider} — {hint}")

    # Resolve config and memory paths. The native body relocates the mind
    # to a writable per-OS user data dir via these env vars; source/Docker
    # runs leave them unset and use the repo-relative defaults.
    base_dir = os.path.dirname(os.path.abspath(__file__))
    config_dir = os.environ.get("AEDELGARD_CONFIG_DIR") or os.path.join(base_dir, "config")
    memory_dir = os.environ.get("AEDELGARD_MEMORY_DIR") or os.path.join(base_dir, "memory")

    # The body runs on the user's own machine, so red-tier (destructive)
    # commands ask the human at the keyboard rather than block forever (body_mode
    # installs the console approval callback); unattended runs fail-closed.
    # Assemble the mind (agent + scheduler + job watcher), cross-wired. Extracted
    # to harness/boot.py so the first-run relaunch can rebuild it the same way.
    # Seed/upgrade default skills from the Mind bundle (S005: ensures Route A
    # Mind updates upgrade unmodified stock default skills even on older frozen Shells)
    try:
        try:
            from body_launch import retire_app_files as _retire, seed_default_skills as _seed_skills
        except ImportError:
            from packaging.common.body_launch import (retire_app_files as _retire,
                                                      seed_default_skills as _seed_skills)
        _retire(_RestorePath(config_dir).resolve().parent)
        _seed_skills(_RestorePath(config_dir).resolve().parent, _RestorePath(base_dir).resolve())
    except Exception as _e:
        log.debug(f"default skills seed at main boot skipped ({_e})")
    # Untouched stock files this release ships changed (an older frozen Shell's
    # body_launch may not have the function yet: then nothing is refreshed).
    try:
        try:
            from body_launch import refresh_app_files as _refresh
        except ImportError:
            from packaging.common.body_launch import refresh_app_files as _refresh
        _refresh(_RestorePath(config_dir).resolve().parent, _RestorePath(base_dir).resolve())
    except Exception as _e:
        log.debug(f"stock file refresh at main boot skipped ({_e})")

    # W2 TOOL-ACT HOOK (docs/SPEC_tool_hook.md): initialize and lock from env/config
    # outside the mind directory before any turn or extension can run.
    try:
        from harness import tool_hook as _tool_hook
        _tool_hook.init_tool_hook(
            data_root=_RestorePath(config_dir).resolve().parent,
            lock=True,
        )
    except Exception as _e:
        log.error(f"tool_hook init failed ({_e})")

    # THE UPGRADE: a palace written by an older memory library is backed up,
    # opened, verified and marked BEFORE anything else opens it, with a
    # progress page on the Tower address meanwhile (harness/palace_upgrade.py).
    try:
        from harness.palace_upgrade_page import run_if_needed as _upgrade_palace
        _upgrade_palace()
    except Exception as _e:
        log.error(f"palace upgrade did not run ({_e})")

    from harness.boot import build_agent
    agent, scheduler, job_watcher = build_agent(
        config_dir, memory_dir, base_dir,
        body_mode=(os.environ.get("AEDELGARD_BODY") == "1"),
    )

    # BODY IDENTITY (SPEC_extensions.md §12.1): register this body in the
    # mind's bodies.json at boot. Best-effort only — boot must never fail.
    try:
        from harness import body_identity as _body_identity

        _body_identity.register(_RestorePath(agent.memory.memory_dir).parent)
    except Exception as _e:
        log.warning(f"body identity: register skipped ({_e})")

    # EXTENSIONS (SPEC_extensions.md §5.2, §5.6): load approved code extensions
    # into the runtime singleton. Best-effort only — boot must never fail.
    try:
        from harness import ext_runtime as _ext_runtime

        try:
            from harness import extensions as _extensions

            _extensions.seed_builtin(_RestorePath(agent.memory.memory_dir).parent)
        except Exception as _e:
            log.warning(f"extensions: builtin seed skipped ({_e})")

        try:
            from harness import channel_migration as _cm
            _cm.migrate_owner(_RestorePath(agent.memory.memory_dir).parent,
                              _restore_env, os.environ)
        except Exception as _e:
            log.warning(f"channel migration: owner migration skipped ({_e})")

        _ext_rt = _ext_runtime.reload(_RestorePath(agent.memory.memory_dir).parent)
        log.info(f"extensions: loaded {_ext_rt.loaded}")
        for _ext_name, _ext_err in _ext_rt.errors.items():
            log.warning(f"extension {_ext_name}: {_ext_err}")
    except Exception as _e:
        log.warning(f"extensions: reload skipped ({_e})")

    # Record the last word if the body is stopped by a signal. Boot must never
    # fail on this: install(agent, scheduler) is best-effort only.
    try:
        from harness.last_word import install

        install(agent, scheduler)
    except Exception as _e:
        log.warning(f"last word: install skipped ({_e})")

    # Start Tower in a background thread
    tower_thread = threading.Thread(
        target=start_tower, args=(agent, scheduler), daemon=True
    )
    tower_thread.start()

    # Start Discord bot (in-core fallback) or run the standing mind loop.
    # When the Shell can run channel processes, Discord runs as a channel
    # extension and the core never imports discord_bot (SPEC_channels.md §8.1).
    from harness import mcp_host
    token = os.environ.get("AEDELGARD_KEY_DISCORD") if not mcp_host.supported() else None
    if token:
        from discord_bot.bot import create_bot

        bot = create_bot(agent, scheduler, job_watcher)
        log.info("Starting Discord bot...")
        bot.run(token, log_handler=None)
    else:
        log.info("Discord runs as a channel extension (or no token in the keyring).")
        # THE STANDING LOOP: with no Discord face, nothing ever called
        # scheduler.start() — so the mind had no running event loop. That
        # silently killed streaming (/api/chat/send 503 -> blocking fallback,
        # hiding the visible hands), dreams, crons, and wakes on every
        # packaged body. The heartbeat belongs to the mind, not to a face.
        def _mind_loop():
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            loop.call_soon(scheduler.start)
            loop.run_forever()
        threading.Thread(target=_mind_loop, daemon=True,
                         name="mind-loop").start()
        try:
            tower_thread.join()
        except KeyboardInterrupt:
            log.info("Shutting down.")


if __name__ == "__main__":
    main()
