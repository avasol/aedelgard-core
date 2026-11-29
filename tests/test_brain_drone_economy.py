"""The Brain & Drone page: the economy view, the explanation, the drone suggestion.

Contract: SPEC_brain_drone_page.md. Every ledger, price and model here is made up.
"""
from __future__ import annotations

import json
import re
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import pytest  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
PANEL_JS = ROOT / "tower" / "static" / "signal-economy.js"
NAV_JS = ROOT / "tower" / "static" / "aedelgard-nav.js"
TODAY = date(2026, 11, 10)
M = 1_000_000

CATALOGUE = {"state": {"updated_at": "2026-11-10T06:00:00Z"}, "models": [
    {"id": "alpha", "provider": "anthropic",
     "cost": {"input_per_1m": 10.0, "output_per_1m": 50.0, "cached_input_per_1m": 1.0, "cache_write_per_1m": 12.5}},
    {"id": "beta", "provider": "openai", "cost": {"input_per_1m": 2.0, "output_per_1m": 8.0}},
    {"id": "nocost", "provider": "openai", "cost": {}},
]}


def _call(ts, model, provider, inp=0, read=0, write=0, out=0):
    return json.dumps({"ts": ts, "model": model, "provider": provider, "input": inp,
                       "cache_read": read, "cache_write": write, "output": out})


LEDGER = [
    _call("2026-10-20T10:00:00", "alpha", "anthropic", inp=M),                 # 10.00, no cache 10
    _call("2026-10-21T10:00:00", "alpha", "anthropic", read=M, out=100_000),   # 6.00, no cache 15
    "this line is not JSON",
    "[1, 2, 3]",
    _call("2026-11-03T09:00:00", "beta", "openai", inp=500_000, read=500_000),  # 2.00, no cache 2
    _call("2026-11-04T09:00:00", "ghost", "openai", inp=1000),                  # no price
    _call("2026-11-05T09:00:00", "Alpha", "local", inp=M),                      # local: free
    _call("2026-11-05T10:00:00", "alpha", "aedelgard", write=M),                # 12.50, no cache 10
]

DRONE = [
    {"event": "start", "job_id": "j1", "model": "d1", "source": "openai", "task": "a"},
    {"event": "tool", "job_id": "j1", "tool": "run_tests"},
    {"event": "end", "job_id": "j1", "verdict": "pass", "steps": 10, "usd": 0.5},
    {"event": "start", "job_id": "j2", "model": "d1", "source": "openai", "task": "b"},
    {"event": "end", "job_id": "j2", "verdict": "fail", "steps": 20, "usd": 1.0},
    {"event": "start", "job_id": "j3", "model": "d2", "source": "openai", "task": "c", "venue": "footwork"},
    {"event": "end", "job_id": "j3", "verdict": "ok", "steps": 4, "usd": 0.01, "venue": "footwork"},
    {"event": "start", "job_id": "j4", "model": "d2", "source": "openai", "task": "d"},
]

ADJUDICATOR = {
    "2026-11-06.jsonl": [{"phase": "preflight", "mode": "shadow", "tier": "yellow"},
                         {"phase": "preflight", "mode": "enforce", "tier": "green"},
                         {"phase": "post", "mode": "shadow", "tier": "red"}],
    "2026-11-07.jsonl": [{"phase": "preflight", "mode": "delegate", "tier": "yellow"},
                         {"event": "mode", "mode": "delegate"}],
}


def _lines(rows):
    return "\n".join(r if isinstance(r, str) else json.dumps(r) for r in rows) + "\n"


@pytest.fixture()
def body(tmp_path):
    root = tmp_path / "body"
    (root / "memory" / "adjudicator").mkdir(parents=True)
    (root / "drone").mkdir()
    (root / "memory" / "cost_ledger.jsonl").write_text(_lines(LEDGER), encoding="utf-8")
    (root / "aedelsten-catalogue.json").write_text(json.dumps(CATALOGUE), encoding="utf-8")
    (root / "drone" / "ledger.jsonl").write_text(_lines(DRONE), encoding="utf-8")
    for name, rows in ADJUDICATOR.items():
        (root / "memory" / "adjudicator" / name).write_text(_lines(rows), encoding="utf-8")
    return root


def _report(root):
    from harness import economy
    return economy.report(root, today=TODAY)


def _snapshot(root):
    return {str(p.relative_to(root)): (p.read_bytes() if p.is_file() else None)
            for p in sorted(root.rglob("*"))}


# ── E: the figures (section 3 and 4) ──────────────────────────────────────

def test_period_totals_are_priced_from_the_catalogue(body):
    p = _report(body)["period"]
    assert (p["since"], p["until"], p["days"], p["calls"]) == ("2026-10-20", "2026-11-10", 22, 6)
    assert p["usd"] == pytest.approx(30.5)
    assert p["usd_per_day"] == pytest.approx(30.5 / 22, abs=1e-4)
    assert p["usd_per_call"] == pytest.approx(30.5 / 6, abs=1e-4)


def test_cache_savings_and_hit_rate(body):
    p = _report(body)["period"]
    assert p["no_cache_usd"] == pytest.approx(37.0)
    assert p["saved_usd"] == pytest.approx(6.5)
    assert p["saved_pct"] == pytest.approx(17.6)
    assert p["cache_hit_pct"] == pytest.approx(30.0)      # 1.5M read of 5.001M presented


def test_unpriced_local_and_subscription_rows(body):
    r = _report(body)
    assert r["period"]["unpriced_calls"] == 1 and r["period"]["subscription_calls"] == 1
    models = {m["model"]: m for m in r["models"]}
    assert models["ghost"]["priced"] is False and models["ghost"]["usd"] == 0
    assert models["Alpha"]["priced"] is True and models["Alpha"]["usd"] == 0    # a local brain is free
    assert r["basis"] == {"estimate": True, "catalogue_updated_at": "2026-11-10T06:00:00Z"}


def test_months_roll_up_with_calendar_days(body):
    months = _report(body)["months"]
    assert [m["month"] for m in months] == ["2026-10", "2026-11"]
    octo, nov = months
    assert (octo["days"], octo["calls"], octo["unpriced_calls"]) == (12, 2, 0)
    assert octo["usd"] == pytest.approx(16.0) and octo["usd_per_day"] == pytest.approx(16 / 12, abs=1e-4)
    assert octo["usd_per_call"] == pytest.approx(8.0)
    assert octo["no_cache_usd"] == pytest.approx(25.0) and octo["saved_usd"] == pytest.approx(9.0)
    assert octo["saved_pct"] == pytest.approx(36.0) and octo["cache_hit_pct"] == pytest.approx(50.0)
    assert (nov["days"], nov["calls"], nov["unpriced_calls"]) == (10, 4, 1)
    assert nov["usd"] == pytest.approx(14.5) and nov["usd_per_day"] == pytest.approx(1.45)


def test_burn_compares_this_month_with_the_last(body):
    burn = _report(body)["burn"]
    assert (burn["month"], burn["previous_month"]) == ("2026-11", "2026-10")
    assert burn["usd_per_day"] == pytest.approx(1.45)
    assert burn["previous_usd_per_day"] == pytest.approx(16 / 12, abs=1e-4)
    assert burn["change_pct"] == pytest.approx(8.75, abs=0.06)


def test_burn_has_no_comparison_without_a_previous_month(body):
    from harness import economy
    (body / "memory" / "cost_ledger.jsonl").write_text(_lines(LEDGER[4:]), encoding="utf-8")
    burn = economy.report(body, today=TODAY)["burn"]
    assert burn["month"] == "2026-11" and burn["usd_per_day"] is not None
    assert burn["previous_usd_per_day"] is None and burn["change_pct"] is None


def test_weeks_are_iso_weeks_oldest_first(body):
    weeks = _report(body)["weeks"]
    assert [(w["week"], w["start"], w["days"], w["calls"]) for w in weeks] == [
        ("2026-W43", "2026-10-19", 2, 2), ("2026-W45", "2026-11-02", 3, 4)]
    assert weeks[0]["usd"] == pytest.approx(16.0) and weeks[0]["cache_hit_pct"] == pytest.approx(50.0)
    assert weeks[1]["usd"] == pytest.approx(14.5) and weeks[1]["usd_per_call"] == pytest.approx(14.5 / 4, abs=1e-4)


def test_models_carry_span_and_sort_by_spend(body):
    models = _report(body)["models"]
    assert [m["model"] for m in models[:2]] == ["alpha", "beta"]
    alpha = models[0]
    assert (alpha["first"], alpha["last"], alpha["calls"], alpha["priced"]) == ("2026-10-20", "2026-11-05", 3, True)
    assert alpha["usd"] == pytest.approx(28.5) and alpha["usd_per_call"] == pytest.approx(9.5)
    assert alpha["saved_usd"] == pytest.approx(6.5)
    assert alpha["cache_hit_pct"] == pytest.approx(33.3)
    assert {m["model"] for m in models} == {"alpha", "beta", "Alpha", "ghost"}


def test_drone_jobs_join_start_and_end(body):
    d = _report(body)["drone"]
    assert (d["jobs"], d["steps"]) == (4, 34)
    assert d["usd"] == pytest.approx(1.51) and d["pass_pct"] == pytest.approx(66.7)
    venues = {v["venue"]: v for v in d["venues"]}
    assert venues["dispatch"]["jobs"] == 3 and venues["dispatch"]["usd"] == pytest.approx(1.5)
    assert venues["dispatch"]["usd_per_job"] == pytest.approx(0.5)
    assert venues["footwork"]["jobs"] == 1 and venues["footwork"]["usd"] == pytest.approx(0.01)
    assert [m["model"] for m in d["models"]] == ["d1", "d2"]
    d1, d2 = d["models"]
    assert (d1["jobs"], d1["steps"]) == (2, 30) and d1["pass_pct"] == pytest.approx(50.0)
    assert d1["usd"] == pytest.approx(1.5) and d1["usd_per_job"] == pytest.approx(0.75)
    assert (d2["jobs"], d2["steps"]) == (2, 4) and d2["pass_pct"] == pytest.approx(100.0)   # one of one finished


def test_adjudicator_counts_preflight_rows_by_mode_and_tier(body):
    a = _report(body)["adjudicator"]
    assert (a["evaluations"], a["days"], a["since"], a["until"]) == (3, 2, "2026-11-06", "2026-11-07")
    assert a["modes"] == {"shadow": 1, "enforce": 1, "delegate": 1}
    assert a["tiers"] == {"yellow": 2, "green": 1}


def test_what_the_ledgers_cannot_give_is_named_not_invented(body):
    r = _report(body)
    assert "releases" in " ".join(r["not_shown"]).lower()
    assert "release" not in json.dumps({k: v for k, v in r.items() if k != "not_shown"}).lower()


def test_an_empty_body_gives_an_empty_report(tmp_path):
    from harness import economy
    r = economy.report(tmp_path / "nothing-here", today=TODAY)
    assert r["empty"] is True and r["period"]["calls"] == 0 and r["period"]["usd"] == 0
    assert r["months"] == [] and r["weeks"] == [] and r["models"] == []
    assert r["drone"]["jobs"] == 0 and r["drone"]["models"] == [] and r["adjudicator"] is None
    assert r["burn"]["usd_per_day"] is None
    assert not (tmp_path / "nothing-here").exists()


def test_calls_without_a_catalogue_are_counted_and_unpriced(body):
    (body / "aedelsten-catalogue.json").unlink()
    r = _report(body)
    assert r["empty"] is False and r["period"]["calls"] == 6
    assert r["period"]["unpriced_calls"] == 5 and r["period"]["usd"] == 0     # the local row still counts as free
    assert r["basis"]["catalogue_updated_at"] is None


def test_a_prefixed_model_id_finds_its_price(body):
    (body / "memory" / "cost_ledger.jsonl").write_text(
        _lines([_call("2026-11-03T09:00:00", "door:BETA", "openai", inp=M)]), encoding="utf-8")
    r = _report(body)
    assert r["period"]["usd"] == pytest.approx(2.0) and r["period"]["unpriced_calls"] == 0


def test_the_report_only_reads(body):
    before = _snapshot(body)
    _report(body)
    assert _snapshot(body) == before


# ── R: the routes (section 5) ─────────────────────────────────────────────

@pytest.fixture()
def tower(body, tmp_path, monkeypatch):
    for name in ("AEDELGARD_AEDK", "AEDELGARD_BROKER_URL", "AEDELGARD_VAULT_KEY"):
        monkeypatch.delenv(name, raising=False)
    (body / ".env").write_text("AGENT_PROVIDER=anthropic\n", encoding="utf-8")
    monkeypatch.setenv("AEDELGARD_DOTENV", str(body / ".env"))
    monkeypatch.setenv("AEDELGARD_DATA_DIR", str(tmp_path / "device"))
    monkeypatch.setenv("AEDELSTEN_URL", "http://127.0.0.1:9")
    from tower.app import create_tower
    app = create_tower(agent=None, scheduler=None)
    app.config["TESTING"] = True
    return app.test_client()


class FakeCtx:
    """The door's context, as harness/commands.py reads it."""

    def __init__(self, held=("openai",), ranked=(), current=None):
        self.held, self.ranked, self.current = list(held), list(ranked), current
        self.asked, self.set_calls = [], []

    def catalogue(self):
        return [{"id": "cheap-coder", "provider": "openai", "label": "Cheap Coder", "tier": "fast",
                 "status": None, "chat": True, "tools": True, "price": "$0.3/1M", "key_health": None},
                {"id": "other-coder", "provider": "openai", "label": "Other Coder", "tier": "micro",
                 "status": None, "chat": True, "tools": True, "price": "$0.1/1M", "key_health": None},
                {"id": "not-held", "provider": "gemini", "label": "Not Held", "tier": "fast",
                 "status": None, "chat": True, "tools": True, "price": "$0.2/1M", "key_health": None}]

    def held_providers(self):
        return list(self.held)

    def recommend(self, task, providers, budget_per_1m=None):
        self.asked.append({"task": task, "providers": list(providers), "budget_per_1m": budget_per_1m})
        return list(self.ranked)

    def current_drone(self):
        return self.current

    def set_drone(self, provider, mid):
        self.set_calls.append((provider, mid))


def _with_ctx(monkeypatch, ctx):
    from harness import commands
    monkeypatch.setattr(commands, "_factory", lambda channel: ctx)
    return ctx


def test_economy_route_serves_the_report(tower):
    r = tower.get("/api/economy")
    assert r.status_code == 200 and r.headers["Cache-Control"] == "no-store"
    j = r.get_json()
    assert j["period"]["calls"] == 6 and j["period"]["since"] == "2026-10-20"
    assert j["drone"]["jobs"] == 4 and j["adjudicator"]["evaluations"] == 3


def test_suggest_returns_aedelstens_pick_among_held_models(tower, monkeypatch):
    ctx = _with_ctx(monkeypatch, FakeCtx(ranked=[
        {"provider": "gemini", "model_id": "not-held"},          # no key here: skipped
        {"provider": "openai", "id": "cheap-coder"},
        {"provider": "openai", "model_id": "other-coder"}]))
    j = tower.post("/api/drone/suggest").get_json()
    assert j["suggestion"] == {"provider": "openai", "id": "cheap-coder", "label": "Cheap Coder",
                               "price": "$0.3/1M", "tier": "fast"}
    assert [o["id"] for o in j["others"]] == ["other-coder"]
    assert j["use_command"] == "/drone use openai cheap-coder"
    assert j["current"] is None and j["is_current"] is False
    assert j["asked"] == {"task": "coding", "features": "tool_use", "budget_per_1m": 1.0, "providers": ["openai"]}
    assert ctx.asked == [{"task": "coding", "providers": ["openai"], "budget_per_1m": 1.0}]


def test_suggest_never_selects_the_drone(tower, monkeypatch, body):
    ctx = _with_ctx(monkeypatch, FakeCtx(ranked=[{"provider": "openai", "id": "cheap-coder"}]))
    before = _snapshot(body)
    tower.post("/api/drone/suggest")
    assert ctx.set_calls == [] and _snapshot(body) == before


def test_suggest_says_when_the_pick_is_already_the_drone(tower, monkeypatch):
    _with_ctx(monkeypatch, FakeCtx(ranked=[{"provider": "openai", "id": "cheap-coder"}],
                                   current=("openai", "cheap-coder")))
    j = tower.post("/api/drone/suggest").get_json()
    assert j["is_current"] is True and j["current"] == {"source": "openai", "model": "cheap-coder"}


def test_suggest_without_an_answer_says_so(tower, monkeypatch):
    _with_ctx(monkeypatch, FakeCtx(ranked=[]))
    j = tower.post("/api/drone/suggest").get_json()
    assert j["suggestion"] is None and j["use_command"] is None and j["others"] == []
    assert "Aedelsten" in j["reason"] and "reach" in j["reason"]


def test_suggest_without_a_key_asks_nothing(tower, monkeypatch):
    ctx = _with_ctx(monkeypatch, FakeCtx(held=(), ranked=[{"provider": "openai", "id": "cheap-coder"}]))
    j = tower.post("/api/drone/suggest").get_json()
    assert j["suggestion"] is None and "key" in j["reason"].lower()
    assert ctx.asked == []


def test_suggest_is_a_post(tower):
    assert tower.get("/api/drone/suggest").status_code == 405


# ── P: the page (section 6) ───────────────────────────────────────────────

def test_the_panel_script_stays_offline_and_on_the_livery():
    from test_livery_inline import _literals
    text = PANEL_JS.read_text(encoding="utf-8")
    assert "AeEconomyMount" in text and "AeEconomyMount" in NAV_JS.read_text(encoding="utf-8")
    hosts = set(re.findall(r"https?://([^/\"'\s)]+)", text))
    assert hosts <= {"www.w3.org"}, hosts                      # the SVG namespace, nothing fetched
    assert "mwc-value" not in text
    assert _literals(text) == []


def test_the_guide_claims_only_what_the_code_does():
    text = PANEL_JS.read_text(encoding="utf-8")
    for phrase in ("sandbox", "no network", "protected tests", "qualification", "/drone setup", "engine block"):
        assert phrase in text, phrase


INIT = ("window.EventSource=class{constructor(u){this.url=u;this.readyState=1;}close(){}};"
        "EventSource.CONNECTING=0;EventSource.OPEN=1;EventSource.CLOSED=2;")
# the stubbed API cannot see request bodies, so the page's own POSTs are recorded
RECORD = ("window.__posts=[];(function(f){window.fetch=function(u,o){"
          "if(o&&o.method==='POST')window.__posts.push([String(u),o.body||'']);return f.apply(this,arguments);};})(window.fetch);")
SUGGESTION = {"asked": {"task": "coding", "features": "tool_use", "budget_per_1m": 1.0, "providers": ["openai"]},
              "suggestion": {"provider": "openai", "id": "cheap-coder", "label": "Cheap Coder",
                             "price": "$0.3/1M", "tier": "fast"},
              "others": [{"provider": "openai", "id": "other-coder", "label": "Other Coder",
                          "price": "$0.1/1M", "tier": "micro"}],
              "current": {"source": "openai", "model": "drone-flash"}, "is_current": False,
              "use_command": "/drone use openai cheap-coder", "reason": ""}


def _open(fn, economy_json, suggestion=None):
    from _fidelity import DRONE as DRONE_STATE, LEVEL, MODEL, history
    from _tower_page import open_page
    api = {
        "/api/history": {"history": history()}, "/api/model": MODEL, "/api/drone": DRONE_STATE,
        "/api/drone/tide": {"at_work": 0, "stalled": 0, "groups": []},
        "/api/thinking/level": LEVEL, "/api/thinking": {"on": True},
        "/api/chat/active": {"alive": False}, "/api/approvals": {"pending": [], "closed": []},
        "/api/cascade/summary": {"counts": {}},
        "/api/activity": {"brain_busy": False, "next_action": {"state": "waiting_user", "owner": "user"}},
        "/api/economy": economy_json, "/api/drone/suggest": suggestion or SUGGESTION,
        "/api/commands/run": {"kind": "text",
                              "text": "\n".join(["Worker drone is now Cheap Coder (openai). Checked it:", "ok sandbox", "Ready."])},
    }

    def wrapped(page):
        page.wait_for_selector("#sigLead[data-state]")
        page.evaluate("document.querySelector(\"#triadTabs [data-pillar='mind']\").click();"
                      "document.querySelector(\"#mayaSidebar [data-door='connections']\").click()")
        return fn(page)
    return open_page("chat.html", "/", wrapped,
                     ctx={"body_version": "t", "shell_version": "",
                          "signal_scripts": ["signal-bar.js", "signal-economy.js"]},
                     api=api, viewport=(1360, 950), init_script=INIT + RECORD)


def test_the_door_shows_the_economy_without_being_asked(body):
    report = json.loads(json.dumps(_report(body)))

    def fn(page):
        page.wait_for_function("document.querySelectorAll('#aeEcoView .eco-tile').length === 4")
        return page.evaluate("""({
            cards: document.querySelectorAll('#mayaViewConnections .mwc-value').length,
            tiles: [...document.querySelectorAll('#aeEcoView .eco-tile')].map(t => t.textContent),
            bars: document.querySelectorAll('#aeEcoChart rect.eco-bar').length,
            line: document.querySelectorAll('#aeEcoChart .eco-line').length,
            tables: document.querySelectorAll('#aeEcoView table').length,
            view: document.getElementById('aeEcoView').textContent,
            basis: document.getElementById('aeEcoBasis').textContent,
            guide: document.getElementById('aeEcoGuide').textContent,
            suggest: document.getElementById('aeEcoSuggest').textContent,
        })""")
    out, errors, calls = _open(fn, report)
    assert errors == []
    assert out["cards"] == 3
    assert "$30.50" in out["tiles"][0] and "6 calls" in out["tiles"][0]
    assert "$1.45" in out["tiles"][1]
    assert "$6.50" in out["tiles"][2] and "30.0%" in out["tiles"][2]
    assert "$1.51" in out["tiles"][3] and "4 jobs" in out["tiles"][3]
    assert out["bars"] == 2 and out["line"] == 1 and out["tables"] >= 3
    for shown in ("2026-10", "alpha", "ghost", "d1", "shadow"):
        assert shown in out["view"], shown
    assert "estimate" in out["basis"] and "list prices" in out["basis"]
    assert "1 call" in out["basis"]                                 # the unpriced one is admitted
    assert "sandbox" in out["guide"]
    assert "Cheap Coder" not in out["suggest"]
    assert ("POST", "/api/drone/suggest") not in calls              # nothing is sent before the click
    assert ("GET", "/api/economy") in calls


def test_the_suggest_button_asks_and_shows_the_answer(body):
    def fn(page):
        page.wait_for_selector("#aeEcoSuggest button")
        page.click("#aeEcoSuggest button")
        page.wait_for_function("document.getElementById('aeEcoSuggest').textContent.includes('Cheap Coder')")
        return page.evaluate("document.getElementById('aeEcoSuggest').textContent")
    text, errors, calls = _open(fn, json.loads(json.dumps(_report(body))))
    assert errors == []
    assert "$0.3/1M" in text and "/drone use openai cheap-coder" in text
    assert "Other Coder" in text and "drone-flash" in text
    assert calls.count(("POST", "/api/drone/suggest")) == 1


def test_an_empty_ledger_says_so_instead_of_showing_zeros(tmp_path):
    from harness import economy
    report = json.loads(json.dumps(economy.report(tmp_path / "none", today=TODAY)))

    def fn(page):
        page.wait_for_function("document.getElementById('aeEcoView') && "
                               "document.getElementById('aeEcoView').textContent.includes('No calls')")
        return page.evaluate("document.querySelectorAll('#aeEcoView .eco-tile').length")
    tiles, errors, _ = _open(fn, report)
    assert errors == [] and tiles == 0


def _ask(page):
    page.wait_for_selector("#aeEcoSuggest button")
    page.click("#aeEcoSuggest button")
    page.wait_for_function("document.getElementById('aeEcoSuggest').textContent.includes('Cheap Coder')")


def test_use_this_drone_selects_only_on_its_own_click(body):
    def fn(page):
        _ask(page)
        page.wait_for_selector("#aeEcoUse")
        before = page.evaluate("window.__posts.map(p => p[0])")
        said = page.evaluate("document.getElementById('aeEcoSuggest').textContent")
        page.click("#aeEcoUse")
        page.wait_for_function("document.getElementById('aeEcoSuggest').textContent.includes('Ready.')")
        return before, said, page.evaluate("window.__posts"), page.evaluate("document.getElementById('aeEcoSuggest').textContent")
    (before, said, posts, text), errors, _ = _open(fn, json.loads(json.dumps(_report(body))))
    assert errors == []
    assert "/api/commands/run" not in before                       # asking selected nothing
    assert "qualification" in said and "calls" in said             # the button says what it will do
    runs = [json.loads(b) for u, b in posts if u == "/api/commands/run"]
    assert runs == [{"name": "drone", "args": "use openai cheap-coder"}]
    assert "Worker drone is now Cheap Coder" in text and "sandbox" in text


def test_no_use_button_when_the_pick_is_already_the_drone(body):
    def fn(page):
        _ask(page)
        return page.evaluate("[!!document.getElementById('aeEcoUse'), document.getElementById('aeEcoSuggest').textContent]")
    (button, text), errors, _ = _open(fn, json.loads(json.dumps(_report(body))), dict(SUGGESTION, is_current=True))
    assert errors == [] and button is False and "already your worker drone" in text


def test_no_use_button_without_a_suggestion(body):
    nothing = dict(SUGGESTION, suggestion=None, others=[], use_command=None, reason="Aedelsten gave no suggestion. Cheap Coder is not it.")
    def fn(page):
        _ask(page)
        return page.evaluate("!!document.getElementById('aeEcoUse')")
    button, errors, _ = _open(fn, json.loads(json.dumps(_report(body))), nothing)
    assert errors == [] and button is False


# ── PR #9 live-ledger pricing reconciliation & livery compliance ──────────────

def test_pre_cutover_gemini_rows_subtract_cache_read_from_input(tmp_path):
    """Pre-1.28.84-mind (< 2026-11-13T16:25) Gemini rows included cache_read in input."""
    from harness import economy
    (tmp_path / "aedelsten-catalogue.json").write_text(json.dumps({
        "state": {"updated_at": "2026-11-24T06:00:00Z"},
        "models": [
            {"id": "gemini-4-argon", "provider": "google",
             "cost": {"input_per_1m": 2.0, "output_per_1m": 10.0, "cached_input_per_1m": 0.1}},
            {"id": "claude-opus-5-5", "provider": "anthropic",
             "cost": {"input_per_1m": 4.0, "output_per_1m": 20.0, "cached_input_per_1m": 0.2}},
        ],
    }), encoding="utf-8")
    (tmp_path / "memory").mkdir()
    (tmp_path / "memory" / "cost_ledger.jsonl").write_text("\n".join([
        # Pre-cutover Gemini: input=100_000 includes cache_read=90_000 -> uncached=10_000
        _call("2026-11-10T10:00:00", "gemini-4-argon", "gemini", inp=100_000, read=90_000, out=1_000),
        # Post-cutover Gemini: already normalized (uncached=10_000, cache_read=90_000)
        _call("2026-11-14T10:00:00", "gemini-4-argon", "gemini", inp=10_000, read=90_000, out=1_000),
        # Pre-cutover non-Gemini: must NOT subtract cache_read
        _call("2026-11-10T11:00:00", "claude-opus-5-5", "anthropic", inp=10_000, read=90_000, out=1_000),
    ]) + "\n", encoding="utf-8")
    rep = economy.report(tmp_path, today=date(2026, 11, 14))
    by_model = {m["model"]: m for m in rep["models"]}
    # Each Gemini call: (10k*2 + 90k*0.1 + 1k*10)/1e6 = 0.039 -> 2 calls = 0.078, hit=90.0%
    assert by_model["gemini-4-argon"]["usd"] == pytest.approx(0.078, abs=1e-4)
    assert by_model["gemini-4-argon"]["cache_hit_pct"] == 90.0
    # Claude call: (10k*4 + 90k*0.2 + 1k*20)/1e6 = 0.078, hit=90.0%
    assert by_model["claude-opus-5-5"]["usd"] == pytest.approx(0.078, abs=1e-4)
    assert by_model["claude-opus-5-5"]["cache_hit_pct"] == 90.0


def test_catalogue_date_suffixed_ids_match_base_models_and_prefer_direct_vendor(tmp_path):
    """Date-suffixed catalogue IDs (-NNNN) resolve base ledger IDs; direct vendors beat bedrock."""
    from harness import economy
    (tmp_path / "aedelsten-catalogue.json").write_text(json.dumps({
        "state": {"updated_at": "2026-11-24T06:00:00Z"},
        "models": [
            {"id": "deepseek-ai/DeepSeek-V4.1-Flash-1017", "provider": "nebius",
             "cost": {"input_per_1m": 0.3, "output_per_1m": 1.2, "cached_input_per_1m": 0.006}},
            {"id": "gpt-6.1-terra", "provider": "bedrock",
             "cost": {"input_per_1m": 9.0, "output_per_1m": 9.0}},
            {"id": "gpt-6.1-terra", "provider": "openai",
             "cost": {"input_per_1m": 1.0, "output_per_1m": 5.0, "cached_input_per_1m": 0.05}},
        ],
    }), encoding="utf-8")
    (tmp_path / "memory").mkdir()
    (tmp_path / "memory" / "cost_ledger.jsonl").write_text("\n".join([
        _call("2026-11-10T10:00:00", "deepseek-ai/DeepSeek-V4.1-Flash", "nebius", inp=M, out=M),
        _call("2026-11-10T11:00:00", "gpt-6.1-terra", "openai", inp=M, out=M),
    ]) + "\n", encoding="utf-8")
    rep = economy.report(tmp_path, today=date(2026, 11, 10))
    assert rep["period"]["unpriced_calls"] == 0
    by_model = {m["model"]: m for m in rep["models"]}
    assert by_model["deepseek-ai/DeepSeek-V4.1-Flash"]["priced"] is True
    assert by_model["deepseek-ai/DeepSeek-V4.1-Flash"]["usd"] == pytest.approx(1.5, abs=1e-4)
    # Direct openai (1+5=6) must win over bedrock (9+9=18)
    assert by_model["gpt-6.1-terra"]["usd"] == pytest.approx(6.0, abs=1e-4)


def test_signal_economy_js_uses_livery_tokens_not_hardcoded_green():
    """The cache-hit line must follow the active livery's --ok semantic token."""
    js = PANEL_JS.read_text(encoding="utf-8")
    assert "#7fc98a" not in js
    assert "var(--ok" in js

