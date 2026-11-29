"""THE SCRATCH-DELETE FAST PATH, AND THE REDIRECT THAT FOOLED IT.

Wound (2026-11-02, found by reading the classifier rather than explaining it):
two approval cards in twenty minutes were RED for a purely cosmetic reason.
`_is_scratch_delete` splits the command tail on whitespace and demands every
non-flag token be a provably-safe scratch path — but a trailing shell redirect
GLUED to the path becomes a "path":

    rm -rf /tmp/wt-verify              -> green   (correct)
    rm -rf /tmp/wt-verify 2>/dev/null  -> RED     (wrong: `2>/dev/null` is not
                                                   a scratch path, so the
                                                   whitelist refuses and the
                                                   command falls through to
                                                   the `^rm\\s` red pattern)

CUT: strip DISCARDING redirections (`2>/dev/null`, `>/dev/null`, `>>/dev/null`,
`&>/dev/null`, `2>&1`, `>&2`) from the token scan. The guard rail is that only
redirects which DISCARD output may be stripped — a redirect to any real target
would still be a write, so it must keep poisoning the set. Without that rail,
`rm -rf /tmp/x > /etc/passwd` would step from defcon to green: a loosening. It
does not, and the tests below prove both directions.

PROTECTED: these tests may only ever be made stricter.
"""

import pytest

from harness.safety import classify_command, register_scratch_root

# A path inside the trusted workspace, expressed WITHOUT naming the
# operator's host layout (S004: my own files leak, not the drones').
ROOT = "/srv/work"


def c(cmd):
    return classify_command(cmd, working_dir=ROOT)


# ── the fix: discarding redirects no longer poison the fast path ─────────

DISCARDS = [
    "rm -rf /tmp/wt-verify 2>/dev/null",
    "rm -rf /tmp/wt-verify >/dev/null",
    "rm -rf /tmp/wt-verify >>/dev/null",
    "rm -rf /tmp/wt-verify &>/dev/null",
    "rm -rf /tmp/wt-verify 1>/dev/null",
    "rm -f /tmp/wt-verify/out.txt 2>/dev/null",
]


@pytest.mark.parametrize("cmd", DISCARDS)
def test_a_discarding_redirect_does_not_trip_the_gate(cmd):
    """The wound itself: these were RED approval cards, and should never be."""
    assert c(cmd) == "green", cmd


def test_the_real_card_from_tonight():
    """Verbatim the shape that produced the 20:00:45 and 20:11:26 cards."""
    cmd = ("cd /srv/work && git worktree list; "
           "rm -rf /tmp/wt-mergetest-3ac42ee 2>/dev/null; git worktree prune")
    assert c(cmd) != "red"


# ── the guard rail: the fix must not WIDEN anything ──────────────────────

NOT_FIXED_BY_STRIPPING = [
    # A redirect to a REAL target is a write, not a discard. Stripping it
    # would let a destructive command quietly write anywhere.
    "rm -rf /tmp/wt-verify > /etc/passwd",
    "rm -rf /tmp/wt-verify > /tmp/../etc/passwd",
    "rm -rf /tmp/wt-verify >> /etc/passwd",
    "rm -rf /tmp/wt-verify > /home/alice/keepme",
    # One bad path still poisons the whole set (unchanged by the fix).
    "rm -rf /tmp/wt-verify /etc/nginx",
    # Traversal out of the root is still not a scratch delete.
    "rm -rf /tmp/../etc/nginx",
]


@pytest.mark.parametrize("cmd", NOT_FIXED_BY_STRIPPING)
def test_a_writing_redirect_still_poisons_the_set(cmd):
    assert c(cmd) != "green", cmd


def test_a_redirect_to_a_real_target_stays_at_the_floor():
    """The specific loosening this fix must not cause."""
    assert c("rm -rf /tmp/wt-verify > /etc/passwd") == "defcon"


# ── the pre-existing contract is unweakened ──────────────────────────────

STILL_NOT_GREEN = [
    "rm -rf /tmp",
    "rm -rf /tmp/",
    "rm $SCRATCH/file",
    "rm -rf /tmpfoo/file",
    "rm -rf",                      # nothing to delete, and no redirect either
]


@pytest.mark.parametrize("cmd", STILL_NOT_GREEN)
def test_no_loosening_of_the_original_tricks(cmd):
    assert c(cmd) != "green", cmd


def test_registered_scratch_root_with_a_redirect():
    register_scratch_root("/home/alice/.local/share/aedelgard/scratch")
    assert c("rm -rf /home/alice/.local/share/aedelgard/scratch/run42 "
             "2>/dev/null") == "green"
    # the root itself still needs a child path
    assert c("rm -rf /home/alice/.local/share/aedelgard/scratch "
             "2>/dev/null") != "green"
