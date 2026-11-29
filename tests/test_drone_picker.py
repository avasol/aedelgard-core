"""/drone, the picker (docs/SPEC_drone.md slice 3a, reshaped by slice 5: like /model)."""
from harness import commands as cm

CAT = [
    {"id": "claude-x", "provider": "anthropic", "label": "Claude X", "tier": "flagship", "status": "active", "price": "$15/1M"},
    {"id": "claude-fast", "provider": "anthropic", "label": "Claude Fast", "tier": "fast", "status": "active", "price": "$1/1M"},
    {"id": "claude-old", "provider": "anthropic", "label": "Old", "tier": "legacy", "status": "retired"},
    {"id": "codestral", "provider": "mistral", "label": "Codestral", "tier": "fast-flagship", "status": "active", "price": "$0.3/1M"},
    {"id": "gpt-9", "provider": "openai", "label": "GPT 9", "tier": "flagship", "status": "active"},
    {"id": "pix", "provider": "anthropic", "label": "Pix", "tier": "fast", "status": "active", "chat": False},
    {"id": "notools", "provider": "anthropic", "label": "No Tools", "tier": "fast", "status": "active", "tools": False},
]


class Ctx:
    def __init__(self, held=("anthropic", "mistral"), ranked=None, drone=None, cat=CAT):
        self._held, self._ranked, self._drone, self._cat = list(held), ranked or [], drone, cat
        self.recommend_calls, self.set_calls = [], []

    def held_providers(self): return list(self._held)
    def catalogue(self): return list(self._cat)
    def current_model(self): return ("anthropic", "claude-x")
    def recommend(self, task, providers, budget_per_1m=None):
        self.recommend_calls.append((task, list(providers), budget_per_1m))
        return list(self._ranked)
    def current_drone(self): return self._drone
    def set_drone(self, provider, mid):
        self.set_calls.append((provider, mid)); self._drone = (provider, mid); return None
    def drone_status(self): return {"configured": False, "source": None, "candidates": ["mistral"]}


def labels(r): return [o["label"] for o in r["options"]]
def values(r): return [o["value"] for o in r["options"]]

RANKED = [{"provider": "openai", "model_id": "gpt-9"},
          {"provider": "mistral", "model_id": "codestral"},
          {"provider": "anthropic", "id": "claude-fast"}]


def test_budget_constant():
    assert cm.DRONE_BUDGET_PER_1M == 1.0


def test_first_step_is_the_pick_then_providers():
    ctx = Ctx(ranked=RANKED)
    r = cm.run("drone", "", ctx)
    assert r["kind"] == "choice"
    assert ctx.recommend_calls[0] == ("coding", ["anthropic", "mistral"], 1.0)
    assert "provider" in r["question"] and "under $1 per 1M" in r["question"]
    first = r["options"][0]
    assert first["label"] == "Aedelsten pick: Codestral"
    assert first["value"] == "drone use mistral codestral"
    assert first["badges"] == ["Aedelsten pick"]
    assert first["price"] == "$0.3/1M" and first["tier"] == "fast-flagship"
    assert values(r)[1:] == ["drone anthropic", "drone mistral"]
    assert labels(r)[1] == "anthropic (2 models)"     # retired, image-only, tool-less gone
    assert labels(r)[2] == "mistral (1 models)"


def test_current_drone_provider_is_marked():
    r = cm.run("drone", "", Ctx(ranked=RANKED, drone=("anthropic", "claude-x")))
    opt = next(o for o in r["options"] if o["value"] == "drone anthropic")
    assert opt["current"] is True and "current drone" in opt["hint"]
    other = next(o for o in r["options"] if o["value"] == "drone mistral")
    assert not other.get("current")


def test_provider_step_lists_eligible_models_ranked_first():
    ctx = Ctx(ranked=RANKED, drone=("anthropic", "claude-x"))
    r = cm.run("drone", "anthropic", ctx)
    assert r["kind"] == "choice"
    assert labels(r) == ["Claude Fast", "Claude X"]
    assert "anthropic" in r["question"]
    fast, x = r["options"]
    assert fast["value"] == "drone use anthropic claude-fast"
    assert fast["tier"] == "fast" and fast["price"] == "$1/1M"
    assert "Aedelsten pick" not in fast["badges"]     # the overall pick is Codestral
    assert x["current"] is True and "current drone" in x["badges"]
    assert x["hint"] == "flagship · current drone"


def test_overall_pick_badged_in_its_provider():
    r = cm.run("drone", "mistral", Ctx(ranked=RANKED))
    assert r["options"][0]["badges"] == ["Aedelsten pick"]
    assert r["options"][0]["hint"] == "fast-flagship · Aedelsten pick"


def test_aedelsten_offline_lists_providers_and_says_so():
    r = cm.run("drone", "", Ctx(ranked=[]))
    assert r["kind"] == "choice"
    assert "could not be reached" in r["question"]
    assert values(r) == ["drone anthropic", "drone mistral"]
    r2 = cm.run("drone", "anthropic", Ctx(ranked=[]))
    assert labels(r2) == ["Claude X", "Claude Fast"]   # flagship before fast


def test_unheld_provider_points_to_keys():
    r = cm.run("drone", "openai", Ctx())
    assert r["kind"] == "text" and "no key" in r["text"]


def test_no_keys_points_to_keys():
    r = cm.run("drone", "", Ctx(held=()))
    assert r["kind"] == "text" and "Keys" in r["text"]


def test_use_sets_held_active_model():
    ctx = Ctx()
    r = cm.run("drone", "use mistral codestral", ctx)
    assert ctx.set_calls == [("mistral", "codestral")]
    assert r["kind"] == "text" and "Codestral" in r["text"] and "qualif" in r["text"].lower()


def test_use_refuses_unheld_or_unknown():
    ctx = Ctx()
    for args in ("use openai gpt-9", "use anthropic claude-old", "use anthropic nope", "use mistral"):
        r = cm.run("drone", args, ctx)
        assert r["kind"] == "text"
    assert ctx.set_calls == []


def test_status_keeps_the_old_line_plus_selection():
    r = cm.run("drone", "status", Ctx(drone=("mistral", "codestral")))
    assert r["kind"] == "text"
    assert "mistral" in r["text"] and "codestral" in r["text"]


def test_paging_inside_a_provider():
    big = [{"id": f"m{i:02d}", "provider": "anthropic", "label": f"M{i:02d}", "tier": "fast", "status": "active"}
           for i in range(30)]
    r = cm.run("drone", "anthropic", Ctx(held=("anthropic",), cat=big))
    assert r["options"][-1]["label"] == "More…" and r["options"][-1]["value"] == "drone anthropic --page 2"
    r2 = cm.run("drone", "anthropic --page 2", Ctx(held=("anthropic",), cat=big))
    assert "M29" in labels(r2)
    assert "M00" not in labels(r2)
