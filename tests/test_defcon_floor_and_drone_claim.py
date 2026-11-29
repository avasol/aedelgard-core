"""Acceptance tests for:
1. Narrowed DEFCON 1 floor in harness/safety.py:
   - Operational queues inside the Aedelgard data root (drone/, scratch/,
     inbox/, debug/, mind/, webview2/) on both Linux (.local/share/aedelgard)
     and Windows (AppData\\Local\\Aedelgard, AppData\\Roaming\\Aedelgard) do NOT
     trigger DEFCON 1 on mv/rm/del/Move-Item/Remove-Item.
   - Moving/cleaning drone completion markers inside drone/done/ is green/yellow,
     never defcon or red.
   - Crown-jewel Aedelgard paths (the data root itself, palace/, config/,
     memory/, archive/, skills/, extensions/, .env, keyring.enc,
     local-keyring.enc) remain DEFCON 1.
   - On Windows, developer workspace directories under C:\\Users\\<user>\\...
     (e.g. C:\\Users\\alice\\git\\myrepo, C:\\Users\\alice\\source\\repos\\app)
     can be registered as Trusted Workspace Roots (/repo) and do NOT trigger
     DEFCON 1 on file moves/deletes (while bare C:\\Users, bare C:\\Users\\<user>,
     Documents, Desktop, Downloads, Pictures, OneDrive, and credentials remain
     DEFCON 1).
2. Claim-before-wake in Scheduler._drone_bell_loop (harness/scheduler.py):
   - Before awaiting _send_agent_message, _drone_bell_loop atomically claims
     markers from drone/done/<id>.json into drone/done/inflight/<id>.json so
     drone/done/ has 0 waiting markers while the [SYSTEM:DRONE_DONE] turn is
     running (preventing duplicate wakes, stale Waiting: 1 counts, and agent
     shell mv collisions).
   - When _send_agent_message returns True, claimed markers move to
     drone/done/delivered/<id>.json (tolerating FileNotFoundError if the marker
     was already moved during the turn).
   - When _send_agent_message returns False (or raises), claimed markers are
     restored from drone/done/inflight/ back to drone/done/ so the next tick
     retries cleanly.
   - Orphaned markers left in drone/done/inflight/ from an interrupted process
     are recovered on the next tick.
"""
from __future__ import annotations

import asyncio
import json

import pytest

from harness import drone_service as ds
from harness import safety
from harness.scheduler import Scheduler
from tests.test_drone_service import setup  # noqa: F401


# ── 1. Operational Aedelgard subdirectories are NOT DEFCON 1 ────────────────


@pytest.mark.parametrize(
    "cmd",
    [
        "mv -f /home/alice/.local/share/aedelgard/drone/done/e4d332c02940.json /home/alice/.local/share/aedelgard/drone/done/delivered/",
        "mv /home/alice/.local/share/aedelgard/drone/done/a.json /home/alice/.local/share/aedelgard/drone/delivered/a.json",
        "rm -f /home/alice/.local/share/aedelgard/drone/done/e4d332c02940.json",
        "rm -rf /home/alice/.local/share/aedelgard/drone/work/job123",
        "rm -f /home/alice/.local/share/aedelgard/inbox/drop1.txt",
        "rm -f /home/alice/.local/share/aedelgard/debug/inflight/turn1.json",
        "cp tower/templates/chat.html /home/alice/.local/share/aedelgard/mind/tower/templates/chat.html",
        r"move-item C:\Users\alice\AppData\Local\Aedelgard\drone\done\a.json C:\Users\alice\AppData\Local\Aedelgard\drone\done\delivered\a.json",
        r"del C:\Users\alice\AppData\Local\Aedelgard\drone\done\a.json",
        r"Remove-Item -Force C:\Users\alice\AppData\Roaming\Aedelgard\inbox\letter.kin",
    ],
)
def test_operational_aedelgard_subdirs_never_trigger_defcon(cmd):
    tier = safety.classify_command(cmd)
    assert tier != "defcon", f"{cmd!r} unexpectedly classified as defcon"


def test_drone_done_housekeeping_mv_is_not_red_or_defcon():
    cmd = (
        "mv -f /home/alice/.local/share/aedelgard/drone/done/e4d332c02940.json "
        "/home/alice/.local/share/aedelgard/drone/done/delivered/"
    )
    assert safety.classify_command(cmd) in ("green", "yellow")


@pytest.mark.parametrize(
    "cmd",
    [
        "rm -rf /home/alice/.local/share/aedelgard",
        "rm -rf /home/alice/.local/share/aedelgard/",
        "rm -rf /home/alice/.local/share/aedelgard/palace",
        "rm -rf /home/alice/.local/share/aedelgard/config",
        "rm -rf /home/alice/.local/share/aedelgard/memory",
        "rm -f /home/alice/.local/share/aedelgard/local-keyring.enc",
        "rm -f /home/alice/.local/share/aedelgard/keyring.enc",
        "rm -f /home/alice/.local/share/aedelgard/.env",
        r"Remove-Item -Recurse -Force C:\Users\alice\AppData\Local\Aedelgard\palace",
        r"Remove-Item -Recurse -Force C:\Users\alice\AppData\Local\Aedelgard\config",
        r"del C:\Users\alice\AppData\Local\Aedelgard\local-keyring.enc",
    ],
)
def test_crown_jewel_aedelgard_paths_stay_defcon(cmd):
    assert safety.classify_command(cmd) == "defcon", cmd


# ── 2. Windows developer workspaces under C:\Users\<user>\... ───────────────


def test_windows_workspace_under_user_profile_can_be_trusted_repo_and_not_defcon():
    safety.clear_trusted_repos()
    win_repo = r"C:\Users\alice\git\aedelgard-body"
    try:
        assert safety.is_unsafe_repo_root(win_repo) is False
        safety.register_trusted_repo(win_repo)
        assert safety.is_in_trusted_repo(win_repo) is True
        assert safety.is_in_trusted_repo(r"C:\Users\alice\git\aedelgard-body\harness") is True

        # Local git iteration inside Windows trusted repo is green
        assert safety.classify_command("git add . && git commit -m 'ok'", working_dir=win_repo) == "green"
        # File move/delete inside Windows workspace is yellow/red, never DEFCON 1
        assert safety.classify_command(r"move-item C:\Users\alice\git\aedelgard-body\a.txt C:\Users\alice\git\aedelgard-body\b.txt", working_dir=win_repo) != "defcon"
        assert safety.classify_command(r"Remove-Item C:\Users\alice\git\aedelgard-body\dist\old.js", working_dir=win_repo) == "red"
    finally:
        safety.clear_trusted_repos()


@pytest.mark.parametrize(
    "cmd",
    [
        r"del /s /q C:\Users",
        r"rd /s /q C:\Users\alice",
        r"Remove-Item -Recurse -Force C:\Users\alice\Documents",
        r"Remove-Item -Recurse -Force C:\Users\alice\Desktop",
        r"Remove-Item -Recurse -Force C:\Users\alice\Downloads",
        r"move-item C:\Users\alice\Documents\tax.xlsx C:\tmp\x",
        r"del C:\Users\alice\.ssh\id_ed25519",
    ],
)
def test_windows_personal_folders_and_profile_root_stay_defcon(cmd):
    assert safety.classify_command(cmd) == "defcon", cmd


# ── 3. Claim-before-wake in Scheduler._drone_bell_loop ──────────────────────


def test_bell_claims_marker_into_inflight_during_turn_and_tolerates_manual_removal(setup):
    data, _ = setup()
    done = data / "drone" / "done"
    done.mkdir(parents=True, exist_ok=True)
    (done / "job_claim_1.json").write_text(
        json.dumps({"id": "job_claim_1", "model": "m1", "verdict": "pass", "text": "Drone verdict: pass"}),
        encoding="utf-8",
    )

    observed_during_turn = {}

    class S:
        async def _send_agent_message(self, prompt, channel_id):
            # While the turn is in-flight, done/*.json must already be empty (claimed into inflight/)
            observed_during_turn["done_files"] = [p.name for p in done.glob("*.json")]
            observed_during_turn["waiting_count"] = ds.state()["waiting"]
            observed_during_turn["inflight_files"] = [
                p.name for p in (done / "inflight").glob("*.json")
            ] if (done / "inflight").exists() else []
            # Simulate an agent or concurrent cleanup removing the inflight file mid-turn
            for p in (done / "inflight").glob("*.json"):
                p.unlink()
            return True

    asyncio.run(Scheduler._drone_bell_loop(S(), first_delay=0, interval=0, max_ticks=1))
    assert observed_during_turn["done_files"] == []
    assert observed_during_turn["waiting_count"] == 0
    assert observed_during_turn["inflight_files"] == ["job_claim_1.json"]


def test_bell_recovers_orphaned_inflight_markers_on_next_tick(setup):
    data, _ = setup()
    inflight = data / "drone" / "done" / "inflight"
    inflight.mkdir(parents=True, exist_ok=True)
    (inflight / "orphan99.json").write_text(
        json.dumps({"id": "orphan99", "model": "m1", "verdict": "pass", "text": "Drone verdict: pass"}),
        encoding="utf-8",
    )

    calls = []

    class S:
        async def _send_agent_message(self, prompt, channel_id):
            calls.append((prompt, channel_id))
            return True

    asyncio.run(Scheduler._drone_bell_loop(S(), first_delay=0, interval=0, max_ticks=1))
    assert len(calls) == 1
    assert "orphan99" in calls[0][0]
    assert (data / "drone" / "done" / "delivered" / "orphan99.json").exists()
    assert not (inflight / "orphan99.json").exists()
