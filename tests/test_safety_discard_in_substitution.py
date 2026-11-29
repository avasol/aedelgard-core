"""THE DISCARD THAT KEPT ITS CLOSING PAREN, AND THE TURN IT KILLED.

Wound (2026-11-03, read from a dead turn's trail rather than guessed): the
13:00 ambient reflection turn issued a read-only reconnaissance command ending
in a command substitution whose stderr was discarded —

    for f in $(ls config/*.json 2>/dev/null); do ... done

— and the gate classified it DEFCON 1, a deliberate-approval card. A silent
turn has no surface to answer a card with; the turn blocked, made no progress
for 900s, and was abandoned at 14:30. The workday's reflection was spent
asking a question no one could hear.

WHY IT IS THE SAME WOUND AS 2026-11-02 (Fix 1). Fix 1 ruled that a redirect
which provably DISCARDS output is not a write, and taught the token scan to
drop `2>/dev/null`. But `_segment_writes_protected` reads redirect targets
straight out of the text with `_REDIRECT`, whose target class is
`[^\\s;|&<>]+` — and inside `$(...)` the closing paren is not whitespace, so
it is glued to the path:

    echo $(ls /tmp 2>/dev/null)
                        ^^^^^^^^^^^ target text -> "/dev/null)"

The exemption in `_segment_writes_protected` compares that to the literal
`"/dev/null"`, so it does not fire; the poisoned string then reaches
`_segment_hits_protected`, where `/(etc|boot|usr|...|dev|...)(/|\\b)` matches
`/dev` — so a DISCARD is read as a WRITE TO /dev, a floor path. Fix 1 healed
the bare form and left the substitution form; the untested half is the half
that cost a turn.

CUT: `_is_dev_null_target` trims shell terminators before the /dev/null
comparison. Deliberately narrow — only the DISCARD is widened. A write to any
real path, and every read of a protected path, is untouched.

PROTECTED: these tests may only ever be made stricter.
"""

import pytest

from harness.safety import classify_command

# A path inside the trusted workspace, expressed WITHOUT the operator's host
# layout (S004: my own files leak, not the drones').
ROOT = "/srv/work"


def c(cmd, wd=ROOT):
    return classify_command(cmd, working_dir=wd)


# ── the wound: a discarded stderr inside a substitution ──────────────────
# Every line below is read-only reconnaissance. All raised a floor card.

READ_ONLY_WITH_DISCARD = [
    "echo $(ls config/*.json 2>/dev/null)",
    "for f in $(ls config/*.json 2>/dev/null); do echo $f; done",
    "echo `ls /tmp/a 2>/dev/null`",
    "x=$(cat /tmp/a 2>/dev/null)",
    "echo $(grep -c x /tmp/f 2>/dev/null)",
    "cd /srv/work && echo $(ls d 2>/dev/null)",
    "echo $(ls d 2>/dev/null | wc -l)",
]


@pytest.mark.parametrize("cmd", READ_ONLY_WITH_DISCARD)
def test_a_discarded_stderr_in_a_substitution_is_not_the_floor(cmd):
    """The 13:00 card, and its siblings. A discard is not a write to /dev."""
    assert c(cmd) != "defcon", cmd


def test_the_verbatim_card_that_killed_the_reflection_turn():
    """Verbatim the command whose card blocked the 13:00 reflection turn."""
    cmd = ('cd /srv/work && echo "=== legacy config files ==="; '
           'for f in $(ls config/*.json 2>/dev/null); do '
           'b=$(basename $f); n=$(grep -rl "$b" mind/ 2>/dev/null | wc -l); '
           'echo "$b  referenced_by=$n"; done')
    assert c(cmd) != "defcon", (
        "read-only reconnaissance must not raise a floor card on a silent turn")


# ── the guard rail: the exemption must not widen past /dev/null ──────────

STILL_THE_FLOOR = [
    # A protected READ is still a floor path, substitution or not.
    "x=$(cat /etc/shadow)",
    "cat /etc/shadow",
    # A WRITE to a real protected path inside a substitution is still a write.
    "echo $(echo hi > /etc/passwd)",
    # A real path that merely STARTS with /dev/null keeps its severity —
    # including one wearing a character that is legal in a filename.
    "echo hi > /dev/null.txt",
    "rm -rf /tmp/x > /dev/null.txt",
    "x=$(echo hi > /dev/null.txt)",
    "echo hi > /dev/null,",
    "echo hi > /dev/null/a",
    "echo hi > /dev/null/../null.sh",
    # A QUOTED target is a real path named "/dev/null)" — never exempted.
    "echo hi > '/dev/null)'",
    'echo hi > "/dev/null)"',
    # A bare /dev write stays the floor.
    "echo hi > /dev/sda",
]


@pytest.mark.parametrize("cmd", STILL_THE_FLOOR)
def test_a_real_read_or_write_is_still_the_floor(cmd):
    assert c(cmd) == "defcon", cmd


def test_dev_null_itself_is_unaffected_in_the_bare_form():
    """Fix 1's contract stays exactly as it was."""
    assert c("rm -rf /tmp/wt-x 2>/dev/null") == "green"
    assert c("ls /tmp 2>/dev/null") == "green"


# ── no loosening of the deletion floor ───────────────────────────────────

NOT_GREEN = [
    "rm -rf /tmp",
    "rm -rf /etc/nginx",
    "rm -rf /tmp/wt-x /etc/nginx",
    "rm -rf /tmp/wt-x > /etc/passwd",
    "rm -rf /tmp/../etc/nginx",
]


@pytest.mark.parametrize("cmd", NOT_GREEN)
def test_no_loosening_of_the_deletion_floor(cmd):
    assert c(cmd) != "green", cmd
