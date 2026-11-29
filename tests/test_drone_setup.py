"""THE WORKER DRONE — slice 1: setup core (docs/SPEC_drone.md).

Pure functions; network and sandbox probes are injected, so these tests never touch the net.
"""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from harness import drone_setup as ds  # noqa: E402

SECRET = "sk-THIS-IS-A-SECRET-KEY-0123456789"


# ── sandbox policy: no sandbox, no dispatch ────────────────────────────────
def test_linux_with_bubblewrap_is_available():
    p = ds.sandbox_policy("linux", which=lambda n: "/usr/bin/bwrap" if n == "bwrap" else None)
    assert p["available"] is True and p["kind"] == "bwrap"


def test_linux_without_bubblewrap_names_the_remedy():
    p = ds.sandbox_policy("linux", which=lambda n: None)
    assert p["available"] is False and p["kind"] is None
    assert p["reason"] == "no_sandbox_linux" and "bubblewrap" in p["remedy"]


def test_macos_uses_sandbox_exec_when_present():
    p = ds.sandbox_policy("darwin", which=lambda n: None, exists=lambda path: path == "/usr/bin/sandbox-exec")
    assert p["available"] is True and p["kind"] == "sandbox-exec"


def test_macos_without_sandbox_exec_is_refused():
    p = ds.sandbox_policy("darwin", which=lambda n: None, exists=lambda path: False)
    assert p["available"] is False and p["reason"] == "no_sandbox_macos"


@pytest.mark.parametrize("plat", ["win32", "cygwin"])
def test_windows_is_refused_with_a_named_reason(plat):
    p = ds.sandbox_policy(plat, which=lambda n: "C:/x.exe", exists=lambda path: True,
                          appcontainer=lambda: False)
    assert p["available"] is False and p["kind"] is None
    assert p["reason"] == "no_sandbox_windows" and p["remedy"]


def test_unknown_platforms_are_refused():
    p = ds.sandbox_policy("sunos5", which=lambda n: "/x", exists=lambda path: True)
    assert p["available"] is False


def test_there_is_no_unsandboxed_kind_anywhere():
    for plat in ("linux", "darwin", "win32", "freebsd"):
        for w in (lambda n: None, lambda n: "/usr/bin/" + n):
            p = ds.sandbox_policy(plat, which=w, exists=lambda path: True)
            assert p["kind"] in (None, "bwrap", "sandbox-exec", "appcontainer")


# ── candidates from the /keys ring ─────────────────────────────────────────
RING = {
    "custom": {"key": SECRET, "base_url": "https://api.tokenfactory.nebius.com/v1", "model": "x"},
    "openai": {"key": SECRET},
    "gemini": {"key": ""},                    # present but empty: not attached
    "local": {"base_url": "http://127.0.0.1:11434/v1", "model": "qwen-coder"},
    "_active": "custom",
}


def test_candidates_come_only_from_attached_slots():
    c = ds.drone_candidates(RING, aedk_present=False)
    sources = [x["source"] for x in c]
    assert "custom" in sources and "openai" in sources and "local" in sources
    assert "gemini" not in sources and "broker" not in sources


def test_candidates_never_carry_key_values():
    c = ds.drone_candidates(RING, aedk_present=True)
    assert SECRET not in json.dumps(c)
    assert all("key" not in x for x in c)


def test_endpoint_candidates_carry_their_base_url():
    c = {x["source"]: x for x in ds.drone_candidates(RING, aedk_present=False)}
    assert c["custom"]["base_url"] == "https://api.tokenfactory.nebius.com/v1"
    assert c["local"]["base_url"] == "http://127.0.0.1:11434/v1"


def test_the_broker_candidate_is_honest_and_unavailable_for_now():
    c = {x["source"]: x for x in ds.drone_candidates({}, aedk_present=True)}
    b = c["broker"]
    assert b["available"] is False and b["reason"] == "broker_drone_not_offered"
    assert b["sees_code_in_transit"] is True


def test_direct_vendor_candidates_do_not_claim_broker_visibility():
    for x in ds.drone_candidates(RING, aedk_present=False):
        assert x["sees_code_in_transit"] is False and x["available"] is True


def test_garbage_ring_entries_are_ignored():
    c = ds.drone_candidates({"custom": "not-a-dict", "openai": None, "weird": {"key": "k"}}, aedk_present=False)
    assert c == []


# ── onboarding gates ───────────────────────────────────────────────────────
def _ok_probes(**over):
    probes = dict(list_models=lambda: ["deepseek-ai/DeepSeek-V4.1-Flash", "other"],
                  probe_tool_call=lambda model: True,
                  sandbox={"available": True, "kind": "bwrap", "reason": "", "remedy": ""},
                  run_trial=None)
    probes.update(over)
    return probes


CAND = {"source": "custom", "base_url": "https://api.tokenfactory.nebius.com/v1", "available": True,
        "sees_code_in_transit": False}


def test_onboard_passes_all_gates():
    rep = ds.onboard(CAND, "deepseek-ai/DeepSeek-V4.1-Flash", key_present=True, **_ok_probes())
    assert rep["ok"] is True and rep["failed"] is None
    names = [c["name"] for c in rep["checks"]]
    assert names == ["key_present", "key_accepted", "model_listed", "tool_calls", "sandbox_ready"]
    assert rep["trial"] == "skipped"


def test_onboard_without_a_key_points_to_keys_page():
    rep = ds.onboard(CAND, "m", key_present=False, **_ok_probes())
    assert rep["ok"] is False and rep["failed"] == "key_present" and "/keys" in rep["remedy"]


def test_onboard_rejected_key():
    def refuse():
        raise ds.KeyRejected("401")
    rep = ds.onboard(CAND, "deepseek-ai/DeepSeek-V4.1-Flash", key_present=True, **_ok_probes(list_models=refuse))
    assert rep["failed"] == "key_accepted"


def test_onboard_listing_failure_other_than_rejection_is_named():
    def boom():
        raise ConnectionError("no route")
    rep = ds.onboard(CAND, "deepseek-ai/DeepSeek-V4.1-Flash", key_present=True, **_ok_probes(list_models=boom))
    assert rep["ok"] is False and rep["failed"] == "key_accepted" and "network" in rep["remedy"].lower()


def test_onboard_unlisted_model():
    rep = ds.onboard(CAND, "nope/model", key_present=True, **_ok_probes())
    assert rep["failed"] == "model_listed"


def test_onboard_model_that_cannot_call_tools():
    rep = ds.onboard(CAND, "deepseek-ai/DeepSeek-V4.1-Flash", key_present=True,
                     **_ok_probes(probe_tool_call=lambda m: False))
    assert rep["failed"] == "tool_calls"


def test_onboard_probe_exception_is_a_tool_call_failure_not_a_crash():
    def boom(m):
        raise RuntimeError("provider exploded")
    rep = ds.onboard(CAND, "deepseek-ai/DeepSeek-V4.1-Flash", key_present=True, **_ok_probes(probe_tool_call=boom))
    assert rep["ok"] is False and rep["failed"] == "tool_calls"


def test_onboard_without_a_sandbox_fails_with_the_platform_reason():
    sb = {"available": False, "kind": None, "reason": "no_sandbox_windows", "remedy": "AppContainer sandbox pending"}
    rep = ds.onboard(CAND, "deepseek-ai/DeepSeek-V4.1-Flash", key_present=True, **_ok_probes(sandbox=sb))
    assert rep["ok"] is False and rep["failed"] == "sandbox_ready" and "AppContainer" in rep["remedy"]


def test_onboard_unavailable_candidate_fails_first():
    cand = {"source": "broker", "available": False, "reason": "broker_drone_not_offered", "sees_code_in_transit": True}
    rep = ds.onboard(cand, "m", key_present=True, **_ok_probes())
    assert rep["ok"] is False and rep["failed"] == "candidate_available"


def test_onboard_trial_must_pass_when_run():
    rep = ds.onboard(CAND, "deepseek-ai/DeepSeek-V4.1-Flash", key_present=True,
                     **_ok_probes(run_trial=lambda model: {"verdict": "fail", "stop_reason": "max_steps"}))
    assert rep["ok"] is False and rep["failed"] == "trial" and rep["trial"] == "fail"
    rep = ds.onboard(CAND, "deepseek-ai/DeepSeek-V4.1-Flash", key_present=True,
                     **_ok_probes(run_trial=lambda model: {"verdict": "pass", "steps": 4, "usd": 0.001}))
    assert rep["ok"] is True and rep["trial"] == "pass"


def test_gates_stop_at_the_first_failure():
    called = []
    rep = ds.onboard(CAND, "nope/model", key_present=True,
                     **_ok_probes(probe_tool_call=lambda m: called.append(m) or True))
    assert rep["failed"] == "model_listed" and called == []


# ── qualification store ────────────────────────────────────────────────────
def test_store_records_and_reads_qualification(tmp_path):
    st = ds.QualificationStore(tmp_path / "drone.json")
    assert st.is_qualified("custom", "m") is False
    st.record("custom", "m", {"ok": True, "checks": [], "failed": None, "trial": "pass"})
    assert ds.QualificationStore(tmp_path / "drone.json").is_qualified("custom", "m") is True
    assert st.is_qualified("openai", "m") is False


def test_a_failed_report_revokes(tmp_path):
    st = ds.QualificationStore(tmp_path / "drone.json")
    st.record("custom", "m", {"ok": True, "checks": [], "failed": None, "trial": "skipped"})
    st.record("custom", "m", {"ok": False, "checks": [], "failed": "tool_calls", "trial": "not_run"})
    assert st.is_qualified("custom", "m") is False


def test_store_survives_a_corrupt_file(tmp_path):
    p = tmp_path / "drone.json"
    p.write_text("{not json")
    st = ds.QualificationStore(p)
    assert st.is_qualified("custom", "m") is False
    st.record("custom", "m", {"ok": True, "checks": [], "failed": None, "trial": "skipped"})
    assert st.is_qualified("custom", "m") is True


def test_store_never_writes_a_key(tmp_path):
    st = ds.QualificationStore(tmp_path / "drone.json")
    st.record("custom", "m", {"ok": True, "checks": [{"name": "key_present", "status": "ok", "detail": SECRET}],
                              "failed": None, "trial": "skipped", "key": SECRET})
    assert SECRET not in (tmp_path / "drone.json").read_text()


def test_store_selected_drone_round_trips(tmp_path):
    st = ds.QualificationStore(tmp_path / "drone.json")
    assert st.selected() is None
    st.select("custom", "m")
    assert ds.QualificationStore(tmp_path / "drone.json").selected() == {"source": "custom", "model": "m"}


# ── dispatch gate ──────────────────────────────────────────────────────────
def test_dispatch_allowed_needs_qualification_and_a_sandbox(tmp_path):
    st = ds.QualificationStore(tmp_path / "drone.json")
    sb_ok = {"available": True, "kind": "bwrap", "reason": "", "remedy": ""}
    sb_win = {"available": False, "kind": None, "reason": "no_sandbox_windows", "remedy": "AppContainer"}
    assert ds.dispatch_allowed(st, "custom", "m", sb_ok) == (False, "model_unqualified")
    st.record("custom", "m", {"ok": True, "checks": [], "failed": None, "trial": "pass"})
    assert ds.dispatch_allowed(st, "custom", "m", sb_ok) == (True, "")
    assert ds.dispatch_allowed(st, "custom", "m", sb_win) == (False, "no_sandbox_windows")


# ── the European doors as drone sources (2026-10-10, "make it true") ─────────
@pytest.mark.parametrize("slot,base", [("berget", "https://api.berget.ai/v1"),
                                       ("mistral", "https://api.mistral.ai/v1")])
def test_european_doors_are_drone_candidates_with_their_endpoint(slot, base):
    cands = ds.drone_candidates({slot: {"key": SECRET}}, aedk_present=False)
    assert [c["source"] for c in cands] == [slot]
    c = cands[0]
    assert c["available"] is True and c["sees_code_in_transit"] is False
    assert c["base_url"] == base and c["dialect"] == "openai"
    assert SECRET not in json.dumps(cands)


def test_a_ring_base_url_overrides_the_door_default():
    c = ds.drone_candidates({"berget": {"key": SECRET, "base_url": "https://eu.example/v1"}}, False)[0]
    assert c["base_url"] == "https://eu.example/v1"


def test_every_candidate_names_its_dialect():
    ring = {s: {"key": SECRET} for s in ("openai", "gemini", "anthropic", "berget", "mistral")}
    ring["custom"] = {"key": SECRET, "base_url": "https://c.example/v1"}
    ring["local"] = {"base_url": "http://127.0.0.1:11434/v1"}
    d = {c["source"]: c["dialect"] for c in ds.drone_candidates(ring, False)}
    assert d == {"openai": "openai", "gemini": "gemini", "anthropic": "anthropic", "berget": "openai",
                 "mistral": "openai", "custom": "openai", "local": "openai"}
