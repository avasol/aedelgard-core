"""Agent construction, extracted from main.py so it has exactly one home.

`build_agent()` builds the GaladrielAgent + Scheduler + JobWatcher and wires them
together — the identical sequence main.py's keyed-boot path used inline. Having it
here lets:
  • main.py call it (no behaviour change — guarded by a parity test), and
  • the first-run flow rebuild the mind after /setup writes the .env (see the
    seamless relaunch in body_launch.py::relaunch).

It deliberately does NOT start the Tower or the Discord bot — the caller owns the
serving surface. It only assembles the mind.
"""

import logging

log = logging.getLogger("aedelgard.boot")


def build_agent(config_dir, memory_dir, base_dir, *, body_mode=False):
    """Assemble the agent and its scheduler/job-watcher. Returns
    (agent, scheduler, job_watcher), fully cross-wired, not yet served.

    body_mode=True installs the console approval callback so red-tier commands
    ask the human at the keyboard instead of fail-closing — the native-body
    behaviour. Non-body runs pass False (unattended = refuse destructive).
    """
    from harness.agent import GaladrielAgent
    from harness.scheduler import Scheduler
    from harness.job_watcher import JobWatcher
    from harness.channels import ChannelHub

    approval_callback = None
    if body_mode:
        from harness.local_approval import console_approval
        approval_callback = console_approval

    # THE TESTIMONY: regenerate config/BODY.md — the per-machine self-manifest
    # (package, version, update channel, OS, paths, brain, surfaces). Runs on
    # every boot in every mode, so an auto-update rewrites the version line by
    # itself and the mind never has to GUESS what it runs on. Never fatal.
    from harness import testimony
    testimony.write(config_dir, memory_dir)

    # THE SCHOOLS: relocate a legacy root CODING_PRINCIPLES.md into the
    # modular principles/ layout (idempotent, user edits travel verbatim).
    from harness import principles
    principles.migrate(config_dir)

    # THE CONSTITUTION (v0.21.14): lift the legacy Palace Protocol section
    # out of a pristine seeded SOUL.md — the article is code-owned now.
    # User-modified souls are left verbatim (eyes-open migration; never fatal).
    from harness import constitution
    constitution.migrate_soul(config_dir)

    # THE CRIER: if this boot is the first waking of a NEW packaged version,
    # announce the crossing once — a daily-log line so the mind itself knows
    # its body changed overnight, and a one-shot toast for the human (served
    # via /api/whatsnew until dismissed). Never fatal, silent from source.
    from harness import crier
    crier.cry(config_dir, memory_dir)

    # THE WAKINGS: one line per boot in <data dir>/wakings.jsonl, so the Status
    # page can say how often the body restarted. Never fatal.
    try:
        from pathlib import Path
        from harness import wakings
        wakings.record(Path(config_dir).resolve().parent, version=crier.running_version(config_dir))
    except Exception as e:
        log.warning(f"waking record: skipped ({e})")

    # THE AGING WATCH (I-016): a scar's companion skill is drafted
    # automatically and blessed never automatically — so a draft can age
    # forever while nobody decides. I-001 closed this class by hand on
    # 2026-09-09 and it recurred within three weeks. This is the trigger:
    # a boot with an aged draft says so, in the log and in the mind's own
    # daily log. Never fatal, silent when clean.
    try:
        from harness import graft
        _aged = graft.boot_draft_audit()
        if _aged:
            log.warning(_aged)
    except Exception as e:
        log.warning(f"draft aging audit: skipped ({e})")

    # THE CLEAN PAGE: one-time purge of base64 image noise that the old
    # serializer archived and mined into meaningless drawers. Receipt-gated,
    # backed up first, reversible (MIGRATIONS.md). Runs FIRST — it is the
    # likely cause of a bloated palace. Never fatal.
    try:
        from harness.palace import boot_noise_purge
        boot_noise_purge()
    except Exception as e:
        log.warning(f"noise_purge: skipped ({e})")
    # boot_prune was RETIRED 2026-11-05 (I-025) — see harness/palace.py.
    # It is gone, not merely disabled: bumping the threshold under it would have
    # preserved a blanket unattended delete. The purge thread above is the only
    # boot-time collector left, and it is receipt-gated and backed up.

    # Emit boot-status events for the /loading splash page.
    def _emit(msg, level="info"):
        try:
            from tower.app import boot_emit
            boot_emit(msg, level)
        except Exception:
            pass

    _emit("Initialising agent…")
    agent = GaladrielAgent(
        config_dir=config_dir,
        memory_dir=memory_dir,
        working_dir=base_dir,
        approval_callback=approval_callback,
    )
    log.info(f"Agent initialized (model: {agent.model})")
    _emit(f"Agent ready · {agent.model}", "ok")

    hub = ChannelHub(journal_getter=lambda: getattr(agent, "journal", None))
    scheduler = Scheduler(agent=agent, config_dir=config_dir, memory_dir=memory_dir, hub=hub)
    job_watcher = JobWatcher(agent=agent, hub=hub)

    # Cross-wire, exactly as the old inline boot did.
    agent.scheduler = scheduler
    agent.job_watcher = job_watcher
    agent.channels = hub

    from harness import boot_herald
    boot_herald.start_in_background(agent, scheduler, config_dir)

    return agent, scheduler, job_watcher
