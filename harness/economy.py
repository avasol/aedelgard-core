"""THE ECONOMY VIEW — what the ledgers add up to, with no model call.

Contract: SPEC_brain_drone_page.md. Reads, and only reads:

    <data>/memory/cost_ledger.jsonl        one row per main-brain call (tokens)
    <data>/aedelsten-catalogue.json        the Body's copy of the price catalogue
    <data>/drone/ledger.jsonl              the drone room's start/tool/end rows
    <data>/memory/adjudicator/*.jsonl      the Security Adjudicator's trail
    <data>/config/SCARS.md                 the scar tissue earned so far (read only)

The ledger keeps tokens and no money (harness/cost_ledger.py). The dollars here
are an ESTIMATE: the recorded tokens at the catalogue's list prices today. They
are not a bill; a subscription or local brain was never billed per token.

Pure and defensive: nothing is written, created or renamed, no network, and no
function raises. A source that cannot be read yields an empty section.
"""
from __future__ import annotations

import json
import re
from datetime import date, timedelta
from pathlib import Path

_FREE = ("local", "custom")              # never billed per token
_SUBSCRIPTION = ("aedelgard", "broker")  # flat; priced at list, and counted apart
_GEMINI_NORMALIZED_FROM = "2026-11-13T16:25"  # 1.28.84-mind stopped folding cache reads into input
_MODES = ("shadow", "enforce", "delegate")
_PASSED = ("pass", "ok")
NOT_SHOWN = [
    "Mind releases, cost per release and commits: they come from the repository's history, not from a ledger.",
    "Worker drone figures by month: the drone ledger's rows carry no date.",
]


def _rows(path):
    """Every JSON object in a .jsonl file; unreadable files and lines are skipped."""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except (OSError, ValueError):
        return
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            yield row


def _num(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0
    return value


def _positive(value):
    return float(value) if _num(value) > 0 else None


def _day(text):
    try:
        return date.fromisoformat(str(text)[:10])
    except ValueError:
        return None


def _ratio(part, whole, scale=1.0, digits=4):
    return round(scale * part / whole, digits) if whole else 0.0


def _pct(part, whole):
    return _ratio(part, whole, 100.0, 1)


def _catalogue(data_root):
    """(prices by lower-cased id, the catalogue's own date or None).

    A direct vendor's row wins over the same id at `bedrock`; the first valid price
    kept for an id stands. A date-suffixed id (ending in -NNNN) also registers its
    unsuffixed base id, so a ledger's plain model name still finds a price.
    """
    try:
        raw = json.loads((Path(data_root) / "aedelsten-catalogue.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}, None
    if not isinstance(raw, dict):
        return {}, None
    listed = raw.get("models")
    models = [m for m in listed if isinstance(m, dict)] if isinstance(listed, list) else []
    models.sort(key=lambda m: str(m.get("provider") or "").lower() == "bedrock")
    prices = {}
    for m in models:
        cost = m.get("cost")
        if not isinstance(cost, dict) or not isinstance(m.get("id"), str):
            continue
        inp, out = _positive(cost.get("input_per_1m")), _positive(cost.get("output_per_1m"))
        if inp is None or out is None:
            continue
        key = m["id"].lower()
        if key in prices:
            continue
        prices[key] = (inp, out, _positive(cost.get("cached_input_per_1m")) or inp,
                       _positive(cost.get("cache_write_per_1m")) or inp)
        base = re.sub(r"-\d{4}$", "", key)
        if base != key and base not in prices:
            prices[base] = prices[key]
    state = raw.get("state") if isinstance(raw.get("state"), dict) else {}
    updated = state.get("updated_at")
    return prices, updated if isinstance(updated, str) else None


def _price(prices, model):
    mid = str(model or "").lower()
    return prices.get(mid) or (prices.get(mid.split(":", 1)[1]) if ":" in mid else None)


def _pre_cutover_gemini(row):
    """True for a gemini-* row logged before 1.28.84-mind, whose input included its cache reads."""
    model = str(row.get("model") or "").lower()
    if model.startswith("google:"):
        model = model.split(":", 1)[1]
    if not model.startswith("gemini"):
        return False
    return str(row.get("ts") or "").replace(" ", "T") < _GEMINI_NORMALIZED_FROM


class _Sum:
    """Running totals for one slice of the ledger (a period, month, week or model)."""

    def __init__(self):
        self.calls = self.unpriced = self.subscription = 0
        self.usd = self.gross = 0.0
        self.read = self.prompt = 0
        self.days = set()

    def add(self, day, tokens, cost, subscription):
        inp, read, write, _out = tokens
        self.calls += 1
        self.read += read
        self.prompt += inp + read + write
        self.days.add(day)
        self.subscription += 1 if subscription else 0
        if cost is None:
            self.unpriced += 1
        else:
            self.usd += cost[0]
            self.gross += cost[1]

    def figures(self, days):
        return {"days": days, "calls": self.calls, "usd": round(self.usd, 4),
                "usd_per_day": _ratio(self.usd, days), "usd_per_call": _ratio(self.usd, self.calls),
                "no_cache_usd": round(self.gross, 4), "saved_usd": round(self.gross - self.usd, 4),
                "saved_pct": _pct(self.gross - self.usd, self.gross),
                "cache_hit_pct": _pct(self.read, self.prompt), "unpriced_calls": self.unpriced}


def _cost(prices, row, tokens):
    """(usd, usd without the cache) for one call, or None when it has no price."""
    if str(row.get("provider") or "").lower() in _FREE:
        return 0.0, 0.0
    price = _price(prices, row.get("model"))
    if price is None:
        return None
    inp, read, write, out = tokens
    p_in, p_out, p_read, p_write = price
    return ((inp * p_in + read * p_read + write * p_write + out * p_out) / 1e6,
            ((inp + read + write) * p_in + out * p_out) / 1e6)


def _days_in_month(month, since, until):
    first = date(int(month[:4]), int(month[5:7]), 1)
    last = (first.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
    return max(0, (min(last, until) - max(first, since)).days + 1)


def _main_brain(rows, today, prices):
    total, months, weeks, models, spans = _Sum(), {}, {}, {}, {}
    since = None
    for row in rows:
        day = _day(row.get("ts"))
        if day is None:
            continue
        since = day if since is None or day < since else since
        tokens = tuple(int(_num(row.get(k))) for k in ("input", "cache_read", "cache_write", "output"))
        if _pre_cutover_gemini(row):
            tokens = (max(tokens[0] - tokens[1], 0),) + tokens[1:]
        cost = _cost(prices, row, tokens)
        sub = str(row.get("provider") or "").lower() in _SUBSCRIPTION
        model = str(row.get("model") or "unknown")
        iso = day.isocalendar()
        for bucket, key in ((months, day.isoformat()[:7]), (weeks, (iso[0], iso[1])), (models, model)):
            bucket.setdefault(key, _Sum()).add(day, tokens, cost, sub)
        total.add(day, tokens, cost, sub)
        first, last = spans.get(model, (day, day))
        spans[model] = (min(first, day), max(last, day))

    until = max(today, since) if since else today
    period = {"since": since.isoformat() if since else None, "until": until.isoformat()}
    period.update(total.figures((until - since).days + 1 if since else 0))
    period["subscription_calls"] = total.subscription

    month_rows = [dict(month=m, **months[m].figures(_days_in_month(m, since, until))) for m in sorted(months)]
    by_month = {m["month"]: m for m in month_rows}
    this = until.isoformat()[:7]
    prev = (until.replace(day=1) - timedelta(days=1)).isoformat()[:7]
    now_rate = by_month[this]["usd_per_day"] if this in by_month else None
    prev_rate = by_month[prev]["usd_per_day"] if prev in by_month else None
    burn = {"month": this, "usd_per_day": now_rate, "previous_month": prev, "previous_usd_per_day": prev_rate,
            "change_pct": (round(100.0 * (now_rate - prev_rate) / prev_rate, 1)
                           if now_rate is not None and prev_rate else None)}

    week_rows = []
    for (year, week) in sorted(weeks):
        f = weeks[(year, week)].figures(len(weeks[(year, week)].days))
        week_rows.append({"week": f"{year}-W{week:02d}", "start": date.fromisocalendar(year, week, 1).isoformat(),
                          "days": f["days"], "calls": f["calls"], "usd": f["usd"],
                          "usd_per_call": f["usd_per_call"], "cache_hit_pct": f["cache_hit_pct"]})

    model_rows = []
    for name, s in models.items():
        f = s.figures(len(s.days))
        model_rows.append({"model": name, "first": spans[name][0].isoformat(), "last": spans[name][1].isoformat(),
                           "calls": f["calls"], "usd": f["usd"], "usd_per_call": f["usd_per_call"],
                           "cache_hit_pct": f["cache_hit_pct"], "saved_usd": f["saved_usd"],
                           "priced": s.unpriced < s.calls})
    model_rows.sort(key=lambda m: (-m["usd"], -m["calls"], m["model"]))
    return {"empty": since is None, "period": period, "burn": burn, "months": month_rows,
            "weeks": week_rows, "models": model_rows}


# The two silent rhythms, by the channel their turns are logged under
# (harness/steward_dreamer.py). Their rows are part of the main-brain figures
# too; this is the same spend, broken out.
_RHYTHM_CHANNELS = {"steward": "steward", "reflection": "dreamer"}


def _rhythms(rows, today, prices):
    """Spend per silent rhythm: {"steward": {...}, "dreamer": {...}}."""
    out = {name: {"calls": 0, "usd": 0.0, "usd_this_month": 0.0, "models": [], "last": None}
           for name in _RHYTHM_CHANNELS.values()}
    month = today.isoformat()[:7]
    for row in rows:
        name = _RHYTHM_CHANNELS.get(str(row.get("channel") or "").lower())
        day = _day(row.get("ts"))
        if name is None or day is None:
            continue
        tokens = tuple(int(_num(row.get(k))) for k in ("input", "cache_read", "cache_write", "output"))
        if _pre_cutover_gemini(row):
            tokens = (max(tokens[0] - tokens[1], 0),) + tokens[1:]
        cost = _cost(prices, row, tokens)
        usd = cost[0] if cost else 0.0
        slot = out[name]
        slot["calls"] += 1
        slot["usd"] += usd
        if day.isoformat()[:7] == month:
            slot["usd_this_month"] += usd
        model = str(row.get("model") or "unknown")
        if model not in slot["models"]:
            slot["models"].append(model)
        if slot["last"] is None or day.isoformat() > slot["last"]:
            slot["last"] = day.isoformat()
    for slot in out.values():
        slot["usd"], slot["usd_this_month"] = round(slot["usd"], 4), round(slot["usd_this_month"], 4)
    return out


def _drone(data_root):
    jobs = {}
    for row in _rows(Path(data_root) / "drone" / "ledger.jsonl"):
        job_id, event = row.get("job_id"), row.get("event")
        if not isinstance(job_id, str):
            continue
        if event == "start":
            jobs[job_id] = {"model": str(row.get("model") or "unknown"),
                            "venue": str(row.get("venue") or "dispatch"), "ended": False,
                            "passed": False, "steps": 0, "usd": 0.0}
        elif event == "end" and job_id in jobs:
            jobs[job_id].update(ended=True, passed=row.get("verdict") in _PASSED,
                                steps=int(_num(row.get("steps"))), usd=float(_num(row.get("usd"))))

    def tally(group):
        ended = [j for j in group if j["ended"]]
        usd = sum(j["usd"] for j in group)
        return {"jobs": len(group), "steps": sum(j["steps"] for j in group), "usd": round(usd, 4),
                "usd_per_job": _ratio(usd, len(group)),
                "pass_pct": _pct(sum(1 for j in ended if j["passed"]), len(ended))}

    def grouped(field, keep):
        names = sorted({j[field] for j in jobs.values()})
        rows = [dict({field: n}, **tally([j for j in jobs.values() if j[field] == n])) for n in names]
        rows.sort(key=lambda r: (-r["usd"], -r["jobs"], r[field]))
        return [{k: r[k] for k in (field,) + keep} for r in rows]

    whole = tally(list(jobs.values()))
    return {"jobs": whole["jobs"], "steps": whole["steps"], "usd": whole["usd"], "pass_pct": whole["pass_pct"],
            "venues": grouped("venue", ("jobs", "usd", "usd_per_job")),
            "models": grouped("model", ("jobs", "pass_pct", "usd", "usd_per_job", "steps"))}


def _adjudicator(data_root):
    folder = Path(data_root) / "memory" / "adjudicator"
    try:
        files = sorted(p for p in folder.glob("*.jsonl") if _day(p.stem))
    except OSError:
        return None
    modes, tiers, days = {}, {}, []
    for path in files:
        seen = False
        for row in _rows(path):
            if row.get("phase") != "preflight" or row.get("mode") not in _MODES:
                continue
            seen = True
            modes[row["mode"]] = modes.get(row["mode"], 0) + 1
            tier = str(row.get("tier") or "unknown")
            tiers[tier] = tiers.get(tier, 0) + 1
        if seen:
            days.append(path.stem)
    if not days:
        return None
    return {"evaluations": sum(modes.values()), "days": len(days), "since": days[0], "until": days[-1],
            "modes": modes, "tiers": tiers}


def _scars(root, today):
    """The scar tissue's vitals (harness/scars.py::scar_telemetry), or None.

    None when the tissue is clean AND no predicate has ever fired — a newborn
    body's page stays byte-identical. Read-only; a broken tissue never breaks
    the page."""
    try:
        from . import scars as _scar_tissue
        telemetry = _scar_tissue.scar_telemetry(Path(root), today=today)
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(telemetry, dict):
        return None
    if not telemetry.get("active_count") and not telemetry.get("fires_total"):
        return None
    return telemetry


def report(data_root, today=None) -> dict:
    """The economy view's figures for one data root. Never raises, never writes."""
    today = today if isinstance(today, date) else date.today()
    root = Path(data_root)
    try:
        prices, updated = _catalogue(root)
        ledger = list(_rows(root / "memory" / "cost_ledger.jsonl"))
        out = _main_brain(ledger, today, prices)
        out["rhythms"] = _rhythms(ledger, today, prices)
    except Exception:  # noqa: BLE001 - a ledger problem must never break the page
        updated, out = None, _main_brain([], today, {})
        out["rhythms"] = _rhythms([], today, {})
    out["basis"] = {"estimate": True, "catalogue_updated_at": updated}
    try:
        out["drone"] = _drone(root)
    except Exception:  # noqa: BLE001
        out["drone"] = {"jobs": 0, "steps": 0, "usd": 0.0, "pass_pct": 0.0, "venues": [], "models": []}
    try:
        out["adjudicator"] = _adjudicator(root)
    except Exception:  # noqa: BLE001
        out["adjudicator"] = None
    try:
        out["scars"] = _scars(root, today)
    except Exception:  # noqa: BLE001
        out["scars"] = None
    out["not_shown"] = list(NOT_SHOWN)
    return out
