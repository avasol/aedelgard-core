"""Acceptance tests — E3 Tower Economy UI Scar Tissue card (tower/static/signal-economy.js).

Executes tower/static/signal-economy.js under Node with a minimal DOM stub so
it runs deterministically in any environment (including sandboxed drones) with
zero external browser dependencies.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "tower" / "static" / "signal-economy.js"


def _run_economy_js(payload: dict) -> str:
    if not shutil.which("node"):
        pytest.skip("node is not installed")
    harness = r"""
const fs = require("fs");
const scriptPath = process.argv[1];
const payload = JSON.parse(process.argv[2]);

function makeEl(tag) {
  const el = {
    tagName: String(tag).toUpperCase(),
    className: "",
    id: "",
    type: "",
    disabled: false,
    _text: "",
    children: [],
    attrs: {},
    style: {},
    setAttribute(k, v) { this.attrs[k] = String(v); },
    addEventListener() {},
    appendChild(child) {
      if (child != null) this.children.push(child);
      return child;
    },
    get textContent() {
      if (this.children.length) {
        return this._text + this.children.map(c => typeof c === "string" ? c : c.textContent).join(" ");
      }
      return this._text;
    },
    set textContent(v) {
      this._text = String(v == null ? "" : v);
      this.children = [];
    },
  };
  return el;
}

const byId = {};
global.document = {
  head: makeEl("head"),
  createElement: (tag) => makeEl(tag),
  createElementNS: (_ns, tag) => makeEl(tag),
  createTextNode: (t) => String(t == null ? "" : t),
  getElementById: (id) => byId[id] || null,
};
global.window = {};
global.fetch = () => Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve(payload) });

eval(fs.readFileSync(scriptPath, "utf8"));
const host = makeEl("div");
global.window.AeEconomyMount(host);

setTimeout(() => {
  process.stdout.write(host.textContent);
}, 20);
"""
    proc = subprocess.run(
        ["node", "-e", harness, str(SCRIPT), json.dumps(payload)],
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert proc.returncode == 0, f"node failed (exit {proc.returncode}): {proc.stderr}"
    return proc.stdout


def test_signal_economy_renders_scar_tissue_card_and_proposals():
    payload = {
        "empty": True,
        "period": {"days": 0, "calls": 0, "usd": 0.0, "usd_per_day": 0.0, "usd_per_call": 0.0,
                   "no_cache_usd": 0.0, "saved_usd": 0.0, "saved_pct": 0.0, "cache_hit_pct": 0.0,
                   "unpriced_calls": 0, "subscription_calls": 0},
        "burn": {"month": None, "usd_per_day": 0.0, "previous_month": None, "previous_usd_per_day": 0.0, "change_pct": None},
        "months": [],
        "weeks": [],
        "models": [],
        "rhythms": {},
        "basis": {"estimate": True, "catalogue_updated_at": "2026-11-30"},
        "drone": {"jobs": 0, "steps": 0, "usd": 0.0, "pass_pct": 0.0, "venues": [], "models": []},
        "adjudicator": None,
        "scars": {
            "active_count": 2,
            "cap": 12,
            "half_life_days": 90,
            "graft_threshold_7d": 5,
            "retire_threshold_days": 90,
            "fires_total": 6,
            "fires_7d": 5,
            "denied_total": 5,
            "would_deny_total": 1,
            "proposals": {"graft": ["S004"], "retire": ["S001"]},
            "scars": [
                {"id": "S001", "promoted": "2026-08-01", "corridor": "core", "fires_total": 0,
                 "fires_7d": 0, "fires_30d": 0, "denied_total": 0, "would_deny_total": 0,
                 "last_fired": None, "days_since_activity": 121, "half_life_weight": 0.394, "proposal": "retire"},
                {"id": "S004", "promoted": "2026-11-20", "corridor": "core", "fires_total": 6,
                 "fires_7d": 5, "fires_30d": 6, "denied_total": 5, "would_deny_total": 1,
                 "last_fired": "2026-11-30", "days_since_activity": 0, "half_life_weight": 1.0, "proposal": "graft"},
            ],
        },
        "not_shown": [],
    }
    text = _run_economy_js(payload)
    assert "Scar Tissue" in text
    assert "S004" in text
    assert "S001" in text
    assert "Graft" in text
    assert "retire" in text.lower()
    assert "90" in text


def test_signal_economy_omits_scar_card_when_scars_null():
    payload = {
        "empty": True,
        "period": {"days": 0, "calls": 0, "usd": 0.0, "usd_per_day": 0.0, "usd_per_call": 0.0,
                   "no_cache_usd": 0.0, "saved_usd": 0.0, "saved_pct": 0.0, "cache_hit_pct": 0.0,
                   "unpriced_calls": 0, "subscription_calls": 0},
        "burn": {"month": None, "usd_per_day": 0.0, "previous_month": None, "previous_usd_per_day": 0.0, "change_pct": None},
        "months": [],
        "weeks": [],
        "models": [],
        "rhythms": {},
        "basis": {"estimate": True, "catalogue_updated_at": None},
        "drone": {"jobs": 0, "steps": 0, "usd": 0.0, "pass_pct": 0.0, "venues": [], "models": []},
        "adjudicator": None,
        "scars": None,
        "not_shown": [],
    }
    text = _run_economy_js(payload)
    assert "Scar Tissue" not in text
