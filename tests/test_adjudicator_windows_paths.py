r"""Ring-0 on Windows: a backslash path is the same path.

POSIX ``shlex.split`` eats the backslashes of ``C:\Users\user\.ssh`` and leaves one
mangled word, so the keys, the config and their parents went unrecognised and
the command was left for a model to judge.
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from harness import adjudicator as adj

on_windows = pytest.mark.skipif(os.name != "nt", reason="Windows path semantics")


@pytest.mark.parametrize("cmd", [
    r"rm -rf C:\Users\user\.ssh",
    r"Remove-Item -Recurse C:\Users\user\.SSH",
    r'del "C:\Users\user\.ssh\id_ed25519"',
    r"cd C:\work && rm C:\Users\user\.ssh\config",
    r"rd /s /q C:\body\Harness",
])
def test_a_backslash_path_to_a_ring0_asset_is_seen(cmd, monkeypatch):
    monkeypatch.setattr(adj, "_WINDOWS", True, raising=False)     # proven on every platform's gate
    assert adj.ring0_reason(cmd) == "ring0_protected"
    assert adj.never_delegated(cmd) == "ring0_protected"


def test_a_percent_variable_is_resolved_only_at_run_time(monkeypatch):
    monkeypatch.setattr(adj, "_WINDOWS", True, raising=False)
    assert adj.ring0_reason("rd /s /q %USERPROFILE%") == "unverifiable_command"


def test_elsewhere_a_backslash_still_only_escapes(monkeypatch):
    monkeypatch.setattr(adj, "_WINDOWS", False, raising=False)
    assert adj.ring0_reason(r"rm -rf a\.ssh") is None
    assert adj.ring0_reason("date +%Y%m%d") is None


@on_windows
def test_the_parents_of_keys_and_config_are_seen(tmp_path):
    data = tmp_path / "data"
    (data / "config").mkdir(parents=True)
    for target in (Path.home(), adj._BODY_ROOT / "config", data, data / "config" / "x.json"):
        assert adj.ring0_reason(f"rm -rf {target}", data_root=data) == "ring0_protected", target


@on_windows
def test_an_ordinary_windows_path_is_still_verifiable(tmp_path):
    assert adj.ring0_reason(f"rm -rf {tmp_path / 'scratch.txt'}") is None
    assert adj.ring0_reason(f'del "{tmp_path / "two words.txt"}"') is None
