"""Acceptance tests — THE BRIEF (docs/SPEC_drone_brief.md)."""
import hashlib
import json
import sys

import pytest

from harness import drone_brief as db
from harness import drone_room as dr
from harness import drone_service as ds

from tests.test_drone_room import _job, _script, _call, _pytest_runner
from tests.test_drone_service import setup, _proj  # noqa: F401  (fixture)

JID = "abcdef012345"


# ── compose ────────────────────────────────────────────────────────────────

def test_compose_orders_keys_and_splits_lists():
    out = db.compose({"notes": "n", "goal": "make add add",
                      "files": ["pkg/calc.py:1-3", "pkg/b.py"], "contract": "tests/test_calc.py"})
    assert out == ("goal=make add add\nfiles=pkg/calc.py:1-3\nfiles=pkg/b.py\n"
                   "contract=tests/test_calc.py\nnotes=n")


def test_compose_skips_empty_values():
    assert db.compose({"goal": "g", "avoid": "", "files": []}) == "goal=g"


@pytest.mark.parametrize("bad", [
    {},                                  # no goal
    {"goal": ""},
    {"goal": "g", "secret": "x"},        # unknown key
    {"goal": "two\nlines"},
    {"goal": "g", "files": ["a\rb"]},
    "goal=g",                            # not a dict
])
def test_compose_refuses(bad):
    with pytest.raises(ValueError):
        db.compose(bad)


def test_unknown_key_is_named():
    with pytest.raises(ValueError, match="secret"):
        db.compose({"goal": "g", "secret": "x"})


def test_never_included_is_exact():
    assert db.NEVER_INCLUDED == ("private memory (palace, diary, daily logs)",
                                 "soul and covenant", "keys and credentials")


# ── record / load ──────────────────────────────────────────────────────────

def test_record_keeps_the_exact_bytes_and_checksums(tmp_path):
    text = "goal=ö\nfiles=a.py"
    rec = db.record(tmp_path, JID, user_text=text, system_text="SYS",
                    tools=[{"b": 1, "a": 2}], sources=["task"], composed_at="2026-10-25T12:00:00+00:00")
    full = hashlib.sha256(text.encode("utf-8")).hexdigest()
    assert rec["text"] == text and rec["sha256"] == full and rec["sha256_short"] == full[:12]
    assert rec["fixed"]["system_sha256"] == hashlib.sha256(b"SYS").hexdigest()
    assert rec["fixed"]["tools_sha256"] == hashlib.sha256(b'[{"a":2,"b":1}]').hexdigest()
    assert rec["sources"] == ["task"] and rec["never_included"] == list(db.NEVER_INCLUDED)
    assert rec["job_id"] == JID and rec["composed_at"] == "2026-10-25T12:00:00+00:00"
    on_disk = json.loads((tmp_path / "jobs" / JID / "brief.json").read_text(encoding="utf-8"))
    assert on_disk == rec
    assert db.load(tmp_path, JID) == rec


def test_record_stamps_time_when_absent(tmp_path):
    rec = db.record(tmp_path, JID, user_text="x", system_text="s", tools=[], sources=[])
    assert rec["composed_at"][:2] == "20" and "T" in rec["composed_at"]


@pytest.mark.parametrize("bad", ["../../etc", "ABCDEF012345", "abc", "abcdef0123456", ""])
def test_load_refuses_bad_ids(tmp_path, bad):
    assert db.load(tmp_path, bad) is None


def test_load_missing_or_corrupt_is_none(tmp_path):
    assert db.load(tmp_path, JID) is None
    p = tmp_path / "jobs" / JID
    p.mkdir(parents=True)
    (p / "brief.json").write_text("{not json", encoding="utf-8")
    assert db.load(tmp_path, JID) is None


# ── run_job keeps what the drone saw ───────────────────────────────────────

def test_run_job_records_the_first_message_verbatim(tmp_path):
    chat = _script([_call("finish", {"summary": "x"})])
    dr.run_job(_job(tmp_path, id=JID), chat, _pytest_runner, tmp_path / "drone")
    rec = db.load(tmp_path / "drone", JID)
    assert rec is not None
    sent = chat.calls[0][1]["content"]
    assert rec["text"] == sent
    assert rec["sha256"] == hashlib.sha256(sent.encode("utf-8")).hexdigest()
    assert rec["sources"] == ["task", "protected", "test_cmd", "run_tests baseline"]
    assert rec["fixed"]["system_sha256"] == hashlib.sha256(dr._SYSTEM_PROMPT.encode("utf-8")).hexdigest()


def test_record_failure_never_breaks_a_job(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise OSError("disk full")
    monkeypatch.setattr(db, "record", boom)
    chat = _script([_call("finish", {"summary": "x"})])
    r = dr.run_job(_job(tmp_path, id=JID), chat, _pytest_runner, tmp_path / "drone")
    assert r["stop_reason"] == "finished"


# ── dispatch + the tool schema ─────────────────────────────────────────────

def test_tool_schema_offers_brief_and_task_is_optional():
    from harness import tools
    schema = tools._DRONE_TOOL_DEFINITION["input_schema"]
    assert schema["properties"]["brief"]["type"] == "object"
    assert schema["required"] == ["path", "test_cmd", "protected"]


def test_dispatch_with_brief_only(setup, tmp_path):
    data, provider = setup()
    ds.qualify(trial=False)
    proj = _proj(tmp_path)
    out = ds.dispatch({"path": str(proj), "brief": {"goal": "make add add", "files": ["calc.py"]},
                       "test_cmd": [sys.executable, "check_calc.py"], "protected": ["check_calc.py"]})
    assert "pass" in out
    seen = json.dumps([json.loads(r.content) for r in provider.requests if r.content])
    assert "goal=make add add" in seen and "files=calc.py" in seen


def test_dispatch_task_and_brief_combine(setup, tmp_path):
    data, provider = setup()
    ds.qualify(trial=False)
    proj = _proj(tmp_path)
    ds.dispatch({"path": str(proj), "task": "Fix it.", "brief": {"goal": "g"},
                 "test_cmd": [sys.executable, "check_calc.py"], "protected": ["check_calc.py"]})
    seen = json.dumps([json.loads(r.content) for r in provider.requests if r.content])
    assert json.dumps("Fix it.\n\ngoal=g")[1:-1] in seen


def test_dispatch_refuses_a_bad_brief(setup, tmp_path):
    data, provider = setup()
    ds.qualify(trial=False)
    proj = _proj(tmp_path)
    out = ds.dispatch({"path": str(proj), "brief": {"goal": "g", "secret": "k"},
                       "test_cmd": [sys.executable, "check_calc.py"], "protected": ["check_calc.py"]})
    assert out.startswith("Dispatch refused: brief")
    assert not (data / "drone" / "jobs").exists() or not any((data / "drone" / "jobs").iterdir())


def test_dispatch_still_needs_task_or_brief(setup, tmp_path):
    setup()
    ds.qualify(trial=False)
    out = ds.dispatch({"path": str(_proj(tmp_path)), "test_cmd": [sys.executable, "check_calc.py"],
                       "protected": ["check_calc.py"]})
    assert "non-empty task" in out


def test_service_brief_reads_from_the_data_root(setup, tmp_path):
    data, _ = setup()
    assert ds.brief(JID) is None
    db.record(data / "drone", JID, user_text="t", system_text="s", tools=[], sources=[])
    assert ds.brief(JID)["text"] == "t"


# ── Tower route ────────────────────────────────────────────────────────────

def test_tower_route(setup, tmp_path):
    from tower.app import create_tower
    # The Tower configures the drone service itself; point it at the test data
    # root AFTER the app exists, so the fixture's root is the one read.
    client = create_tower(agent=None, scheduler=None).test_client()
    data, _ = setup()
    db.record(data / "drone", JID, user_text="t", system_text="s", tools=[], sources=[])
    r = client.get(f"/api/drone/brief/{JID}")
    assert r.status_code == 200 and r.get_json()["text"] == "t"
    assert client.get("/api/drone/brief/ffffffffffff").status_code == 404
    assert client.get("/api/drone/brief/..%2F..%2Fetc").status_code == 404
