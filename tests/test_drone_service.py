"""Slice 3b: qualification, the mind's tool, /drone setup (docs/SPEC_drone.md)."""
import json
import subprocess
import sys
from pathlib import Path

import httpx
import pytest

from harness import commands as cm
from harness import drone_service as ds
from harness import drone_setup


def _direct_runner_factory(kind, home, ro_binds, forbidden):
    def run(argv, wd):
        r = subprocess.run(argv, cwd=wd, capture_output=True, text=True, timeout=60)
        return r.returncode, r.stdout + r.stderr
    return run


def _call(name, args, i=0):
    return {"id": f"c{i}", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


class Provider:
    """A fake OpenAI-compatible provider: models list, the add probe, and a scripted trial."""

    def __init__(self, models=("m1",), status=200, probe_ok=True):
        self.models, self.status, self.probe_ok = list(models), status, probe_ok
        self.requests = []

    def __call__(self, request):
        self.requests.append(request)
        if self.status != 200:
            return httpx.Response(self.status, json={"error": {"message": "nope"}})
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": m} for m in self.models]})
        body = json.loads(request.content)
        names = [t["function"]["name"] for t in body.get("tools", [])]
        if names == ["add"]:
            args = {"a": 2, "b": 3} if self.probe_ok else {"a": "two"}
            msg = {"role": "assistant", "content": "", "tool_calls": [_call("add", args)]}
        else:
            seen = json.dumps(body["messages"])
            if "replaced in" in seen:
                msg = {"role": "assistant", "content": "", "tool_calls": [_call("finish", {"summary": "sign fixed"})]}
            else:
                msg = {"role": "assistant", "content": "", "tool_calls": [
                    _call("replace_in_file", {"path": "calc.py", "old": "a - b", "new": "a + b"})]}
        return httpx.Response(200, json={"choices": [{"message": msg}], "usage": {"prompt_tokens": 10, "completion_tokens": 2}})


def shim_runtime(data):
    """ONE PYTHON (SPEC_drone_job_env §1): drone jobs refuse without Aedelgard's runtime, so
    the fixtures install a checked 'runtime' whose python3 execs the test interpreter."""
    import hashlib, io, tarfile
    from harness import runtime as rt
    key = rt.platform_key()
    if rt.interpreter(data) or key is None:
        return
    script = f"#!/bin/sh\nexec {sys.executable} \"$@\"\n".encode()
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        info = tarfile.TarInfo("python/bin/python3"); info.size = len(script); info.mode = 0o755
        tf.addfile(info, io.BytesIO(script))
    blob = buf.getvalue()
    pins = {"version": "3.13.16+t", "platforms": {key: {"url": "https://x/y.tar.gz",
            "sha256": hashlib.sha256(blob).hexdigest(), "size": len(blob), "exe": "python/bin/python3"}}}
    rt.install(data, fetch=lambda u: blob, pins=pins, key=key)


@pytest.fixture()
def setup(tmp_path):
    def make(provider=None, sandbox=None, select=("openai", "m1"), key=True, runtime=True):
        provider = provider or Provider()
        data = tmp_path / "data"; data.mkdir(exist_ok=True)
        ds.configure(data, (lambda s: {"key": "K", "base_url": None}) if key else (lambda s: None),
                     platform="linux", home=str(tmp_path / "home"),
                     transport=httpx.MockTransport(provider),
                     sandbox_override=sandbox or {"available": True, "kind": "bwrap", "reason": "", "remedy": ""},
                     runner_factory=_direct_runner_factory)
        if select:
            drone_setup.QualificationStore(data / "drone_state.json").select(*select)
        if runtime and sys.platform != "win32":
            shim_runtime(data)
        return data, provider
    yield make
    ds.configure(None, lambda s: None)


def test_state_without_selection(setup):
    setup(select=None)
    st = ds.state()
    assert st["selected"] is None and st["qualified"] is False and st["sandbox"]["available"] is True


def test_qualify_happy_path_with_trial(setup):
    data, prov = setup()
    r = ds.qualify(trial=True)
    assert r["ok"] is True and r["trial"] == "pass", r
    assert ds.state()["qualified"] is True
    assert any(q.url.path.endswith("/models") for q in prov.requests)
    assert "K" not in (data / "drone_state.json").read_text()


def test_qualify_without_trial(setup):
    setup()
    r = ds.qualify(trial=False)
    assert r["ok"] is True and r["trial"] == "skipped"


@pytest.mark.parametrize("status", [401, 403])
def test_rejected_key(setup, status):
    setup(provider=Provider(status=status))
    r = ds.qualify(trial=False)
    assert r["ok"] is False and r["failed"] == "key_accepted"
    assert ds.state()["qualified"] is False


def test_model_not_listed(setup):
    setup(provider=Provider(models=("other",)))
    assert ds.qualify(trial=False)["failed"] == "model_listed"


def test_bad_tool_call(setup):
    setup(provider=Provider(probe_ok=False))
    assert ds.qualify(trial=False)["failed"] == "tool_calls"


def test_no_sandbox(setup):
    setup(sandbox={"available": False, "kind": None, "reason": "no_sandbox_windows", "remedy": "AppContainer pending"})
    r = ds.qualify(trial=False)
    assert r["failed"] == "sandbox_ready" and "AppContainer" in r["remedy"]


def test_no_selection_or_no_key(setup):
    setup(select=None)
    assert ds.qualify()["failed"] == "no_selection"
    setup(key=False)
    assert ds.qualify(trial=False)["failed"] == "key_present"


def test_anthropic_models_headers(setup):
    data, prov = setup(select=("anthropic", "m1"))
    ds.qualify(trial=False)
    req = next(q for q in prov.requests if q.url.path.endswith("/models"))
    assert req.headers.get("x-api-key") == "K" and req.headers.get("anthropic-version") == "2023-06-01"


def _names():
    from harness import tools
    return [t["name"] for t in tools.visible_tool_definitions()]


def test_tool_is_an_organ_only_when_qualified(setup):
    setup()
    assert "drone_dispatch" not in _names()
    ds.qualify(trial=False)
    assert "drone_dispatch" in _names()
    setup(sandbox={"available": False, "kind": None, "reason": "x", "remedy": "y"})
    assert "drone_dispatch" not in _names()


def _proj(tmp_path):
    p = tmp_path / "proj"; p.mkdir()
    (p / "calc.py").write_text("def add(a, b):\n    return a - b\n")
    (p / "check_calc.py").write_text("from calc import add\nassert add(2, 3) == 5\nprint('ok')\n")
    return p


def test_dispatch_refused_until_qualified(setup, tmp_path):
    setup()
    out = ds.dispatch({"path": str(_proj(tmp_path)), "task": "fix", "test_cmd": [sys.executable, "check_calc.py"],
                       "protected": ["check_calc.py"]})
    assert "qualif" in out.lower() and "verdict" not in out.lower()


def test_dispatch_happy_path(setup, tmp_path):
    data, _ = setup()
    ds.qualify(trial=False)
    proj = _proj(tmp_path)
    out = ds.dispatch({"path": str(proj), "task": "Make add add.", "test_cmd": [sys.executable, "check_calc.py"],
                       "protected": ["check_calc.py"]})
    assert "pass" in out and "calc.py" in out and "+    return a + b" in out
    assert "Nothing was applied" in out
    assert (proj / "calc.py").read_text() == "def add(a, b):\n    return a - b\n"     # untouched
    assert (data / "drone" / "ledger.jsonl").exists()


def test_dispatch_input_guards(setup, tmp_path):
    data, _ = setup()
    ds.qualify(trial=False)
    good = {"task": "x", "test_cmd": [sys.executable, "check_calc.py"], "protected": ["check_calc.py"]}
    for path in ("relative/p", str(tmp_path / "missing"), str(data), str(data / "drone"), str(tmp_path)):
        out = ds.dispatch({**good, "path": path})
        assert "verdict" not in out.lower(), path
    out = ds.dispatch({**good, "path": str(_proj(tmp_path)), "test_cmd": "python check.py"})
    assert "verdict" not in out.lower()


def test_dispatch_caps(setup, tmp_path, monkeypatch):
    setup()
    ds.qualify(trial=False)
    seen = {}
    from harness import drone_room
    real = drone_room.run_job

    def spy(job, *a, **k):
        seen.update(job)
        return real(job, *a, **k)
    monkeypatch.setattr(drone_room, "run_job", spy)
    ds.dispatch({"path": str(_proj(tmp_path)), "task": "x", "test_cmd": [sys.executable, "check_calc.py"],
                 "protected": ["check_calc.py"], "max_steps": 500, "max_usd": 99})
    assert seen["max_steps"] == 200 and seen["max_usd"] == 5.0


# ── /drone setup ───────────────────────────────────────────────────────────

class Ctx:
    def __init__(self, report, selected=("openai", "m1")):
        self.report, self.selected = report, selected
    def current_drone(self): return self.selected
    def drone_qualify(self): return self.report
    def drone_status(self): return {"configured": False, "source": None, "candidates": []}
    def held_providers(self): return ["openai"]
    def catalogue(self): return []
    def recommend(self, *a, **k): return []


def test_setup_command_reports_checks():
    ok = {"ok": True, "failed": None, "remedy": "", "trial": "pass",
          "checks": [{"name": "key_present", "status": "ok"}, {"name": "trial", "status": "ok"}]}
    r = cm.run("drone", "setup", Ctx(ok))
    assert r["kind"] == "text" and "✓ key_present" in r["text"] and "Qualified." in r["text"]
    bad = {"ok": False, "failed": "tool_calls", "remedy": "The model did not produce a well-formed tool call.",
           "trial": "not_run", "checks": [{"name": "key_present", "status": "ok"}, {"name": "tool_calls", "status": "fail"}]}
    r = cm.run("drone", "setup", Ctx(bad))
    assert "✗ tool_calls" in r["text"] and "Not qualified: The model did not" in r["text"]
    r = cm.run("drone", "setup", Ctx(ok, selected=None))
    assert "/drone" in r["text"] and "Qualified" not in r["text"]


def test_ro_binds_refuse_every_host_folder(setup, tmp_path):
    """ONE PYTHON: host venvs and conda envs are no longer admitted (SPEC_drone_job_env §1)."""
    setup()
    ds.qualify(trial=False)
    proj = _proj(tmp_path)
    base = {"path": str(proj), "task": "x", "test_cmd": [sys.executable, "check_calc.py"], "protected": ["check_calc.py"]}
    ssh = tmp_path / ".ssh"; ssh.mkdir(); (ssh / "id_ed25519").write_text("KEY")
    venv = tmp_path / "venv"; venv.mkdir(); (venv / "pyvenv.cfg").write_text("home = /usr/bin\n")
    conda = tmp_path / "conda"; (conda / "conda-meta").mkdir(parents=True)
    for bind in (ssh, venv, conda):
        out = ds.dispatch({**base, "ro_binds": [str(bind)]})
        assert out.startswith("Dispatch refused"), (bind, out)


def test_unpriced_cost_is_said_plainly(setup, tmp_path):
    setup()
    ds.qualify(trial=False)
    out = ds.dispatch({"path": str(_proj(tmp_path)), "task": "x", "test_cmd": [sys.executable, "check_calc.py"],
                       "protected": ["check_calc.py"]})
    assert "not priced" in out and "$0.00" not in out


def test_ro_binds_allow_only_the_bodys_own_browser_store(setup, tmp_path, monkeypatch):
    """A drone fixing a browser-tested page needs chromium, read-only. Only the
    exact folder named by PLAYWRIGHT_BROWSERS_PATH (preset by the body) is
    admitted; a look-alike folder or a sibling is still refused."""
    setup()
    ds.qualify(trial=False)
    proj = _proj(tmp_path)
    base = {"path": str(proj), "task": "x", "test_cmd": [sys.executable, "check_calc.py"], "protected": ["check_calc.py"]}
    store = tmp_path / "browsers"; (store / "chromium-1").mkdir(parents=True)
    other = tmp_path / "other-browsers"; (other / "chromium-1").mkdir(parents=True)
    monkeypatch.delenv("PLAYWRIGHT_BROWSERS_PATH", raising=False)
    assert "verdict" not in ds.dispatch({**base, "ro_binds": [str(store)]}).lower()
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(store))
    assert ds.dispatch({**base, "ro_binds": [str(store)]}).startswith("Drone verdict:")
    assert "verdict" not in ds.dispatch({**base, "ro_binds": [str(other)]}).lower()
    assert "verdict" not in ds.dispatch({**base, "ro_binds": [str(store / "chromium-1")]}).lower()
