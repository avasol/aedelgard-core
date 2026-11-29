"""Acceptance tests for Two Venues for Worker Drones (docs/SPEC_drone_two_venues.md):
  - Venue 1: Mission & Plan Convoy Builders (`drone_dispatch` + `mission_nudge`)
  - Venue 2: Direct Sync Footwork (`drone_footwork` / `run_footwork` / `footwork`)
"""
from __future__ import annotations

import hashlib
import io
import json
import subprocess
import sys
import tarfile
from pathlib import Path

import httpx
import pytest

from harness import constitution
from harness import drone_room as dr
from harness import drone_service as ds
from harness import drone_setup
from harness import runtime as rt
from harness import tools


def _call(name: str, args: dict, i: int = 0) -> dict:
    return {
        "id": f"call_{i}",
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(args)},
    }


def _shim_runtime(data: Path) -> None:
    key = rt.platform_key()
    if rt.interpreter(data) or key is None:
        return
    script = f"#!/bin/sh\nexec {sys.executable} \"$@\"\n".encode()
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        info = tarfile.TarInfo("python/bin/python3")
        info.size = len(script)
        info.mode = 0o755
        tf.addfile(info, io.BytesIO(script))
    blob = buf.getvalue()
    pins = {
        "version": "3.13.16+t",
        "platforms": {
            key: {
                "url": "https://x/y.tar.gz",
                "sha256": hashlib.sha256(blob).hexdigest(),
                "size": len(blob),
                "exe": "python/bin/python3",
            }
        },
    }
    rt.install(data, fetch=lambda u: blob, pins=pins, key=key)


def _sample_project(tmp_path: Path) -> Path:
    src = tmp_path / "sample_repo"
    (src / "pkg").mkdir(parents=True)
    (src / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (src / "pkg" / "engine.py").write_text(
        "def compute_score(x: int) -> int:\n"
        "    return x * 2\n",
        encoding="utf-8",
    )
    (src / "pkg" / "router.py").write_text(
        "from pkg.engine import compute_score\n\n"
        "def route(val: int) -> int:\n"
        "    return compute_score(val) + 1\n",
        encoding="utf-8",
    )
    (src / ".env").write_text("TOP_SECRET_KEY=never_copy_me\n", encoding="utf-8")
    return src


class FootworkProvider:
    """Fake OpenAI-compatible provider that performs read-only footwork."""

    def __init__(self, models=("m1",)):
        self.models = list(models)
        self.requests = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": m} for m in self.models]})
        body = json.loads(request.content)
        tool_names = [t["function"]["name"] for t in body.get("tools", [])]
        if tool_names == ["add"]:
            msg = {"role": "assistant", "content": "", "tool_calls": [_call("add", {"a": 2, "b": 3})]}
            return httpx.Response(
                200,
                json={"choices": [{"message": msg}], "usage": {"prompt_tokens": 10, "completion_tokens": 5}},
            )

        messages = body.get("messages", [])
        tool_results = [m for m in messages if m.get("role") == "tool"]
        if len(tool_results) == 0:
            msg = {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    _call("grep", {"pattern": "compute_score", "path": "."}, 1),
                    _call("read_file", {"path": "pkg/router.py"}, 2),
                ],
            }
        else:
            msg = {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    _call(
                        "finish",
                        {
                            "report": "compute_score is defined in pkg/engine.py and called in pkg/router.py:4.",
                            "findings": [
                                "pkg/engine.py:1 defines compute_score(x: int) -> int",
                                "pkg/router.py:4 calls compute_score(val) + 1",
                            ],
                        },
                        3,
                    )
                ],
            }
        return httpx.Response(
            200,
            json={"choices": [{"message": msg}], "usage": {"prompt_tokens": 100, "completion_tokens": 40}},
        )


@pytest.fixture
def configured_footwork_drone(tmp_path):
    provider = FootworkProvider()
    transport = httpx.MockTransport(provider)
    data_root = tmp_path / "data_root"
    data_root.mkdir()

    def direct_runner(kind, home, ro_binds, forbidden):
        def run(argv, wd):
            r = subprocess.run(argv, cwd=wd, capture_output=True, text=True, timeout=30)
            return r.returncode, r.stdout + r.stderr

        return run

    ds.configure(
        data_root,
        lambda s: {"key": "sk-test", "base_url": None},
        platform="linux",
        home=str(tmp_path / "home"),
        transport=transport,
        sandbox_override={"available": True, "kind": "bwrap", "reason": "", "remedy": ""},
        runner_factory=direct_runner,
        catalogue_row=lambda src, mdl: {"input_per_m": 0.20, "output_per_m": 0.60},
    )
    store = drone_setup.QualificationStore(data_root / "drone_state.json")
    store.select("openai", "m1")
    if sys.platform != "win32":
        _shim_runtime(data_root)
    q = ds.qualify(trial=False)
    assert q["ok"] is True, q
    yield data_root, provider
    ds.configure(None, lambda s: None)


def test_constitution_workshop_names_both_venues_and_inspires_parallel_convoys():
    w = constitution.WORKSHOP
    assert "TWO VENUES" in w
    assert "drone_dispatch" in w
    assert "drone_footwork" in w
    assert "convoy" in w.lower()
    assert "parallel" in w.lower()


def test_footwork_tools_are_strictly_read_only():
    names = [t["function"]["name"] for t in dr.FOOTWORK_TOOLS]
    assert names == ["list_dir", "read_file", "grep", "finish"]
    for mutating in ("write_file", "replace_in_file", "run_tests"):
        assert mutating not in names


def test_run_footwork_executes_sync_recon_strips_secrets_and_prunes_workspace(tmp_path):
    src = _sample_project(tmp_path)
    home_dir = tmp_path / "drone_home"
    seen_tools = []

    def fake_chat(messages, tool_defs):
        seen_tools.append([t["function"]["name"] for t in tool_defs])
        tool_msgs = [m for m in messages if m.get("role") == "tool"]
        if not tool_msgs:
            return {
                "message": {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        _call("list_dir", {"path": "."}, 1),
                        _call("read_file", {"path": "pkg/engine.py"}, 2),
                        _call("grep", {"pattern": "compute_score", "path": "pkg"}, 3),
                    ],
                },
                "usage": {"prompt_tokens": 120, "completion_tokens": 30},
            }
        # Verify `.env` was stripped from workspace
        listing_out = tool_msgs[0]["content"]
        assert ".env" not in listing_out
        return {
            "message": {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    _call(
                        "finish",
                        {
                            "report": "Engine score calculation located in pkg/engine.py.",
                            "findings": ["compute_score doubles its integer input"],
                        },
                        4,
                    )
                ],
            },
            "usage": {"prompt_tokens": 150, "completion_tokens": 40},
        }

    job = {
        "id": "abcdef012345",
        "src": str(src),
        "question": "Where is compute_score defined and what does it do?",
        "files": ["pkg/engine.py", "pkg/router.py"],
        "max_steps": 10,
        "max_usd": 0.15,
        "model": "m1",
        "source": "openai",
    }
    res = dr.run_footwork(
        job,
        fake_chat,
        str(home_dir),
        price=lambda u: 0.001,
    )
    assert res["verdict"] == "ok"
    assert res["venue"] == "footwork"
    assert res["stop_reason"] == "finished"
    assert res["steps"] == 2
    assert "Engine score calculation located in pkg/engine.py." in res["report"]
    assert res["findings"] == ["compute_score doubles its integer input"]
    assert "pkg/engine.py" in res["files_examined"]
    assert res["work_pruned"] is True
    assert not (home_dir / "jobs" / "abcdef012345" / "work").exists()


def test_run_footwork_refuses_write_if_hallucinated_by_model(tmp_path):
    src = _sample_project(tmp_path)
    home_dir = tmp_path / "drone_home"

    def fake_chat(messages, tool_defs):
        tool_msgs = [m for m in messages if m.get("role") == "tool"]
        if not tool_msgs:
            return {
                "message": {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        _call("write_file", {"path": "pkg/engine.py", "content": "hacked"}, 1),
                    ],
                },
                "usage": {},
            }
        assert "REFUSED" in tool_msgs[0]["content"]
        return {
            "message": {
                "role": "assistant",
                "content": "",
                "tool_calls": [_call("finish", {"report": "read-only confirmed"}, 2)],
            },
            "usage": {},
        }

    job = {
        "id": "112233445566",
        "src": str(src),
        "question": "Try writing",
        "max_steps": 5,
        "max_usd": 0.10,
    }
    res = dr.run_footwork(job, fake_chat, str(home_dir))
    assert res["verdict"] == "ok"
    assert "return x * 2" in (src / "pkg" / "engine.py").read_text(encoding="utf-8")


def test_drone_footwork_tool_advertised_and_executes_synchronously(configured_footwork_drone, tmp_path):
    data_root, _provider = configured_footwork_drone
    src = _sample_project(tmp_path)

    vis = [t["name"] for t in tools.visible_tool_definitions()]
    assert "drone_dispatch" in vis
    assert "drone_footwork" in vis
    assert tools._tool_timeout("drone_footwork") == 300

    out = ds.footwork(
        {
            "path": str(src),
            "question": "Trace compute_score across pkg/",
            "files": ["pkg/router.py"],
            "max_steps": 8,
            "max_usd": 0.15,
        }
    )
    assert out.startswith("Drone footwork: ok")
    assert "compute_score is defined in pkg/engine.py and called in pkg/router.py:4." in out
    assert "pkg/router.py" in out
    assert "Findings:" in out

    # Refuses data_root overlap just like drone_dispatch
    refused = ds.footwork({"path": str(data_root), "question": "peek inside data_root"})
    assert "refused" in refused.lower() and "data root" in refused.lower()


def test_venue_1_mission_nudge_inspires_parallel_convoys_and_footwork(configured_footwork_drone):
    items = [
        {"text": "Audit existing call-sites across harness/ and tower/", "done": False, "note": None},
        {"text": "Write acceptance tests in tests/test_feature.py", "done": False, "note": None},
        {"text": "Implement feature in harness/feature_a.py and tower/feature_b.py", "done": False, "note": None},
    ]
    _, rendered = tools.apply_plan_op([], {"op": "set", "items": [i["text"] for i in items]})
    assert "drone_footwork" in rendered
    assert "drone_dispatch" in rendered
    assert "convoy" in rendered.lower()


def test_unconstricted_drone_sense_ceilings_and_preloaded_footwork_files(configured_footwork_drone, tmp_path):
    """Unconstricted Low-Impact Drone Law (2026-11-19):
    1. Low-impact drones (Nemotron/DeepSeek) must not be choked by tight step or
       spend limits:
       - Venue 1 (`drone_dispatch` / `drone_room.run_job`): default 100 steps /
         $2.00, ceiling 200 steps / $5.00.
       - Venue 2 (`drone_footwork` / `run_footwork`): default 40 steps / $1.00,
         ceiling 100 steps / $2.00.
       - Collective convoy sense limit: `ds.COLLECTIVE_CONVOY_SENSE_USD == 5.00`.
    2. When `files=[...]` hints are passed to `drone_footwork` / `run_footwork`,
       `run_footwork` must pre-load their contents (or directory listing) into
       the initial user prompt and record them in `files_examined` before step 1
       so the drone never wastes its turns calling `list_dir` just to find them.
    """
    from harness import drone_footwork as df

    assert ds.DEFAULT_MAX_USD == 2.00
    assert ds.MAX_USD_CEILING == 5.00
    assert ds.DEFAULT_MAX_STEPS == 100
    assert ds.MAX_STEPS_CEILING == 200
    assert ds.COLLECTIVE_CONVOY_SENSE_USD == 5.00

    assert df.DEFAULT_MAX_STEPS == 40
    assert df.MAX_STEPS_CAP == 100
    assert df.DEFAULT_MAX_USD == 1.00
    assert df.MAX_USD_CAP == 2.00

    data_root, _ = configured_footwork_drone
    src = _sample_project(tmp_path)
    home_dir = data_root / "drone"

    seen_initial_prompts = []

    def one_step_chat(messages, tool_defs):
        user_msgs = [m["content"] for m in messages if m.get("role") == "user"]
        seen_initial_prompts.append(user_msgs[0])
        return {
            "message": {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    _call(
                        "finish",
                        {
                            "report": "Answered in 1 step from pre-loaded file hints.",
                            "findings": ["pkg/router.py pre-loaded"],
                        },
                        1,
                    )
                ],
            },
            "usage": {"prompt_tokens": 20, "completion_tokens": 10},
        }

    res = dr.run_footwork(
        {
            "id": "fw_preload01",
            "src": str(src),
            "question": "What does route() return?",
            "files": ["pkg/router.py"],
        },
        chat=one_step_chat,
        home_dir=str(home_dir),
    )
    assert res["verdict"] == "ok"
    assert res["steps"] == 1
    assert "pkg/router.py" in res["files_examined"]
    assert seen_initial_prompts, "chat was not called"
    assert "def route(val: int)" in seen_initial_prompts[0], seen_initial_prompts[0]
