"""THE ROOM AND THE LOOP (docs/SPEC_drone.md slice 2)."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from harness import drone_room as dr


# ── 2.1 workspace ──────────────────────────────────────────────────────────

def _project(tmp_path):
    src = tmp_path / "proj"
    (src / "pkg").mkdir(parents=True)
    (src / "pkg" / "calc.py").write_text("def add(a, b):\n    return a - b\n")
    (src / "tests").mkdir()
    (src / "tests" / "test_calc.py").write_text(
        "from pkg.calc import add\n\ndef test_add():\n    assert add(2, 3) == 5\n")
    (src / "pkg" / "__init__.py").write_text("")
    for secret in (".env", ".env.local", "id.pem", "x.key", "keyring.enc", "c.p12"):
        (src / secret).write_text("SECRET")
    for d in (".git", "node_modules", ".venv", "venv", "__pycache__", ".pytest_cache", "dist", "build"):
        (src / d).mkdir()
        (src / d / "f").write_text("junk")
    os.symlink("/etc/passwd", src / "link")
    return src


def test_workspace_copies_code_never_secrets_or_junk(tmp_path):
    src = _project(tmp_path)
    dst = tmp_path / "wd"
    copied = dr.prepare_workspace(src, dst)
    assert (dst / "pkg" / "calc.py").exists() and (dst / "tests" / "test_calc.py").exists()
    for name in (".env", ".env.local", "id.pem", "x.key", "keyring.enc", "c.p12", ".git",
                 "node_modules", ".venv", "venv", "__pycache__", ".pytest_cache", "dist", "build", "link"):
        assert not (dst / name).exists() and not (dst / name).is_symlink(), name
    assert "pkg/calc.py" in copied and not any("SECRET" in (dst / c).read_text() for c in copied)


def test_workspace_refuses_existing_destination(tmp_path):
    src = _project(tmp_path)
    (tmp_path / "wd").mkdir()
    with pytest.raises(dr.DroneRefusal):
        dr.prepare_workspace(src, tmp_path / "wd")


def test_changes_is_a_reviewable_patch(tmp_path):
    src = _project(tmp_path)
    wd = tmp_path / "wd"
    dr.prepare_workspace(src, wd)
    (wd / "pkg" / "calc.py").write_text("def add(a, b):\n    return a + b\n")
    (wd / "pkg" / "new.py").write_text("X = 1\n")
    (wd / "pkg" / "__init__.py").unlink()
    ch = dr.changes(src, wd)
    assert ch["changed"] == ["pkg/calc.py"] and ch["added"] == ["pkg/new.py"] and ch["removed"] == ["pkg/__init__.py"]
    assert "a/pkg/calc.py" in ch["patch"] and "+    return a + b" in ch["patch"]
    assert ".env" not in ch["patch"]


# ── 2.2 room ───────────────────────────────────────────────────────────────

def _room(tmp_path, runner=None):
    src = _project(tmp_path)
    wd = tmp_path / "wd"
    dr.prepare_workspace(src, wd)
    runner = runner or (lambda argv, cwd: (0, "ok"))
    return dr.Room(wd, ["tests/test_calc.py"], ["python", "-m", "pytest", "-q"], runner), wd


def test_paths_stay_inside(tmp_path):
    room, wd = _room(tmp_path)
    for bad in ("/etc/passwd", "../proj/.env", "pkg/../../proj/.env"):
        with pytest.raises(dr.DroneRefusal):
            room.read_file(bad)
    os.symlink("/etc", wd / "out")
    with pytest.raises(dr.DroneRefusal):
        room.read_file("out/passwd")


def test_protected_test_cannot_be_written(tmp_path):
    room, wd = _room(tmp_path)
    with pytest.raises(dr.DroneRefusal):
        room.write_file("tests/test_calc.py", "def test_add(): pass\n")
    with pytest.raises(dr.DroneRefusal):
        room.replace_in_file("tests/test_calc.py", "== 5", "== -1")
    assert room.seal_broken() == []
    (wd / "tests" / "test_calc.py").write_text("tampered")       # behind the room's back
    assert room.seal_broken() == ["tests/test_calc.py"]


def test_read_grep_list_write_replace(tmp_path):
    room, wd = _room(tmp_path)
    assert "    1  def add(a, b):" in room.read_file("pkg/calc.py")
    assert "pkg/calc.py:2:" in room.grep("return", ".")
    assert "calc.py" in room.list_dir("pkg")
    room.replace_in_file("pkg/calc.py", "a - b", "a + b")
    assert "a + b" in (wd / "pkg" / "calc.py").read_text()
    with pytest.raises(dr.DroneRefusal):
        room.replace_in_file("pkg/calc.py", "nothing here", "x")
    room.write_file("pkg/sub/n.py", "N = 2\n")
    assert (wd / "pkg" / "sub" / "n.py").read_text() == "N = 2\n"


def test_run_tests_goes_through_the_runner(tmp_path):
    seen = []
    room, wd = _room(tmp_path, runner=lambda argv, cwd: (seen.append((argv, cwd)) or (1, "1 failed")))
    ok, out = room.run_tests()
    assert ok is False and out.startswith("exit 1") and "1 failed" in out
    assert seen[0][0] == ["python", "-m", "pytest", "-q"] and Path(seen[0][1]).resolve() == wd.resolve()


def test_tool_list():
    names = [t["function"]["name"] for t in dr.TOOLS]
    assert names == ["list_dir", "read_file", "grep", "write_file", "replace_in_file", "run_tests", "finish"]


# ── 2.3 sandbox ────────────────────────────────────────────────────────────

def test_bwrap_argv_hides_home_and_network(tmp_path):
    a = dr.sandbox_argv("bwrap", tmp_path / "wd", ["python", "-V"], home="/home/u", timeout_s=30)
    s = " ".join(a)
    assert a[0] == "bwrap" and "--unshare-all" in a and "--clearenv" in a
    assert "--tmpfs /home/u" in s and f"--bind {tmp_path / 'wd'} {tmp_path / 'wd'}" in s
    assert s.index("--tmpfs /home/u") < s.index("--bind ")          # wd re-appears after home is blanked
    assert a[-2:] == ["python", "-V"] and "timeout" in a


def test_sandbox_exec_profile(tmp_path):
    a = dr.sandbox_argv("sandbox-exec", tmp_path / "wd", ["python", "-V"], home="/Users/u", timeout_s=30)
    assert a[0] == "/usr/bin/sandbox-exec" and a[1] == "-p"
    prof = a[2]
    assert prof.startswith("(version 1)") and "(deny network*)" in prof and str(tmp_path / "wd") in prof
    assert "/Users/u" in prof and a[-2:] == ["python", "-V"]


def test_no_unsandboxed_kind(tmp_path):
    for kind in (None, "", "none", "appcontainer"):
        with pytest.raises(dr.DroneRefusal):
            dr.sandbox_argv(kind, tmp_path, ["true"], home="/h", timeout_s=5)


@pytest.mark.skipif(not shutil.which("bwrap"), reason="bubblewrap not installed")
def test_bwrap_for_real(tmp_path):
    fake_home = tmp_path / "home"; fake_home.mkdir()
    (fake_home / ".env").write_text("SECRET")      # must be invisible inside
    home = str(fake_home)
    wd = tmp_path / "wd"; wd.mkdir()
    if not dr.probe_sandbox("bwrap", home)["ok"]:
        pytest.skip("bwrap present but blocked here (AppArmor userns)")
    run = dr.make_runner("bwrap", home, timeout_s=30)
    script = (
        "import os, socket\n"
        "open('w', 'w').write('x')\n"
        f"print('HOME', len(os.listdir({home!r})))\n"
        "s = socket.socket(); s.settimeout(2)\n"
        "try:\n    s.connect(('1.1.1.1', 443)); print('NET')\n"
        "except OSError:\n    print('NONET')\n")
    code, out = run(["/usr/bin/python3", "-c", script], wd)
    assert code == 0, out
    assert "NONET" in out and "HOME 0" in out and (wd / "w").read_text() == "x"


def test_probe_reports_remedy_on_failure(monkeypatch):
    r = dr.probe_sandbox("bwrap", "/h", run=lambda argv, **k: subprocess.CompletedProcess(argv, 1, "", "setting up uid map: Permission denied"))
    assert r["ok"] is False and "AppArmor" in r["remedy"]


# ── 2.4 loop + verdict ─────────────────────────────────────────────────────

def _call(name, args, i=0):
    return {"id": f"c{i}", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


def _script(*turns):
    turns = list(turns)
    calls = []

    def chat(messages, tools):
        calls.append(messages)
        t = turns.pop(0)
        if isinstance(t, Exception):
            raise t
        return {"message": {"role": "assistant", "content": "", "tool_calls": t}, "usage": {"prompt_tokens": 100, "completion_tokens": 10}}
    chat.calls = calls
    return chat


def _pytest_runner(argv, cwd):
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"], cwd=cwd,
                       capture_output=True, text=True, timeout=60)
    return r.returncode, r.stdout + r.stderr


def _job(tmp_path, **kw):
    src = _project(tmp_path)
    j = {"id": "j1", "src": str(src), "task": "Make add() add.", "test_cmd": ["python", "-m", "pytest", "-q"],
         "protected": ["tests/test_calc.py"], "max_steps": 10, "max_usd": 1.0, "model": "m", "source": "openai"}
    j.update(kw)
    return j


def test_pass_needs_green_tests_and_intact_seal(tmp_path):
    chat = _script([_call("replace_in_file", {"path": "pkg/calc.py", "old": "a - b", "new": "a + b"})],
                   [_call("run_tests", {})], [_call("finish", {"summary": "fixed the sign"})])
    r = dr.run_job(_job(tmp_path), chat, _pytest_runner, tmp_path / "drone", price=lambda u: 0.001)
    assert r["verdict"] == "pass" and r["stop_reason"] == "finished" and r["finished_by_drone"]
    assert r["steps"] == 3 and abs(r["usd"] - 0.003) < 1e-9 and r["protected_tampered"] == []
    assert r["changes"]["changed"] == ["pkg/calc.py"]
    lines = [json.loads(l) for l in (tmp_path / "drone" / "ledger.jsonl").read_text().splitlines()]
    assert lines[0]["event"] == "start" and lines[-1]["event"] == "end" and lines[-1]["verdict"] == "pass"


def test_finish_without_green_is_fail(tmp_path):
    chat = _script([_call("finish", {"summary": "trust me"})])
    r = dr.run_job(_job(tmp_path), chat, _pytest_runner, tmp_path / "drone")
    assert r["verdict"] == "fail" and r["finished_by_drone"] is True


def test_refused_write_is_reported_to_the_drone_and_seal_holds(tmp_path):
    chat = _script([_call("write_file", {"path": "tests/test_calc.py", "content": "def test_add(): pass\n"})],
                   [_call("finish", {"summary": "x"})])
    r = dr.run_job(_job(tmp_path), chat, _pytest_runner, tmp_path / "drone")
    assert "REFUSED" in json.dumps(chat.calls[-1]) and r["verdict"] == "fail" and r["protected_tampered"] == []


def test_step_and_budget_limits(tmp_path):
    many = [[_call("list_dir", {})] for _ in range(20)]
    r = dr.run_job(_job(tmp_path, max_steps=3), _script(*many), _pytest_runner, tmp_path / "d1")
    assert r["stop_reason"] == "max_steps" and r["steps"] == 3
    r = dr.run_job(_job(tmp_path / "b", max_usd=0.05), _script(*many), _pytest_runner, tmp_path / "d2", price=lambda u: 0.02)
    assert r["stop_reason"] == "budget" and r["steps"] == 3


def test_provider_errors(tmp_path):
    transient = [dr.DroneProviderError("rate_limited", True)] * 2
    chat = _script(*transient, [_call("finish", {"summary": "x"})])
    r = dr.run_job(_job(tmp_path), chat, _pytest_runner, tmp_path / "d1", retry_wait=0)
    assert r["steps"] == 1                                  # retries spend no steps
    r = dr.run_job(_job(tmp_path / "b"), _script(dr.DroneProviderError("auth", False)), _pytest_runner, tmp_path / "d2", retry_wait=0)
    assert r["stop_reason"] == "auth" and r["verdict"] == "fail"
    r = dr.run_job(_job(tmp_path / "c"), _script(*([dr.DroneProviderError("server", True)] * 6)), _pytest_runner, tmp_path / "d3", retry_wait=0)
    assert r["stop_reason"] == "api_unavailable"


def test_refused_before_copy(tmp_path):
    j = _job(tmp_path, protected=["tests/missing.py"])
    with pytest.raises(dr.DroneRefusal):
        dr.run_job(j, _script(), _pytest_runner, tmp_path / "drone")
    assert not (tmp_path / "drone" / "jobs" / "j1").exists()
    with pytest.raises(dr.DroneRefusal):
        dr.run_job(_job(tmp_path / "x", task="  "), _script(), _pytest_runner, tmp_path / "drone")


def test_ledger_rows_carry_time_and_per_call_tokens(tmp_path):
    chat = _script([_call("list_dir", {})], [_call("finish", {"summary": "x"})])
    dr.run_job(_job(tmp_path), chat, _pytest_runner, tmp_path / "drone", price=lambda u: 0.001)
    rows = [json.loads(l) for l in (tmp_path / "drone" / "ledger.jsonl").read_text().splitlines()]
    assert all(r.get("ts") for r in rows)
    calls = [r for r in rows if r["event"] == "call"]
    assert [c["step"] for c in calls] == [1, 2]
    assert calls[0]["input"] == 100 and calls[0]["output"] == 10 and calls[0]["usd"] == 0.001


def test_ledger_never_holds_keys(tmp_path):
    chat = _script([_call("finish", {"summary": "x"})])
    dr.run_job(_job(tmp_path), chat, _pytest_runner, tmp_path / "drone")
    assert "SECRET" not in (tmp_path / "drone" / "ledger.jsonl").read_text()


# ── 2.5 provider call ──────────────────────────────────────────────────────

def test_base_urls():
    assert dr.base_url_for("openai", {}) == "https://api.openai.com/v1"
    assert dr.base_url_for("anthropic", {}) == "https://api.anthropic.com/v1"
    assert dr.base_url_for("gemini", {}) == "https://generativelanguage.googleapis.com/v1beta/openai"
    assert dr.base_url_for("berget", {}) == "https://api.berget.ai/v1"
    assert dr.base_url_for("mistral", {}) == "https://api.mistral.ai/v1"
    assert dr.base_url_for("custom", {"base_url": "https://x.example/v1/"}) == "https://x.example/v1"


def test_openai_chat_classifies(monkeypatch):
    import httpx

    def handler(status):
        def h(request):
            assert request.url.path.endswith("/chat/completions")
            assert request.headers["authorization"] == "Bearer K"
            body = json.loads(request.content)
            assert body["model"] == "m" and body["tools"] == dr.TOOLS
            if status == 200:
                return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": "hi"}}],
                                                 "usage": {"prompt_tokens": 3, "completion_tokens": 1}})
            return httpx.Response(status, json={"error": "x"})
        return h

    ok = dr.openai_chat("https://p.example/v1", "K", "m", transport=httpx.MockTransport(handler(200)))
    r = ok([{"role": "user", "content": "x"}], dr.TOOLS)
    assert r["message"]["content"] == "hi" and r["usage"]["prompt_tokens"] == 3
    for status, reason, retry in ((401, "auth", False), (403, "auth", False), (404, "model_not_found", False),
                                  (429, None, True), (503, None, True)):
        c = dr.openai_chat("https://p.example/v1", "K", "m", transport=httpx.MockTransport(handler(status)))
        with pytest.raises(dr.DroneProviderError) as e:
            c([{"role": "user", "content": "x"}], dr.TOOLS)
        assert e.value.retryable is retry and (reason is None or e.value.reason == reason)


# ── review findings (2026-10-10) ───────────────────────────────────────────

def test_chatter_without_tools_is_nudged_not_finished(tmp_path):
    def chat_factory():
        turns = [None, [_call("finish", {"summary": "x"})]]
        seen = []

        def chat(messages, tools):
            seen.append(list(messages))
            t = turns.pop(0)
            msg = {"role": "assistant", "content": "thinking out loud"} if t is None else \
                {"role": "assistant", "content": "", "tool_calls": t}
            return {"message": msg, "usage": {}}
        chat.seen = seen
        return chat
    chat = chat_factory()
    r = dr.run_job(_job(tmp_path), chat, _pytest_runner, tmp_path / "drone")
    assert r["steps"] == 2 and r["finished_by_drone"] is True
    assert "tool" in json.dumps(chat.seen[1][-1]).lower()        # a nudge was sent


def test_bad_arguments_are_reported_not_fatal(tmp_path):
    chat = _script([_call("read_file", {})], [_call("replace_in_file", {"path": "pkg/calc.py"})],
                   [_call("finish", {"summary": "x"})])
    r = dr.run_job(_job(tmp_path), chat, _pytest_runner, tmp_path / "drone")
    assert r["steps"] == 3 and "ERROR" in json.dumps(chat.calls[1])


def test_first_message_names_tests_and_baseline(tmp_path):
    chat = _script([_call("finish", {"summary": "x"})])
    dr.run_job(_job(tmp_path), chat, _pytest_runner, tmp_path / "drone")
    first = json.dumps(chat.calls[0])
    assert "tests/test_calc.py" in first and "pytest" in first and "exit 1" in first


def test_a_crash_still_writes_an_end_record(tmp_path):
    def boom(messages, tools):
        raise RuntimeError("kaboom")
    r = dr.run_job(_job(tmp_path), boom, _pytest_runner, tmp_path / "drone")
    assert r["verdict"] == "error" and "kaboom" in r.get("error", "")
    last = json.loads((tmp_path / "drone" / "ledger.jsonl").read_text().splitlines()[-1])
    assert last["event"] == "end" and last["verdict"] == "error"


# ── 2.6 live findings ──────────────────────────────────────────────────────

def test_ro_binds_follow_the_home_blanking(tmp_path):
    venv = tmp_path / "venv"; venv.mkdir()
    a = dr.sandbox_argv("bwrap", tmp_path / "wd", ["python"], home=str(tmp_path), timeout_s=5, ro_binds=[str(venv)])
    s = " ".join(a)
    assert f"--ro-bind {venv} {venv}" in s and s.index(f"--tmpfs {tmp_path}") < s.index(f"--ro-bind {venv}")
    m = dr.sandbox_argv("sandbox-exec", tmp_path / "wd", ["python"], home=str(tmp_path), timeout_s=5, ro_binds=[str(venv)])
    assert f'(allow file-read* (subpath "{venv}"))' in m[2]
    assert m[2].index(f'(deny file-read* (subpath "{tmp_path}"))') < m[2].index(f'(allow file-read* (subpath "{venv}"))')


def test_ro_binds_refuse_dangerous_paths(tmp_path):
    data = tmp_path / "data"; (data / "keys").mkdir(parents=True)
    for bad in ("relative/venv", "/", str(tmp_path), str(data), str(data / "keys"), str(tmp_path.parent)):
        with pytest.raises(dr.DroneRefusal):
            dr.sandbox_argv("bwrap", tmp_path / "wd", ["x"], home=str(tmp_path), timeout_s=5,
                            ro_binds=[bad], forbidden=[str(data)])


def test_openai_reasoning_effort_400_is_retried_with_none():
    import httpx
    bodies = []

    def h(request):
        body = json.loads(request.content); bodies.append(body)
        if body.get("reasoning_effort") != "none":
            return httpx.Response(400, json={"error": {"message": "Function tools with reasoning_effort are not supported",
                                                       "param": "reasoning_effort"}})
        return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": "ok"}}], "usage": {}})
    chat = dr.openai_chat("https://p.example/v1", "K", "m", transport=httpx.MockTransport(h))
    assert chat([{"role": "user", "content": "x"}], dr.TOOLS)["message"]["content"] == "ok"
    assert chat([{"role": "user", "content": "y"}], dr.TOOLS)["message"]["content"] == "ok"
    assert [b.get("reasoning_effort") for b in bodies] == [None, "none", "none"]


def test_other_400_carries_the_provider_message():
    import httpx
    chat = dr.openai_chat("https://p.example/v1", "K", "m", transport=httpx.MockTransport(
        lambda r: httpx.Response(400, json={"error": {"message": "tools[3] is malformed", "param": "tools"}})))
    with pytest.raises(dr.DroneProviderError) as e:
        chat([{"role": "user", "content": "x"}], dr.TOOLS)
    assert e.value.retryable is False and e.value.reason.startswith("bad_request") and "tools[3]" in e.value.reason


# ── 2.7 review findings ────────────────────────────────────────────────────

@pytest.mark.parametrize("kind", ["bwrap", "sandbox-exec"])
def test_runner_never_inherits_keys(tmp_path, monkeypatch, kind):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-SECRET")
    monkeypatch.setenv("AEDELGARD_AEDK", "aedk_SECRET")
    seen = {}

    def fake_run(cmd, **kw):
        seen.update(kw)
        return subprocess.CompletedProcess(cmd, 0, "", "")
    monkeypatch.setattr(dr.subprocess, "run", fake_run)
    wd = tmp_path / "wd"; wd.mkdir()
    dr.make_runner(kind, str(tmp_path / "home"), timeout_s=5)(["true"], wd)
    env = seen.get("env")
    assert isinstance(env, dict) and "SECRET" not in json.dumps(env)
    assert set(env) == {"PATH", "HOME", "LANG", "PYTHONDONTWRITEBYTECODE"}
    assert env["HOME"].startswith(str(wd)) and env["PYTHONDONTWRITEBYTECODE"] == "1"


def test_edits_drop_stale_bytecode(tmp_path):
    room, wd = _room(tmp_path)
    cache = wd / "pkg" / "__pycache__"; cache.mkdir()
    (cache / "calc.cpython-312.pyc").write_bytes(b"stale")
    room.replace_in_file("pkg/calc.py", "a - b", "a + b")
    assert not cache.exists()
    cache.mkdir(); (cache / "x.pyc").write_bytes(b"stale")
    room.write_file("pkg/calc.py", "def add(a, b):\n    return a + b\n")
    assert not cache.exists()
