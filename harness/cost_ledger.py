"""THE LIFETIME LEDGER — token counts kept on disk across wakings.

usage_totals lives and dies with the process. This ledger appends one JSON
line per API call to memory/cost_ledger.jsonl so the mind can answer "how much
have I used, today / this month / ever?" and the record travels with the mind.

TOKENS ONLY (THE HONEST TILL): no prices, no dollars. A brokered brain is a
flat subscription, a local brain is free, an unpriced brain has no honest
price. Money belongs to the price card, computed server-side for the current
brain — never guessed here.

Beyond the running sums the ledger also answers the RATE questions the
providers meter on: requests and tokens inside a sliding 60-second window
(right now, and the day's peaks), requests today, how much of today's prompt
was served from cache, and the largest prompt seen. Those are counts of what
was billed, never money.

Every function is defensive: a ledger failure must never affect a turn.
"""
import json
from datetime import date, datetime, time
from pathlib import Path

_LEDGER_NAME = "cost_ledger.jsonl"
_FIELDS = ("input", "cache_read", "cache_write", "output")

# The provider meter windows. Requests/tokens are counted in the 60 seconds
# ending at the instant asked about — "now" for the live rate, each call for
# the day's peaks. Both ends are inclusive.
_WINDOW_SECONDS = 60.0

# Ceiling defaults used when the body has not measured the brain itself.
_GEMINI_CONTEXT = 1048576
_DEFAULT_CONTEXT = 200000
_OUTPUT_LIMIT = 32768
_RPM_LIMIT = 150
_TPM_LIMIT = 2000000
_RPD_LIMIT = 10000
_TIER = "standard"

_DAY_END = time(23, 59, 59)


def _ledger_path(memory_dir):
    return Path(memory_dir) / _LEDGER_NAME


def _as_int(value):
    try:
        if value is None:
            return 0
        return int(value)
    except Exception:
        return 0


def _zero():
    return {"input": 0, "cache_read": 0, "cache_write": 0, "output": 0, "calls": 0}


def is_cold(cache_write, cache_read) -> bool:
    """True only on a call that WROTE the prefix it should have READ.

    A cold start is ``cache_write > 0`` with ``cache_read == 0``: the provider
    built the cache instead of hitting it. A read (warm), or a no-op call, is
    not cold. Both arguments pass through ``_as_int`` so junk (None, strings)
    is treated as 0 and never raises — junk yields ``False``, not a cold claim.
    """
    return _as_int(cache_write) > 0 and _as_int(cache_read) == 0


def record(memory_dir, model, provider, usage, channel=None, corridor=None,
           prefix_fp=None, cold=None, fallback: bool = False,
           cache_write_1h=None):
    """Append ONE JSON line for this call. Never raises.

    When ``channel`` / ``corridor`` are given (non-empty), the row gains those
    string keys so the ledger can say whose spend it was. When they are not
    given the keys are ABSENT — old rows and old callers are unchanged.

    ``prefix_fp`` / ``cold`` follow the same optional-key rule: present only
    when supplied, ABSENT otherwise (so old rows and the council caller stay
    byte-identical). ``cold=False`` is a supplied value and IS written; only
    ``None`` omits the key. summary()/breakdown() ignore both fields entirely.
    """
    try:
        row = {
            "ts": datetime.now().isoformat(timespec="seconds"),
            "model": model,
            "provider": provider,
        }
        for field in _FIELDS:
            row[field] = _as_int((usage or {}).get(field) if isinstance(usage, dict)
                                 else getattr(usage, field, None))
        if cache_write_1h is not None:   # the share of cache_write billed at the 1-hour rate
            row["cache_write_1h"] = _as_int(cache_write_1h)
        if channel:
            row["channel"] = str(channel)
        if corridor:
            row["corridor"] = str(corridor)
        if prefix_fp is not None:
            row["prefix_fp"] = str(prefix_fp)
        if cold is not None:
            row["cold"] = bool(cold)
        if fallback:
            row["fallback"] = True   # only when the call ran on a demoted rung
        path = _ledger_path(memory_dir)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row) + "\n")
    except Exception:
        pass


def record_response(memory_dir, model, provider, response, channel):
    """Ledger a side call (not the agent's turn loop) from its raw response.

    Reads the provider's Anthropic-shaped ``response.usage`` the same way
    ``Agent._log_usage`` does, but touches nothing on the agent: the context
    meter and ``last_usage`` stay the turn's own. Never raises.
    """
    try:
        usage = getattr(response, "usage", None)
        if usage is None or memory_dir is None:
            return
        creation = getattr(usage, "cache_creation", None)
        record(memory_dir, model, provider, {
            "input": getattr(usage, "input_tokens", 0),
            "cache_read": getattr(usage, "cache_read_input_tokens", 0),
            "cache_write": getattr(usage, "cache_creation_input_tokens", 0),
            "output": getattr(usage, "output_tokens", 0),
        }, channel=channel,
            cache_write_1h=getattr(creation, "ephemeral_1h_input_tokens", None))
    except Exception:
        pass

def recent(memory_dir, n=50):
    """The newest ``n`` calls, newest first, one dict per call.

    Each row carries ``ts``, ``model``, ``provider``, the four token counts as
    ints, ``channel`` (None when the row has none) and ``cold`` (the stored
    flag, else derived as ``is_cold`` derives it). Unreadable lines are
    skipped; no ledger, or an ``n`` that is not a positive number → ``[]``.
    Never raises. Tokens only, no money.
    """
    try:
        n = int(n)
        if n <= 0:
            return []
        text = _ledger_path(memory_dir).read_text(encoding="utf-8")
    except Exception:
        return []
    rows = []
    for line in reversed(text.splitlines()):
        try:
            row = json.loads(line)
        except Exception:
            continue
        if not isinstance(row, dict):
            continue
        out = {"ts": row.get("ts"), "model": row.get("model"),
               "provider": row.get("provider")}
        for field in _FIELDS:
            out[field] = _as_int(row.get(field))
        out["channel"] = row.get("channel") or None
        cold = row.get("cold")
        out["cold"] = cold if isinstance(cold, bool) else is_cold(
            out["cache_write"], out["cache_read"])
        rows.append(out)
        if len(rows) == n:
            break
    return rows


def breakdown(memory_dir):
    """Token totals grouped by (month, provider, model, channel, corridor).

    Returns a list of dicts, one per group, each with ``month`` ("YYYY-MM"),
    ``provider``, ``model``, ``channel``, ``corridor`` (missing → "untagged"),
    and summed ``input``, ``cache_read``, ``cache_write``, ``output``, ``calls``.
    Sorted by (month, provider, model, channel, corridor). Bad lines skipped;
    no ledger → ``[]``; never raises. Tokens only, no money.
    """
    try:
        path = _ledger_path(memory_dir)
        try:
            text = path.read_text(encoding="utf-8")
        except Exception:
            return []
        groups = {}
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except Exception:
                continue
            if not isinstance(row, dict):
                continue
            ts = row.get("ts")
            if not isinstance(ts, str) or len(ts) < 7:
                continue
            month = ts[:7]
            channel = row.get("channel") or "untagged"
            corridor = row.get("corridor") or "untagged"
            key = (month, row.get("provider"), row.get("model"),
                   str(channel), str(corridor))
            group = groups.get(key)
            if group is None:
                group = groups[key] = {
                    "month": month,
                    "provider": row.get("provider"),
                    "model": row.get("model"),
                    "channel": str(channel),
                    "corridor": str(corridor),
                    "input": 0, "cache_read": 0, "cache_write": 0,
                    "output": 0, "calls": 0,
                }
            for field in _FIELDS:
                group[field] += _as_int(row.get(field))
            group["calls"] += 1
        return [groups[k] for k in sorted(groups, key=lambda k: (
            k[0], str(k[1]), str(k[2]), k[3], k[4]))]
    except Exception:
        return []


def _moment(ts):
    """The instant a row's ``ts`` names, or None when it cannot be read.

    Rows are written naive and second-precise; anything else (a bare date, a
    zone suffix, junk) either parses after a light normalisation or is simply
    left out of the rate windows — it never raises, and it still counts in the
    day/month/lifetime sums, which only look at the date part.
    """
    try:
        stamp = datetime.fromisoformat(ts)
    except Exception:
        return None
    if stamp.tzinfo is not None:
        try:
            stamp = stamp.astimezone().replace(tzinfo=None)
        except Exception:
            stamp = stamp.replace(tzinfo=None)
    return stamp


def _now(today):
    """The instant the rolling windows end at.

    A ``datetime`` argument is taken as "now" itself (so a caller may replay a
    moment); a date still in progress ends at the wall clock; a past date ends
    at the close of that day.
    """
    if isinstance(today, datetime):
        return today.replace(tzinfo=None) if today.tzinfo is not None else today
    day = today or date.today()
    if day == date.today():
        return datetime.now()
    return datetime.combine(day, _DAY_END)


def _window_ending(times, weights, end):
    """(calls, tokens) in the 60 seconds ending at ``end``, on sorted ``times``."""
    calls = total = 0
    for index in range(len(times) - 1, -1, -1):
        delta = (end - times[index]).total_seconds()
        if delta < 0 or delta > _WINDOW_SECONDS:
            break                      # sorted: everything earlier is further away
        calls += 1
        total += weights[index]
    return calls, total


def _rates(rows, now):
    """Rolling 60s rates, today's peaks, and today's prompt/cache figures.

    ``rows`` holds (moment, tokens, prompt, cached) for today's calls, one per
    call; ``tokens`` is everything the call moved, ``prompt`` the tokens it
    presented (input + cache reads + cache writes), ``cached`` the share of
    that prompt the provider served from its cache. Never raises.
    """
    try:
        rows = sorted(rows, key=lambda row: row[0])
        times = [row[0] for row in rows]
        tokens = [row[1] for row in rows]
        prompts = [row[2] for row in rows]
        cached = [row[3] for row in rows]
        rpm, tpm = _window_ending(times, tokens, now)
        peak_rpm, peak_tpm = rpm, tpm
        for index, end in enumerate(times):
            calls, total = 1, tokens[index]
            back = index - 1
            while back >= 0 and (end - times[back]).total_seconds() <= _WINDOW_SECONDS:
                calls += 1
                total += tokens[back]
                back -= 1
            peak_rpm = max(peak_rpm, calls)
            peak_tpm = max(peak_tpm, total)
        prompt_total = sum(prompts)
        return {
            "rpm_60s": rpm,
            "tpm_60s": tpm,
            "peak_rpm_today": peak_rpm,
            "peak_tpm_today": peak_tpm,
            "rpd_today": len(times),
            "cache_hit_pct_today": (round(100.0 * sum(cached) / prompt_total, 1)
                                    if prompt_total else 0.0),
            "max_prompt_today": max(prompts) if prompts else 0,
        }
    except Exception:
        return _no_rates()


def _no_rates():
    """The rate block when there is nothing (or nothing readable) to count."""
    return {"rpm_60s": 0, "tpm_60s": 0, "peak_rpm_today": 0, "peak_tpm_today": 0,
            "rpd_today": 0, "cache_hit_pct_today": 0.0, "max_prompt_today": 0}


def _limits(model, context_window):
    """The active brain's ceilings, and how to read them.

    ``context_window`` is whatever the body measured; when it has none, the
    brain's family decides the default (Gemini's long window, else the usual
    one). The rest are the standard tier's published meters. Counts and names
    only — no money is guessed here.
    """
    window = _as_int(context_window)
    if not window:
        window = (_GEMINI_CONTEXT if "gemini" in str(model or "").lower()
                  else _DEFAULT_CONTEXT)
    return {
        "context_window": window,
        "output_limit": _OUTPUT_LIMIT,
        "rpm_limit": _RPM_LIMIT,
        "tpm_limit": _TPM_LIMIT,
        "rpd_limit": _RPD_LIMIT,
        "tier": _TIER,
    }


def _scan(memory_dir, day_iso):
    """Sum every readable row; also collect today's calls for the rate windows."""
    day, month, lifetime = _zero(), _zero(), _zero()
    since, rows = None, []
    try:
        text = _ledger_path(memory_dir).read_text(encoding="utf-8")
    except Exception:
        text = ""
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except Exception:
            continue
        if not isinstance(row, dict):
            continue
        ts = row.get("ts")
        if not isinstance(ts, str) or len(ts) < 10:
            continue
        stamp = ts[:10]
        if since is None or stamp < since:
            since = stamp
        counts = {f: _as_int(row.get(f)) for f in _FIELDS}
        for field in _FIELDS:
            lifetime[field] += counts[field]
        lifetime["calls"] += 1
        if stamp == day_iso:
            for field in _FIELDS:
                day[field] += counts[field]
            day["calls"] += 1
            moment = _moment(ts)
            if moment is not None:
                prompt = counts["input"] + counts["cache_read"] + counts["cache_write"]
                rows.append((moment, prompt + counts["output"], prompt,
                             counts["cache_read"]))
        if stamp[:7] == day_iso[:7]:
            for field in _FIELDS:
                month[field] += counts[field]
            month["calls"] += 1
    return {"day": day, "month": month, "lifetime": lifetime, "since": since}, rows


def summary(memory_dir, today=None, model=None, context_window=None):
    """Return the ledger's sums plus today's rates and the brain's limits.

    ``{"day", "month", "lifetime", "since"}`` are the running token sums, as
    always. ``rates`` adds the rolling 60-second request/token counts (a
    sliding window ending now, and at each call for today's peaks), requests
    today, the share of today's prompt served from cache, and the largest
    prompt seen today. ``limits`` adds the active brain's ceilings, defaulting
    by family when the body has not measured the window. Never raises.
    """
    try:
        now = _now(today)
        sums, rows = _scan(memory_dir, now.date().isoformat())
        return {
            "day": sums["day"],
            "month": sums["month"],
            "lifetime": sums["lifetime"],
            "since": sums["since"],
            "rates": _rates(rows, now),
            "limits": _limits(model, context_window),
        }
    except Exception:
        return {"day": _zero(), "month": _zero(), "lifetime": _zero(),
                "since": None, "rates": _no_rates(),
                "limits": _limits(model, context_window)}
