"""THE COMMON TONGUE, CT1 (SPEC_common_tongue.md): one command registry in the
body core; every door only renders it. Written first, by the planner."""
import re

import pytest

from harness import commands as cm


def _rows(provider, n, tier="flagship", status="active"):
    return [{"id": f"{provider}:m{i:02d}", "provider": provider, "label": f"{provider} M{i:02d}",
             "tier": tier, "status": status} for i in range(n)]


class FakeCtx:
    def __init__(self, held=("anthropic", "berget"), catalogue=None, current=("anthropic", "claude-x"),
                 ranked=None, switch_error=None):
        self._held = list(held)
        self._cat = catalogue if catalogue is not None else (
            [{"id": "claude-x", "provider": "anthropic", "label": "Claude X", "tier": "flagship", "status": "active"},
             {"id": "claude-old", "provider": "anthropic", "label": "Claude Old", "tier": "legacy", "status": "retired"},
             {"id": "claude-fast", "provider": "anthropic", "label": "Claude Fast", "tier": "fast", "status": "active"},
             {"id": "berget:moonshotai/Kimi-K3", "provider": "berget", "label": "Kimi K3", "tier": "flagship", "status": "active"},
             {"id": "gpt-9", "provider": "openai", "label": "GPT 9", "tier": "flagship", "status": "active"},
             {"id": "nomodels", "provider": "mistral", "label": "x", "tier": "flagship", "status": "retired"}])
        self._current = current
        self._ranked = ranked if ranked is not None else []
        self._switch_error = switch_error
        self.switched = []
        self.recommend_calls = []
        self.supreme_calls = []
        self.calls = []

    def held_providers(self): return list(self._held)
    def catalogue(self): return list(self._cat)
    def current_model(self): return self._current
    def switch_model(self, provider, mid):
        self.switched.append((provider, mid))
        return self._switch_error
    def recommend(self, task, providers):
        self.recommend_calls.append((task, list(providers)))
        return list(self._ranked)
    def run_supreme(self, task, provider, model):
        self.supreme_calls.append((task, provider, model))
        return "PLAN-BODY"
    def drone_status(self):
        return {"configured": False, "source": None, "candidates": ["openai", "local"]}
    def new_conversation(self): self.calls.append("new"); return "fresh"
    def status_text(self): self.calls.append("status"); return "STATUS-TEXT"
    def compact(self): self.calls.append("compact"); return "compacted"
    def soul_text(self): self.calls.append("soul"); return "SOUL-TEXT"


# ── the registry ───────────────────────────────────────────────────────────

def test_core_commands_in_order():
    names = [c.name for c in cm.registry()]
    assert names[:9] == ["new", "status", "compact", "soul", "model", "supreme", "drone", "runtime", "coms"]


def test_registry_obeys_the_strictest_door():
    names = set()
    for c in cm.registry():
        assert re.fullmatch(r"[a-z][a-z0-9-]{0,31}", c.name)
        assert 1 <= len(c.description) <= 100
        assert c.arg in ("none", "text", "choice")
        assert c.name not in names
        names.add(c.name)


def test_describe_is_plain_data():
    d = cm.describe(cm.registry())
    assert d[0] == {"name": "new", "description": cm.registry()[0].description, "arg": "none"}
    assert {x["name"]: x["arg"] for x in d}["supreme"] == "text"
    assert {x["name"]: x["arg"] for x in d}["model"] == "choice"


def test_validate_refuses_bad_and_duplicate_commands():
    h = lambda ctx, args: {"kind": "text", "text": ""}
    ok = cm.Command("ok", "fine", "none", h)
    with pytest.raises(ValueError):
        cm.validate([ok, cm.Command("ok", "dup", "none", h)])
    with pytest.raises(ValueError):
        cm.validate([cm.Command("Bad:Name", "x", "none", h)])
    with pytest.raises(ValueError):
        cm.validate([cm.Command("long", "x" * 101, "none", h)])
    with pytest.raises(ValueError):
        cm.validate([cm.Command("kind", "x", "file", h)])
    cm.validate(cm.registry())


def test_registry_hash_stable_and_sensitive():
    a = cm.registry_hash(cm.registry())
    assert a == cm.registry_hash(cm.registry())
    assert re.fullmatch(r"[0-9a-f]{16}", a)
    h = lambda ctx, args: {"kind": "text", "text": ""}
    assert cm.registry_hash(cm.registry() + [cm.Command("extra", "x", "none", h)]) != a


def test_needs_sync_only_when_hash_differs():
    assert cm.needs_sync(None, "abc") is True
    assert cm.needs_sync("abc", "abc") is False
    assert cm.needs_sync("abc", "abd") is True


# ── running ────────────────────────────────────────────────────────────────

def test_unknown_command():
    r = cm.run("nosuch", "", FakeCtx())
    assert r["kind"] == "unknown" and "nosuch" in r["text"]


def test_leading_slash_and_case_tolerated():
    ctx = FakeCtx()
    assert cm.run("/STATUS", "", ctx) == {"kind": "text", "text": "STATUS-TEXT"}


@pytest.mark.parametrize("name,expect", [("new", "fresh"), ("status", "STATUS-TEXT"),
                                         ("compact", "compacted"), ("soul", "SOUL-TEXT")])
def test_thin_wrappers(name, expect):
    ctx = FakeCtx()
    assert cm.run(name, "", ctx) == {"kind": "text", "text": expect}
    assert ctx.calls == [name]


def test_handler_exception_becomes_text_not_raise():
    class Boom(FakeCtx):
        def status_text(self): raise RuntimeError("kaput")
    r = cm.run("status", "", Boom())
    assert r["kind"] == "text" and "kaput" in r["text"]


# ── /model ─────────────────────────────────────────────────────────────────

def test_model_no_args_offers_only_held_providers_with_live_models():
    r = cm.run("model", "", FakeCtx(held=("anthropic", "berget", "mistral")))
    assert r["kind"] == "choice"
    vals = [o["value"] for o in r["options"]]
    assert vals == ["model anthropic", "model berget", "model add"]   # mistral: no active rows; openai: not held; then Add a model… (SPEC_guides §3.3)
    labels = {o["value"]: o["label"] for o in r["options"]}
    assert labels["model anthropic"] == "anthropic (2 models)"
    hints = {o["value"]: o.get("hint", "") for o in r["options"]}
    assert "current" in hints["model anthropic"] and "current" not in hints["model berget"]


def test_model_no_held_keys_points_to_keys():
    r = cm.run("model", "", FakeCtx(held=()))   # SPEC_guides §3.3: the way in is Add a model…
    assert r["kind"] == "choice" and [o["value"] for o in r["options"]] == ["model add"]


def test_model_provider_lists_active_models_in_tier_order():
    r = cm.run("model", "anthropic", FakeCtx())
    assert r["kind"] == "choice"
    assert [o["value"] for o in r["options"]] == ["model anthropic claude-x", "model anthropic claude-fast"]
    assert "current" in r["options"][0]["hint"]
    assert r["options"][0]["label"] == "Claude X"


def test_model_provider_not_held_never_switches():
    ctx = FakeCtx()
    r = cm.run("model", "openai", ctx)
    assert r["kind"] == "text" and "openai" in r["text"] and "Keys in the app" in r["text"]
    r = cm.run("model", "openai gpt-9", ctx)
    assert r["kind"] == "text" and "Keys in the app" in r["text"]
    assert ctx.switched == []


def test_model_pages_at_24_with_more():
    ctx = FakeCtx(held=("nebius",), catalogue=_rows("nebius", 30))
    r = cm.run("model", "nebius", ctx)
    assert len(r["options"]) == 25
    assert r["options"][-1]["value"] == "model nebius --page 2"
    assert r["options"][-1]["label"].startswith("More")
    r2 = cm.run("model", "nebius --page 2", ctx)
    assert len(r2["options"]) == 6
    assert r2["options"][0]["value"] == "model nebius nebius:m24"
    assert all(len(x["options"]) <= 25 for x in (r, r2))


def test_model_switch_provider_and_id():
    ctx = FakeCtx()
    r = cm.run("model", "berget berget:moonshotai/Kimi-K3", ctx)
    assert ctx.switched == [("berget", "berget:moonshotai/Kimi-K3")]
    assert r["kind"] == "text" and "Kimi K3" in r["text"]


def test_model_switch_by_bare_unique_id():
    ctx = FakeCtx()
    cm.run("model", "claude-fast", ctx)
    assert ctx.switched == [("anthropic", "claude-fast")]


def test_model_unknown_or_retired_id_does_not_switch():
    ctx = FakeCtx()
    r1 = cm.run("model", "anthropic claude-old", ctx)
    r2 = cm.run("model", "anthropic nope", ctx)
    assert ctx.switched == [] and r1["kind"] == r2["kind"] == "text"


def test_model_switch_error_is_reported():
    ctx = FakeCtx(switch_error="Choose a provider at /keys.")
    r = cm.run("model", "anthropic claude-fast", ctx)
    assert r["kind"] == "text" and "Choose a provider at /keys." in r["text"]


# ── /supreme ───────────────────────────────────────────────────────────────

def test_supreme_ranks_across_all_held_providers():
    ctx = FakeCtx(ranked=[{"id": "gpt-9", "provider": "openai"},
                          {"model_id": "berget:moonshotai/Kimi-K3", "provider": "berget"},
                          {"id": "claude-x", "provider": "anthropic"}])
    r = cm.run("supreme", "plan the crossing", ctx)
    assert ctx.recommend_calls == [("reasoning", ["anthropic", "berget"])]
    assert ctx.supreme_calls == [("plan the crossing", "berget", "berget:moonshotai/Kimi-K3")]
    assert r["kind"] == "text" and "PLAN-BODY" in r["text"] and "berget:moonshotai/Kimi-K3" in r["text"]


def test_supreme_without_task_is_usage():
    ctx = FakeCtx(ranked=[{"id": "claude-x", "provider": "anthropic"}])
    r = cm.run("supreme", "   ", ctx)
    assert r["kind"] == "text" and ctx.supreme_calls == [] and "/supreme" in r["text"]


def test_supreme_nothing_ranked_is_honest():
    ctx = FakeCtx(ranked=[])
    r = cm.run("supreme", "x", ctx)
    assert r["kind"] == "text" and ctx.supreme_calls == []


# ── /drone ─────────────────────────────────────────────────────────────────

def test_drone_reports_state_and_candidates():
    r = cm.run("drone", "status", FakeCtx())
    assert r["kind"] == "text"
    assert "openai" in r["text"] and "local" in r["text"]


def test_pick_supreme_is_shared_and_held_only():
    ranked = [{"id": "gpt-9", "provider": "openai"}, {"model_id": "k3", "provider": "berget"},
              {"id": "", "provider": "anthropic"}, {"id": "claude-x", "provider": "anthropic"}]
    assert cm.pick_supreme(["anthropic", "berget"], ranked) == ("berget", "k3")
    assert cm.pick_supreme(["anthropic"], ranked) == ("anthropic", "claude-x")
    assert cm.pick_supreme([], ranked) is None
    assert cm.pick_supreme(["openai"], [{"bad": 1}, "x"]) is None
