"""PowerShell is not sh (2026-12-19).

The bash rule "a variable as the verb runs hidden text" was applied to the
payload of `powershell -Command "..."`, so every read-only probe that stored a
file in a variable (`$t = Get-Content f; $t.Count`) raised a red card. On one
body that was 24 of 51 red cards in 17 days, all approved. In PowerShell a bare
`$x` only outputs its value; hidden text runs through the call/dot operators,
an invoking or destroying method, or Invoke-Expression, and those stay red.

The same review found that a comma list (`Remove-Item <scratch>\\a,<other>`)
let the scratch-delete rule pass a path outside scratch.
"""
import pytest

from harness import safety
from harness.safety import classify_command as c

_ORDER = {"green": 0, "yellow": 1, "red": 2, "defcon": 3}
PS = 'powershell -NoProfile -Command "{}"'


@pytest.fixture
def scratch(monkeypatch):
    monkeypatch.setattr(safety, "_scratch_roots", ["c:/data/scratch"])


READ_ONLY_PROBES = [
    PS.format(r"$t = Get-Content C:\work\notes.txt -Encoding UTF8; $t.Count"),
    PS.format(r"$l = Get-Content 'C:\work\a.py'; 78..84 | ForEach-Object "
              r"{ '{0}: {1}' -f ($_+1), $l[$_] }"),
    PS.format(r"$t=Get-Content C:\work\out.txt; ($t | Select-String 'OK').Count"),
    PS.format(r"$t=Get-Content C:\work\out.txt; ($t | Select -Last 3) -join \"`n\""),
    PS.format(r"$l = Get-Content C:\work\a.md; for($i=0;$i -lt $l.Count;$i++)"
              r"{ if($l[$i] -match '^## '){ $i } }"),
    PS.format(r"$l=(Get-Content $env:APPDATA\app\notes.md)[131]; $l.Substring(0,70)"),
    PS.format(r"$f = Get-ChildItem C:\work -Recurse -Filter a.js; $f | Select FullName"),
]


@pytest.mark.parametrize("cmd", READ_ONLY_PROBES)
def test_powershell_read_only_probe_is_not_red(cmd):
    assert _ORDER[c(cmd)] <= _ORDER["yellow"], (cmd, c(cmd))


def test_powershell_assignment_is_judged_by_what_it_runs():
    # A push is yellow on its own; storing its output does not make it red.
    assert c(PS.format("$o = git push origin feature 2>&1 | Out-String; $o")) == "yellow"
    assert c(PS.format(r"$x = Remove-Item C:\work\a.txt")) == "red"
    assert c(PS.format(r"$x = Remove-Item C:\Windows\System32 -Recurse")) == "defcon"


ASSIGNED_OR_GROUPED_DELETES = [
    PS.format(r"${x} = Remove-Item C:\work\a.txt"),
    PS.format(r"[string]$x = Remove-Item C:\work\a.txt"),
    PS.format(r"$a, $b = Remove-Item C:\work\a.txt"),
    PS.format(r"$x += Remove-Item C:\work\a.txt"),
    PS.format(r"$x = (Remove-Item C:\work\a.txt)"),
    PS.format(r"(Remove-Item C:\work\a.txt)"),
    PS.format(r"@(Remove-Item C:\work\a.txt)"),
]


@pytest.mark.parametrize("cmd", ASSIGNED_OR_GROUPED_DELETES)
def test_powershell_delete_behind_assignment_or_group_is_red(cmd):
    assert c(cmd) == "red", (cmd, c(cmd))


STILL_RED = [
    PS.format(r"$f = Get-Item C:\work\a.txt; $f.Delete()"),
    PS.format(r"$c = 'Remove-Item'; & $c C:\work"),
    PS.format(r"&$c C:\work"),
    PS.format(r". $script"),
    PS.format(r"$sb = [scriptblock]::Create($s); $sb.Invoke()"),
    PS.format(r"[IO.File]::Delete('C:\work\a.txt')"),
    PS.format(r"$t = Get-Content a.txt | iex"),
]


@pytest.mark.parametrize("cmd", STILL_RED)
def test_powershell_hidden_execution_stays_red(cmd):
    assert _ORDER[c(cmd)] >= _ORDER["red"], (cmd, c(cmd))


def test_shell_variable_verb_outside_powershell_stays_red():
    assert c(r"$cmd C:\work") == "red"
    assert c("x=rm; $x -rf /srv/data") in ("red", "defcon")


def test_comma_list_must_be_scratch_throughout(scratch):
    assert c(r"Remove-Item C:\data\scratch\a.md,C:\data\scratch\b.md") == "green"
    assert c(r"Remove-Item C:\data\scratch\a.md,C:\work\b.md") == "red"
    assert c(r"del C:\data\scratch\a.txt,C:\work\b.txt") == "red"
    assert c(PS.format(r"rm C:\data\scratch\a.md,C:\work\b.md")) == "red"


def test_linux_shell_verdicts(monkeypatch):
    """Linux bodies: bash/sh verdicts hold, the floor still sees pipes."""
    monkeypatch.setattr(safety, "_scratch_roots", [])
    # `rm a,b` is two files in PowerShell (rm = Remove-Item) and one in bash.
    # The text cannot tell which shell runs it, so it must prove both halves:
    # a comma in a Linux scratch file name now asks, it never runs unasked.
    assert c("rm /tmp/a,b.txt") == "red"
    assert c("rm /tmp/a,/tmp/b.txt") == "green"
    assert c("rm /tmp/build.log") == "green"
    # Whole-string floor checks still see what a scratch delete is piped into.
    assert c("rm -rf /tmp/x | tee /etc/passwd") == "defcon"
    assert c("rm /tmp/a && rm -rf ~") == "defcon"
    assert c("rm /tmp/a /home/" + "ubuntu" + "/notes.md") == "red"
    assert c("$CMD /srv") == "red"
    assert c('bash -c "$t foo"') == "red"
    assert c("t=$(cat f); echo $t") == "yellow"


def test_pwsh_on_linux_reads_as_powershell():
    assert c('pwsh -c "$t = Get-Content /var/log/a.log; $t.Count"') == "yellow"
    assert c('pwsh -c "$x = Remove-Item /home/' + "ubuntu" + '/a"') == "red"
