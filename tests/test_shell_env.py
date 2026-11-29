"""THE BLIND SHELL — the mind's shell never inherits the keys the body holds.
Planner-written, protected.

Field report 2026-10-12: inside a body, `env` from run_shell listed
AEDELGARD_KEY_DISCORD, ANTHROPIC_API_KEY, OPENAI_API_KEY and
AEDELGARD_KEY_ELEVENLABS. The keyring is brain-blind by design (a key must never
transit the brain); a shell the brain drives is the brain's hand. Output
redaction is a second veil, not the first. Ordinary variables (PATH, HOME, AWS
config the owner set up) pass through untouched.
"""
import asyncio
import sys

import pytest

from harness import tools

HELD = {
    "AEDELGARD_KEY_DISCORD": "d" * 60,
    "AEDELGARD_KEY_ELEVENLABS": "e" * 40,
    "AEDELGARD_KEY_SOME_EXT": "s" * 20,
    "ANTHROPIC_API_KEY": "sk-ant-" + "a" * 40,
    "OPENAI_API_KEY": "sk-" + "o" * 40,
    "GEMINI_API_KEY": "g" * 39,
    "MISTRAL_API_KEY": "m" * 32,
    "BERGET_API_KEY": "b" * 32,
    "NEBIUS_API_KEY": "n" * 32,
    "ELEVENLABS_API_KEY": "e" * 40,
    "FIRECRAWL_API_KEY": "f" * 30,
    "TAVILY_API_KEY": "t" * 30,
    "AEDELGARD_AEDK": "aedk_" + "x" * 40,
    "DISCORD_BOT_TOKEN": "d" * 60,
    "EDGE_TOKEN": "k" * 43,
}
KEPT = {
    "PATH": "/usr/bin:/bin",
    "HOME": "/home/someone",
    "LANG": "C.UTF-8",
    "AWS_REGION": "eu-north-1",
    "AEDELGARD_DOTENV": "/data/.env",
    "AEDELGARD_MEMORY_DIR": "/data/memory",
    "PLAYWRIGHT_BROWSERS_PATH": "/data/browsers",
    "AGENT_MODEL": "some-model",
}


def test_held_keys_are_removed_and_the_rest_kept():
    env = tools.shell_env({**HELD, **KEPT})
    for name in HELD:
        assert name not in env, name
    for name, value in KEPT.items():
        assert env.get(name) == value, name


def test_any_api_key_name_is_removed():
    env = tools.shell_env({"SOMEVENDOR_API_KEY": "x" * 20, "PATH": "/bin"})
    assert "SOMEVENDOR_API_KEY" not in env and env["PATH"] == "/bin"


def test_the_input_mapping_is_not_mutated():
    src = {**HELD, **KEPT}
    tools.shell_env(src)
    assert src == {**HELD, **KEPT}


@pytest.mark.skipif(sys.platform == "win32", reason="posix shell syntax")
def test_run_shell_cannot_read_a_held_key(monkeypatch, tmp_path):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-" + "q" * 40)
    monkeypatch.setenv("AEDELGARD_KEY_DISCORD", "z" * 60)
    monkeypatch.setenv("SHELL_ENV_PROBE", "visible")
    out = asyncio.run(tools._run_shell(
        'echo "a=${ANTHROPIC_API_KEY:-none} d=${AEDELGARD_KEY_DISCORD:-none} p=$SHELL_ENV_PROBE"',
        str(tmp_path)))
    assert "a=none" in out
    assert "d=none" in out
    assert "p=visible" in out
