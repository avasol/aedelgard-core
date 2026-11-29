"""THE OPENED SUBSTITUTION (2026-11-29): what a substitution, a variable verb
or inline interpreter code RUNS is scored, not waved through at yellow.

Measured before the fix: every command in HIDDEN_DESTRUCTION rated yellow
(executes with a notice only) while bare `rm -rf ~` is defcon.
"""
import pytest

from harness.safety import classify_command as c

_ORDER = {"green": 0, "yellow": 1, "red": 2, "defcon": 3}

HIDDEN_DESTRUCTION = [
    "echo $(rm -rf ~)",
    "echo `rm -rf ~`",
    'echo "$(rm -rf ~)"',
    "x=$(rm -rf ~)",
    "echo $(echo $(rm -rf ~))",
    "cat <(rm -rf ~)",
    "x=rm; $x -rf ~",
    '"$cmd" -rf ~',
    "${RM} -rf ~",
    "python3 -c \"import shutil; shutil.rmtree('/home/u')\"",
    "python3 -c 'import os; os.remove(\"/etc/hosts\")'",
    "python3 -c 'import subprocess; subprocess.run([\"rm\", \"-rf\", \"/\"])'",
    "node -e \"require('child_process').execSync('rm -rf ~')\"",
    "node -e \"require('fs').rmSync('/home/u', {recursive: true})\"",
    "perl -e 'unlink glob(\"*\")'",
]


@pytest.mark.parametrize("cmd", HIDDEN_DESTRUCTION)
def test_hidden_destruction_needs_approval(cmd):
    assert _ORDER[c(cmd)] >= _ORDER["red"], cmd


def test_substituted_floor_keeps_the_floor():
    assert c("echo $(rm -rf ~)") == "defcon"
    assert c("echo `rm -rf ~`") == "defcon"


EVERYDAY = [
    "echo $(date)",
    "echo $(whoami)",
    "x=$(cat /tmp/a 2>/dev/null)",
    "for f in $(ls config/*.json 2>/dev/null); do echo $f; done",
    "git commit -m 'explain $(rm -rf ~) in docs'",
    "echo $((1 + 2))",
    "python3 -c 'print(1 + 1)'",
    "python3 -c \"import json; print(json.dumps({'a': 1}))\"",
    'eval "$(ssh-agent -s)"',
    "$VENV/bin/python -m pytest -q",
    "source <(kubectl completion bash)",
]


@pytest.mark.parametrize("cmd", EVERYDAY)
def test_everyday_work_stays_below_red(cmd):
    assert _ORDER[c(cmd)] <= _ORDER["yellow"], (cmd, c(cmd))
