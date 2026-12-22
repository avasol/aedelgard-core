"""THE WORKER DRONE — slice 3b: qualification, the mind's tool, /drone setup.

The glue between the picker (3a), the room (2) and the mind. Keys are read from
the /keys ring through an injected resolver; they never pass through chat, the
tool input, or the ledger.
"""
from __future__ import annotations

import inspect
import json
import logging
import os
import re
import shlex
import shutil
import sys
import tempfile
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

from . import drone_brief, drone_room, drone_setup, runtime, assignments, drone_tide
from . import adjudicator, scars
from .safety import classify_command

__all__ = ["configure", "state", "qualify", "dispatch", "footwork", "mission_nudge",
           "FOOTWORK_TOOL_DEFINITION", "price_for", "health",
           "activity_snapshot", "mark_delivered", "brief", "record_progress", "tide"]

log = logging.getLogger(__name__)

# Module-level configuration, set by the Tower at startup (or by tests).
_config = None

# Background jobs alive, keyed by job id (slice 5, THE BELL).
_running = {}
_running_lock = threading.Lock()

# Waiting completion markers known to memory, as job ids (slice 3, the light).
# Kept in step with disk: seeded when the service is configured, added when a
# marker publish succeeds, discarded when the bell delivers or quarantines it.
# ``_waiting_lock`` is the common lock that serializes reseed scans and
# replacements with marker publication and delivery mutations.
_waiting = set()
_waiting_lock = threading.Lock()

# The catalogue says "google"; the keyring slot is "gemini" (SPEC_key_health §5).
_SLOT_ALIASES = {"google": "gemini"}

# A convoy name (SPEC_convoy): a short, shell-safe token.
_CONVOY_RE = re.compile(r"^[A-Za-z0-9_-]{1,40}$")

# What one drone job may spend, in USD: the cap when the dispatcher names none,
# and the most a dispatcher may ask for. The job stops when it reaches its cap
# (drone_room). The Tower shows these two numbers (harness/workspace_live.py).
DEFAULT_MAX_USD = 2.00
MAX_USD_CEILING = 5.00

# Unconstricted Low-Impact Drone Law (2026-11-19): default/ceiling steps for Venue 1.
DEFAULT_MAX_STEPS = 100
MAX_STEPS_CEILING = 200



def _slot_for(source):
    """Map a catalogue source to its keyring slot (google -> gemini)."""
    return _SLOT_ALIASES.get(source, source)

# The real sandbox probe is cached once per process (never when an override is
# supplied). ``None`` means "not probed yet".
_probe_cache = None


def _default_runner_factory(kind, home, ro_binds, forbidden):
    data_root = _config["data_root"] if _config else None
    ledger_path = os.path.join(data_root, "drone_grants.json") if data_root else None
    return drone_room.make_runner(kind, home, 600, ro_binds=ro_binds,
                                  forbidden=forbidden, ledger_path=ledger_path)


def configure(data_root, key_for, platform=None, home=None, transport=None,
              sandbox_override=None, runner_factory=None, catalogue_row=None,
              auto_runtime=False, ask_consent=None):
    """Configure the drone service. ``configure(None, ...)`` resets it."""
    global _config
    if data_root is None:
        _config = None
        with _waiting_lock:
            _waiting.clear()
        assignments.configure(None)
        return
    _config = {
        "data_root": str(data_root),
        "key_for": key_for,
        "platform": platform or sys.platform,
        "home": home or os.path.expanduser("~"),
        "transport": transport,
        "sandbox_override": sandbox_override,
        "runner_factory": runner_factory or _default_runner_factory,
        "catalogue_row": catalogue_row,
        "auto_runtime": auto_runtime,
        "ask_consent": ask_consent,
    }
    _seed_waiting()
    assignments.configure(os.path.join(_config["data_root"], "assignments"))


def _catalogue_row(source, model):
    """The Aedelsten catalogue row for a model, or None when unknown."""
    if _config is None:
        return None
    lookup = _config.get("catalogue_row")
    if not callable(lookup):
        return None
    try:
        return lookup(source, model)
    except Exception:
        return None


def _positive(value):
    """A positive number, or None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)) and value > 0:
        return float(value)
    return None


def price_for(row):
    """A ``price(usage) -> usd`` callable from a catalogue row, or None.

    Needs positive ``cost.input_per_1m`` AND ``cost.output_per_1m``.
    """
    cost = (row or {}).get("cost") if isinstance(row, dict) else None
    if not isinstance(cost, dict):
        return None
    inp = _positive(cost.get("input_per_1m"))
    out = _positive(cost.get("output_per_1m"))
    if inp is None or out is None:
        return None
    cached_rate = _positive(cost.get("cached_input_per_1m")) or inp
    step = row.get("context_step") or (row.get("cost_ladder") or {}).get("context_step") or {}
    above = _positive(step.get("above_tokens"))
    long_in = _positive(step.get("input_per_1m")) or inp
    long_rates = (long_in, _positive(step.get("cached_input_per_1m")) or cached_rate * long_in / inp,
                  _positive(step.get("output_per_1m")) or out)

    def price(usage):
        usage = usage or {}
        prompt = usage.get("prompt_tokens") or 0
        completion = usage.get("completion_tokens") or 0
        details = usage.get("prompt_tokens_details") or {}
        cached = details.get("cached_tokens") or 0
        try:
            prompt = float(prompt)
            completion = float(completion)
            cached = float(cached)
        except (TypeError, ValueError):
            return 0.0
        uncached = max(0.0, prompt - cached)
        p_in, p_read, p_out = long_rates if above and prompt > above else (inp, cached_rate, out)
        return (uncached * p_in + cached * p_read + completion * p_out) / 1_000_000.0

    return price


def health(source, model):
    """The health of a selection: ok | retired | unpriced | unknown | local.

    A local model is not in the Aedelsten catalogue and costs nothing per
    token, so it is "local", never "unknown" (which offers a cloud pick)."""
    if _slot_for(source) == "local":
        return "local"
    row = _catalogue_row(source, model)
    if row is None:
        return "unknown"
    if row.get("status") not in (None, "active"):
        return "retired"
    if price_for(row) is None:
        return "unpriced"
    return "ok"


def _store():
    return drone_setup.QualificationStore(
        os.path.join(_config["data_root"], "drone_state.json"))


def generation():
    """A cheap token that changes whenever drone_state.json changes on disk.

    ``None`` when the service is unconfigured or the file is absent; any
    ``OSError`` is swallowed and reported as ``None``.
    """
    if _config is None:
        return None
    path = os.path.join(_config["data_root"], "drone_state.json")
    try:
        st = os.stat(path)
    except OSError:
        return None
    return (st.st_mtime_ns, st.st_size)


def done_dir():
    """The directory of completion markers, or None when unconfigured."""
    if _config is None:
        return None
    return os.path.join(_config["data_root"], "drone", "done")


def brief(job_id):
    """The stored brief record for a job, or None when unconfigured/missing."""
    if _config is None:
        return None
    return drone_brief.load(os.path.join(_config["data_root"], "drone"), job_id)


def recent_briefs(limit=20):
    """The newest stored briefs for the Tower list; ``[]`` when unconfigured."""
    if _config is None:
        return []
    return drone_brief.recent(os.path.join(_config["data_root"], "drone"), limit)


def _running_dir():
    """The durable running-ledger directory, or None when unconfigured."""
    if _config is None:
        return None
    return os.path.join(_config["data_root"], "drone", "running")


def _verdict_recorded(job_id):
    """True when a completion marker exists anywhere the bell keeps it.

    A marker is durable evidence the job ended, whether it is still waiting in
    done/, claimed by a running bell tick in done/inflight/, or already
    delivered in done/delivered/. A running ledger beside such a marker is
    merely stale.
    """
    d = done_dir()
    if not d:
        return False
    for sub in ("", "inflight", "delivered"):
        path = (os.path.join(d, f"{job_id}.json") if not sub
                else os.path.join(d, sub, f"{job_id}.json"))
        if os.path.exists(path):
            return True
    return False


def _write_running_ledger(job_id, model, task, convoy=None, max_steps=None,
                          max_usd=None):
    """Durably record a background job as in-flight. NEVER blocks dispatch."""
    d = _running_dir()
    if not d:
        return
    try:
        os.makedirs(d, exist_ok=True)
        started_at = datetime.now(timezone.utc).isoformat()
        payload = {
            "id": job_id,
            "model": model,
            "task": (task or "")[:200],
            "started_at": started_at,
            "convoy": convoy,
            "max_steps": max_steps,
            "max_usd": max_usd,
            "steps": 0,
            "last_activity_at": started_at,
        }
        tmp = os.path.join(d, f"{job_id}.json.tmp")
        final = os.path.join(d, f"{job_id}.json")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(payload, fh)
        os.replace(tmp, final)
    except OSError as exc:
        log.warning(f"Drone running ledger could not record {job_id}: {exc}")


def record_progress(job_id, info):
    """Rewrite a live job's running-ledger entry with its latest progress.

    Keeps every existing field, updates ``steps``/``usd``/``last_tool`` from
    ``info`` and stamps ``last_activity_at`` (UTC ISO). It never creates a
    missing file (an ended job stays ended), is a no-op when unconfigured, and
    NEVER raises.
    """
    try:
        d = _running_dir()
        if not d:
            return
        path = os.path.join(d, f"{job_id}.json")
        if not os.path.isfile(path):
            return
        with open(path, encoding="utf-8") as fh:
            payload = json.load(fh)
        if not isinstance(payload, dict):
            return
        if isinstance(info, dict):
            payload["steps"] = info.get("steps")
            payload["usd"] = info.get("usd")
            payload["last_tool"] = info.get("last_tool")
        payload["last_activity_at"] = datetime.now(timezone.utc).isoformat()
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(payload, fh)
        os.replace(tmp, path)
    except Exception as exc:
        log.warning(f"Drone progress record failed for {job_id}: {exc}")


def _remove_running_ledger(job_id):
    """Clear a job's ledger entry; a missing file or any OSError is fine."""
    d = _running_dir()
    if not d:
        return
    try:
        os.remove(os.path.join(d, f"{job_id}.json"))
    except OSError:
        pass


def sweep_lost_jobs() -> list[str]:
    """Turn durable running-ledger entries with no live thread and no verdict
    into synthesized 'lost' markers, so the bell still rings for a job the
    process lost. Returns the ids declared lost, sorted. NEVER raises.
    """
    d = _running_dir()
    if not d or not os.path.isdir(d):
        return []
    try:
        names = sorted(os.listdir(d))
    except OSError:
        return []
    dd = done_dir()
    lost = []
    for name in names:
        if not name.endswith(".json"):
            continue
        path = os.path.join(d, name)
        if not os.path.isfile(path):
            continue
        job_id = name[:-5]
        model = ""
        convoy = None
        try:
            with open(path, encoding="utf-8") as fh:
                ledger = json.load(fh)
            if not isinstance(ledger, dict):
                raise ValueError("ledger is not an object")
            model = ledger.get("model") or ""
            convoy = ledger.get("convoy")
        except Exception as exc:
            # An unreadable ledger is set aside, never declared lost with
            # garbage data, and never crashes the tick.
            log.warning(f"Drone sweep set aside unreadable ledger {name}: {exc}")
            try:
                os.replace(path, path + ".bad")
            except OSError:
                try:
                    os.remove(path)
                except OSError:
                    pass
            continue
        with _running_lock:
            if job_id in _running:
                # A live thread on THIS process still owns the job.
                continue
        if dd and _verdict_recorded(job_id):
            # The verdict already exists (waiting, claimed, or delivered): the
            # ledger entry is merely stale.
            try:
                os.remove(path)
            except OSError:
                pass
            continue
        text = (f"Drone job {job_id} produced no verdict: the body restarted, "
                "or the worker died before it finished. The job did not complete "
                "and nothing was applied.")
        try:
            _write_marker(job_id, model, None, text, verdict="lost", convoy=convoy)
        except Exception as exc:
            log.warning(f"Drone sweep could not mark {job_id} lost: {exc}")
            continue
        try:
            os.remove(path)
        except OSError:
            pass
        lost.append(job_id)
    return sorted(lost)


def convoy_running(convoy):
    """Sorted ids of running-ledger entries whose ``convoy`` equals ``convoy``.

    NEVER raises; ``[]`` when the service is unconfigured or the ledger is
    unreadable. A ``None`` convoy never matches.
    """
    try:
        if convoy is None:
            return []
        d = _running_dir()
        if not d or not os.path.isdir(d):
            return []
        ids = []
        for name in os.listdir(d):
            if not name.endswith(".json"):
                continue
            path = os.path.join(d, name)
            if not os.path.isfile(path):
                continue
            try:
                with open(path, encoding="utf-8") as fh:
                    ledger = json.load(fh)
            except Exception:
                continue
            if isinstance(ledger, dict) and ledger.get("convoy") == convoy:
                ids.append(name[:-5])
        return sorted(ids)
    except Exception:
        return []


def _parse_ended_at(value):
    """An aware UTC datetime from an ISO ``ended_at``, or None when unparseable."""
    if not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value)
    except (ValueError, TypeError):
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _convoy_deadline(deadline):
    """The hold deadline in seconds: arg, else env, else 2700."""
    if deadline is not None:
        try:
            return float(deadline)
        except (TypeError, ValueError):
            pass
    raw = os.environ.get("AEDELGARD_CONVOY_DEADLINE_S")
    if raw is not None:
        try:
            return float(raw)
        except (TypeError, ValueError):
            pass
    return 2700.0


def held_markers(markers, now=None, deadline=None):
    """Ids of markers the bell must hold back this tick.

    A marker is held when it has a convoy, that convoy is still running, and
    the OLDEST ``ended_at`` among the given markers of that convoy is younger
    than the deadline. An unparseable ``ended_at`` counts as expired. NEVER
    raises; returns an empty set on any failure.
    """
    try:
        if not markers:
            return set()
        if now is None:
            now = datetime.now(timezone.utc)
        elif now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        limit = _convoy_deadline(deadline)
        groups = {}
        for marker in markers:
            if not isinstance(marker, dict):
                continue
            convoy = marker.get("convoy")
            if not convoy:
                continue
            groups.setdefault(convoy, []).append(marker)
        held = set()
        for convoy, group in groups.items():
            if not convoy_running(convoy):
                continue
            oldest = None
            for marker in group:
                dt = _parse_ended_at(marker.get("ended_at"))
                if dt is None:
                    continue
                if oldest is None or dt < oldest:
                    oldest = dt
            if oldest is None:
                continue  # every ended_at unparseable: expired
            if (now - oldest).total_seconds() < limit:
                for marker in group:
                    if _parse_ended_at(marker.get("ended_at")) is None:
                        continue
                    jid = marker.get("id")
                    if jid is not None:
                        held.add(jid)
        return held
    except Exception:
        return set()


def _sandbox():
    """The sandbox policy AND a passing real probe (cached per process)."""
    global _probe_cache
    cfg = _config
    # ONE PYTHON: with no checked runtime there is nothing to run a job on, so
    # nothing is probed and the answer names the remedy.
    if not runtime.interpreter(cfg["data_root"]):
        override = cfg["sandbox_override"] or {}
        kind = override.get("kind")
        if not override:
            kind = drone_setup.sandbox_policy(cfg["platform"]).get("kind")
        return {
            "available": False,
            "kind": kind,
            "reason": "no_runtime",
            "remedy": "No checked Python is installed yet; run /drone setup "
                      "(it installs the runtime) before dispatching a job.",
        }
    if cfg["sandbox_override"] is not None:
        return dict(cfg["sandbox_override"])
    if _probe_cache is None:
        policy = drone_setup.sandbox_policy(cfg["platform"])
        if not policy.get("available"):
            _probe_cache = policy
        else:
            interp = runtime.interpreter(cfg["data_root"])
            ro_binds = []
            if interp:
                root = runtime.version_dir(cfg["data_root"])
                if root is None:
                    root = Path(interp).parents[2]
                ro_binds = [str(root)]
            probe = drone_room.probe_sandbox(
                policy["kind"], cfg["home"],
                ledger_path=(os.path.join(cfg["data_root"], "drone_grants.json")
                             if policy["kind"] == "appcontainer" else None),
                interpreter=interp, ro_binds=ro_binds)
            if probe.get("ok"):
                _probe_cache = policy
            else:
                return {
                    "available": False,
                    "kind": policy.get("kind"),
                    "reason": "sandbox_probe_failed",
                    "remedy": probe.get("remedy", ""),
                }
    return dict(_probe_cache)


def _waiting_count():
    """Undelivered completion markers (done/*.json, not subfolders)."""
    d = done_dir()
    if not d or not os.path.isdir(d):
        return 0
    try:
        return sum(1 for name in os.listdir(d)
                   if name.endswith(".json") and os.path.isfile(os.path.join(d, name)))
    except OSError:
        return 0


def _collect_waiting(directory):
    """Add every marker id in ``directory`` to the waiting set (caller holds the lock)."""
    try:
        names = os.listdir(directory)
    except OSError:
        return
    for name in names:
        if not name.endswith(".json"):
            continue
        if os.path.isfile(os.path.join(directory, name)):
            _waiting.add(name[:-5])


def _seed_waiting():
    """Rebuild the in-memory waiting set from the markers still on disk.

    The scan (done/*.json plus done/inflight/*.json, never delivered/ or bad/)
    and the replacement of the set both run under the common lock, so a marker
    published or delivered concurrently is never erased by this stale snapshot —
    the marker and the reseed simply serialize on the one lock.
    """
    d = done_dir()
    with _waiting_lock:
        _waiting.clear()
        if not d or not os.path.isdir(d):
            return
        _collect_waiting(d)
        inflight = os.path.join(d, "inflight")
        if os.path.isdir(inflight):
            _collect_waiting(inflight)


def mark_delivered(job_id):
    """Forget a waiting marker; idempotent, and never touches disk.

    The bell calls this once a marker has been delivered or quarantined. A
    repeat call (or one for an id that was never waiting) is a harmless no-op.
    """
    with _waiting_lock:
        _waiting.discard(job_id)


def pending_ids():
    """Ids of drone jobs still out: running, or done with a marker not yet delivered.

    Each lock is taken for a set copy only, never across a wait."""
    with _running_lock:
        ids = set(_running)
    with _waiting_lock:
        ids |= _waiting
    return frozenset(ids)


def activity_snapshot():
    """The cheap, memory-only activity signal for /api/activity.

    ``running`` is the live background-job map, ``waiting`` the id set kept in
    step with the completion markers. Nothing here touches disk, the keyring,
    the catalogue or the sandbox, so the Tower can poll it freely.
    """
    with _running_lock:
        running = len(_running)
    with _waiting_lock:
        waiting = len(_waiting)
    return {"running": running, "waiting": waiting}


def tide(now=None):
    """The TIDE snapshot for the Tower: from disk when configured, else empty.

    ``phases`` come from the in-memory assignment projection, so a marker under
    review is drawn as such. NEVER raises; an unconfigured or failing body
    answers with an empty snapshot.
    """
    try:
        if _config is None:
            return drone_tide.snapshot([], [], now=now)
        phases = {}
        try:
            for record in assignments.projection():
                phases[record["id"]] = record["phase"]
        except Exception:
            phases = {}
        return drone_tide.read(_config["data_root"], now=now, phases=phases)
    except Exception as exc:
        log.warning(f"Drone tide snapshot failed: {exc}")
        try:
            return drone_tide.snapshot([], [], now=now)
        except Exception:
            return {"now": None, "at_work": 0, "stalled": 0, "stall_s": 900,
                    "deadline_s": 2700, "groups": []}


def selected_endpoint():
    """``(source, base_url)`` of the selected drone, or None. Never raises."""
    try:
        selected = _store().selected() if _config is not None else None
        if not selected:
            return None
        source = selected["source"]
        entry = _config["key_for"](_slot_for(source))
        return source, drone_room.base_url_for(_slot_for(source), entry)
    except Exception:
        return None


def state():
    """The drone's current state: selection, qualification, sandbox."""
    if _config is None:
        return {
            "selected": None,
            "qualified": False,
            "keyed": False,
            "sandbox": {"available": False, "kind": None,
                        "reason": "not_configured",
                        "remedy": "The drone service is not configured."},
            "health": None,
            "running": 0,
            "waiting": 0,
        }
    store = _store()
    selected = store.selected()
    qualified = False
    keyed = False
    if selected:
        qualified = store.is_qualified(selected["source"], selected["model"])
        try:
            entry = _config["key_for"](_slot_for(selected["source"]))
            keyed = drone_setup.credential_ready(_slot_for(selected["source"]), entry)
        except Exception:
            keyed = False
    with _running_lock:
        running = len(_running)
    return {"selected": selected, "qualified": qualified, "keyed": keyed,
            "words": _words(selected),
            "sandbox": _sandbox(),
            "health": health(selected["source"], selected["model"]) if selected else None,
            "running": running, "waiting": _waiting_count()}


def _words(selected):
    """Where the drone sends words (harness/word_route.py); None with no drone."""
    if not selected:
        return None
    from harness import word_route
    try:
        slot = _slot_for(selected["source"])
        return word_route.where(drone_room.base_url_for(slot, _config["key_for"](slot)))
    except Exception:
        return word_route.where("")


# ── qualification probes ───────────────────────────────────────────────────

def _list_models(source, entry):
    """GET <base>/models; 401/403 -> KeyRejected; ids with models/ stripped."""
    import httpx

    base = drone_setup.require_base_url(_slot_for(source),
                                        drone_room.base_url_for(_slot_for(source), entry))
    url = base.rstrip("/") + "/models"
    key = (entry or {}).get("key", "")
    headers = {"Authorization": f"Bearer {key}"}
    if source == "anthropic":
        headers["x-api-key"] = key
        headers["anthropic-version"] = "2023-06-01"
    client = httpx.Client(transport=_config["transport"])
    try:
        resp = client.get(url, headers=headers)
    except httpx.HTTPError as exc:
        raise RuntimeError(f"network: {exc}")
    if resp.status_code in (401, 403):
        raise drone_setup.KeyRejected(f"http {resp.status_code}")
    if resp.status_code >= 400:
        raise RuntimeError(f"http {resp.status_code}")
    data = resp.json()
    ids = []
    for row in data.get("data", []) or []:
        mid = row.get("id") if isinstance(row, dict) else None
        if not mid:
            continue
        if mid.startswith("models/"):
            mid = mid[len("models/"):]
        ids.append(mid)
    return ids


_ADD_TOOL = {
    "type": "function",
    "function": {
        "name": "add",
        "description": "Add two numbers.",
        "parameters": {
            "type": "object",
            "properties": {"a": {"type": "number"}, "b": {"type": "number"}},
            "required": ["a", "b"],
        },
    },
}


def _probe_tool_call(source, entry, model):
    """One chat with a single add(a, b) tool; passes only on a correct call."""
    base = drone_setup.require_base_url(_slot_for(source),
                                        drone_room.base_url_for(_slot_for(source), entry))
    chat = drone_room.openai_chat(base, (entry or {}).get("key", ""), model,
                                  transport=_config["transport"])
    messages = [{"role": "user",
                 "content": "Call the add tool with a=2 and b=3."}]
    reply = chat(messages, [_ADD_TOOL])
    calls = (reply.get("message") or {}).get("tool_calls") or []
    if not calls:
        return False
    fn = calls[0].get("function", {}) or {}
    if fn.get("name") != "add":
        return False
    try:
        args = json.loads(fn.get("arguments") or "{}")
    except (ValueError, TypeError):
        return False
    return args.get("a") == 2 and args.get("b") == 3


_TRIAL_CALC = "def add(a, b):\n    return a - b\n"
_TRIAL_CHECK = "from calc import add\nassert add(2, 3) == 5\nprint('ok')\n"


def _runtime_facts(data_root) -> dict:
    """The job keys the ledger's ``start`` event needs (runtime/interpreter/pin)."""
    facts = runtime.current(data_root) or {}
    return {
        "runtime": facts.get("version"),
        "interpreter_path": facts.get("interpreter"),
        "pin": facts.get("pin"),
    }


def _run_trial(source, entry, model):
    """Run a built-in trial job: fix calc.py so check_calc.py passes."""
    if not runtime.interpreter(_config["data_root"]):
        # ONE PYTHON: the trial runs only on the checked runtime.
        return {"verdict": "skipped"}
    test_cmd = ["python", "check_calc.py"]
    tmp = tempfile.mkdtemp(prefix="drone-trial-")
    try:
        with open(os.path.join(tmp, "calc.py"), "w", encoding="utf-8") as fh:
            fh.write(_TRIAL_CALC)
        with open(os.path.join(tmp, "check_calc.py"), "w", encoding="utf-8") as fh:
            fh.write(_TRIAL_CHECK)
        base = drone_setup.require_base_url(_slot_for(source),
                                            drone_room.base_url_for(_slot_for(source), entry))
        chat = drone_room.openai_chat(base, (entry or {}).get("key", ""), model,
                                      transport=_config["transport"])
        sandbox = _sandbox()
        resolved, kind, binds = runtime.resolve_test_cmd(_config["data_root"], tmp, test_cmd)
        ro_binds = with_eye_binds(binds)
        forbidden = runtime.forbidden_for_runner(_config["data_root"])
        runner = _config["runner_factory"](sandbox.get("kind"), _config["home"],
                                           ro_binds, forbidden)
        job = {
            "id": "trial-" + uuid.uuid4().hex[:12],
            "src": tmp,
            "task": "Fix calc.py so that check_calc.py passes.",
            "test_cmd": resolved,
            "interpreter": kind,
            "protected": ["check_calc.py"],
            "max_steps": 12,
            "max_usd": 0.10,
            "model": model,
            "source": source,
            **_runtime_facts(_config["data_root"]),
        }
        return drone_room.run_job(job, chat, runner,
                                  os.path.join(_config["data_root"], "drone"),
                                  price=price_for(_catalogue_row(source, model)))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def qualify(trial=True):
    """Run onboarding for the selected drone and record the report."""
    if _config is None:
        return {"ok": False, "failed": "no_selection",
                "remedy": "Choose a drone first: /drone",
                "trial": "not_run", "checks": []}
    store = _store()
    selected = store.selected()
    if not selected:
        return {"ok": False, "failed": "no_selection",
                "remedy": "Choose a drone first: /drone",
                "trial": "not_run", "checks": []}
    source = selected["source"]
    model = selected["model"]
    if health(source, model) == "retired":
        return {"ok": False, "failed": "retired",
                "remedy": f"Aedelsten no longer lists {model} as active. "
                          "Choose another with /drone.",
                "trial": "not_run", "checks": []}
    entry = _config["key_for"](_slot_for(source))
    key_present = drone_setup.credential_ready(_slot_for(source), entry)
    candidate = {"source": source, "available": True,
                 "sees_code_in_transit": False}

    run_trial = None
    if trial and runtime.interpreter(_config["data_root"]):
        run_trial = lambda m: _run_trial(source, entry, m)  # noqa: E731

    runtime_checks = []
    if _config.get("auto_runtime"):
        runtime_checks = _runtime_check(_config["data_root"], ask=_config.get("ask_consent"))

    report = drone_setup.onboard(
        candidate, model,
        key_present=key_present,
        list_models=lambda: _list_models(source, entry),
        probe_tool_call=lambda m: _probe_tool_call(source, entry, m),
        sandbox=_sandbox(),
        run_trial=run_trial,
    )
    report["checks"][0:0] = list(runtime_checks or [])
    store.record(source, model, report)
    return report


def drone_eye_store() -> str | None:
    """The body's browser store (realpath), or None when it is not there.

    ``PLAYWRIGHT_BROWSERS_PATH`` is preset by the body at boot; the store may
    legitimately be absent before ``/drone setup`` has installed the kit, and a
    bind to a path that does not exist would make the sandbox refuse the job —
    so a missing store is simply no bind.
    """
    store = os.environ.get("PLAYWRIGHT_BROWSERS_PATH", "").strip()
    if not store:
        return None
    real = os.path.realpath(store)
    return real if os.path.isdir(real) else None


def with_eye_binds(binds) -> list[str]:
    """``binds`` plus the browser store, de-duplicated by realpath.

    THE DRONE'S EYES ARE PART OF THE DRONE (measured 2026-11-08): the kit puts
    Playwright in the runtime, but inside a sandboxed job ``HOME`` is a tmpfs,
    so a browser tree under ``$HOME`` is invisible and Playwright looks in
    ``/tmp/.cache/ms-playwright`` and fails with "Executable doesn't exist".
    ``harness.drone_room.sandbox_argv`` sets ``PLAYWRIGHT_BROWSERS_PATH``
    inside the sandbox ONLY when a read-only bind matches the store — so the
    bind is what makes the drone able to see.

    Admitting it used to be each caller's job. It is now the service's.
    """
    out = list(binds)
    real = drone_eye_store()
    if real and real not in out:
        out.append(real)
    return out



def _runtime_ok(st):
    return {"name": "runtime", "status": "ok", "detail": "checked Python ready"}


def _browsers_dir():
    """Where Chromium lives: the shed's browser store, preset at boot."""
    store = os.environ.get("PLAYWRIGHT_BROWSERS_PATH", "").strip()
    if store:
        return Path(store)
    return Path.home() / ".aedelgard" / "browsers"


def _runtime_check(data_root, ask=None):
    """Install what is missing — with the human's consent — and never raise.

    Returns the checks for this run, in order: ``runtime`` always (when this
    platform has a checked Python at all), then ``kit`` and — after an install
    — ``browser``, only when the pins carry a kit for this platform's key.

    NOTHING is fetched without an explicit 'allowed' from ``ask`` (a SYNC
    callable taking the consent card). ``ask`` is called at most ONCE per run
    and only when the kit or the browsers are not current; no ``ask`` wired, a
    refusal, a timeout or a broken card means the download does not happen, and
    that is a WARN — it never blocks qualification and never raises.
    """
    checks = []
    try:
        from harness import drone_kit as dk

        st = runtime.status(data_root)
        if not st.get("supported"):
            return []          # no checked Python for this platform: no checks
        key = st.get("platform") or runtime.platform_key()
        pins = runtime.load_pins()
        kit_entries = (pins.get("kit") or {}).get(key, [])
        if not st.get("installed"):
            try:
                st = runtime.install(data_root)
            except (runtime.RuntimeRefusal, OSError) as exc:
                return [{"name": "runtime", "status": "warn", "detail": str(exc)}]
        checks.append(_runtime_ok(st))
        if not kit_entries:
            return checks      # the platform pin carries no kit: nothing to ask

        bdir = _browsers_dir()
        need_kit = not st.get("kit_current", True)
        need_browsers = not dk.browsers_current(pins, key, bdir)
        if not need_kit and not need_browsers:
            checks.append({"name": "kit", "status": "ok", "detail": _kit_detail(st)})
            checks.append(_browser_check(dk, st, bdir))
            return checks

        outcome = "failed"
        if ask is not None:
            try:
                outcome = str(ask(dk.card(pins, key)) or "failed")
            except Exception:
                outcome = "failed"
        if outcome != "allowed":
            return checks + [{"name": "kit", "status": "warn", "detail": dk.DENIED}]

        # Consent given: fetch the kit (and only then the browsers).
        if need_kit:
            try:
                st = runtime.install(data_root, with_kit=True)
            except (runtime.RuntimeRefusal, OSError) as exc:
                return checks + [{"name": "kit", "status": "warn", "detail": str(exc)}]
        if need_browsers:
            try:
                dk.install_browsers(pins, key, bdir)
            except (runtime.RuntimeRefusal, OSError) as exc:
                return checks + [{"name": "kit", "status": "ok", "detail": _kit_detail(st)},
                                 {"name": "browser", "status": "warn", "detail": str(exc)}]
        checks.append({"name": "kit", "status": "ok", "detail": _kit_detail(st)})
        checks.append(_browser_check(dk, st, bdir))
        return checks
    except Exception as exc:   # never let the setup step raise
        if checks:
            return checks
        return [{"name": "runtime", "status": "warn", "detail": str(exc)}]


def _browser_check(dk, st, bdir):
    """The launch probe's verdict, in the human's terms: ok, or WHY it failed."""
    detail = dk.launch_probe(st.get("exe"), bdir)
    return {"name": "browser", "status": "ok" if detail == "ok" else "warn",
            "detail": detail}


def _kit_detail(st):
    """'' when everything pinned is in, else the packages this platform lacks."""
    missing = st.get("kit_unavailable") or []
    if not missing:
        return ""
    return "not available for this platform: " + ", ".join(sorted(missing))


# ── dispatch (the mind's tool) ─────────────────────────────────────────────

def _refuse(text):
    return text


# ── the scar tissue rides the brief ────────────────────────────────────────

def _sanitize_scar_line(line):
    """One scar as a single brief-safe ``avoid=`` value, or '' if unusable.

    ``drone_brief.compose`` refuses a value that spans more than one line, so a
    scar that came back with stray newlines or padding is collapsed first.
    """
    if not isinstance(line, str):
        return ""
    return " ".join(line.split())


def _accepts_kwarg(fn, name):
    """True when ``fn`` can take ``name=`` — named, keyword-only or ``**kwargs``.

    The scar reader is optionally extended (E4: ``repo_dir``), and a monkeypatch
    or older build may still carry the narrow signature; passing an unknown
    keyword into it would turn advice into a crash.
    """
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False
    for param in params.values():
        if param.kind is inspect.Parameter.VAR_KEYWORD:
            return True
        if param.name == name and param.kind in (
                inspect.Parameter.POSITIONAL_OR_KEYWORD,
                inspect.Parameter.KEYWORD_ONLY):
            return True
    return False


def _drone_scar_lines(config_dir, repo_dir=None):
    """Sanitized scar lines earned by compound failure: ``[]`` when none.

    The tissue is advisory, never load-bearing. ``AEDELGARD_DRONE_SCARS=0``
    disables it outright; a clean or absent SCARS.md, a ``scars`` module without
    ``scars_for_drone`` and any error inside the scars module all mean the same
    thing — no scar rides this brief, and dispatch goes on untouched.

    ``repo_dir`` is the target project: with it, the repo's own portable tissue
    (``<project>/.aedelgard/scars.md``) rides along with the mind's gates. The
    keyword is passed only when the reader accepts it, so monkeypatched and
    older ``scars_for_drone`` signatures keep working untouched.
    """
    if os.environ.get("AEDELGARD_DRONE_SCARS", "1") == "0":
        return []
    try:
        scars_for_drone = getattr(scars, "scars_for_drone", None)
        if not callable(scars_for_drone):
            return []
        kwargs = {"config_dir": Path(config_dir)}
        if repo_dir is not None and _accepts_kwarg(scars_for_drone, "repo_dir"):
            kwargs["repo_dir"] = Path(repo_dir)
        raw = scars_for_drone(**kwargs)
    except Exception as exc:
        log.warning(f"Drone scar injection skipped: {exc}")
        return []
    if not raw:
        return []
    try:
        out = []
        for item in raw:
            line = _sanitize_scar_line(item)
            if line and line not in out:
                out.append(line)
        return out
    except Exception as exc:
        log.warning(f"Drone scar injection skipped: {exc}")
        return []


def _brief_with_scars(brief, scar_lines):
    """A shallow copy of ``brief`` whose ``avoid`` also carries the scars.

    The caller's dict is never touched, and their own ``avoid`` — string or
    list — keeps its place first, so the human's instruction outranks the
    tissue. Returns ``None`` when ``avoid`` is not something we can extend.
    """
    merged = dict(brief)
    avoid = merged.get("avoid")
    if isinstance(avoid, list):
        items = list(avoid)
    elif isinstance(avoid, str):
        items = [avoid] if avoid else []
    elif avoid is None:
        items = []
    else:
        return None
    for line in scar_lines:
        if line not in items:
            items.append(line)
    merged["avoid"] = items
    return merged


def _test_cmd_gate(test_cmd, path, data_root):
    """The test command is the one command line a drone job runs, and no person
    sees it: it passes the same gate and adjudicator as run_shell, and whatever
    would still need an approval card is refused. Returns the refusal, or None."""
    command = shlex.join(test_cmd)
    tier, why = classify_command(command, working_dir=path), None
    try:
        dec = adjudicator.preflight(command, tier, data_root=Path(data_root), working_dir=path)
        tier, why = adjudicator.apply_preflight_decision(tier, dec, "drone", command=command)
    except Exception:
        pass
    if tier == "deny":
        return _refuse(f"Dispatch refused: the test command was denied. {why}")
    if tier in ("red", "defcon"):
        return _refuse(f"Dispatch refused: the test command is {tier}-tier, and a drone "
                       f"job has no approval card. {why or ''}".rstrip())
    return None


def _format_result(result):
    verdict = result.get("verdict", "error")
    kind = result.get("interpreter")
    first = f"Drone verdict: {verdict}"
    if kind:
        first += f" (Python: {kind})"
    lines = [first]
    lines.append(f"Stop reason: {result.get('stop_reason')}")
    lines.append(f"Steps: {result.get('steps')}")
    if result.get("priced"):
        lines.append(f"Cost: ${float(result.get('usd') or 0.0):.4f} (Aedelsten prices)")
    else:
        lines.append("Cost: not priced (step cap applies)")
    if result.get("error"):
        lines.append(f"Error: {result['error']}")
    summary = result.get("summary")
    if summary:
        lines.append(f"Summary: {summary}")
    ch = result.get("changes") or {}
    changed = ch.get("changed") or []
    added = ch.get("added") or []
    removed = ch.get("removed") or []
    lines.append("Changed: " + (", ".join(changed) if changed else "none"))
    lines.append("Added: " + (", ".join(added) if added else "none"))
    lines.append("Removed: " + (", ".join(removed) if removed else "none"))
    if ch.get("eol_only"):
        lines.append("Line endings only (CRLF/LF, no text change): " + ", ".join(ch["eol_only"]))
    patch = ch.get("patch") or ""
    if len(patch) > 30000:
        patch = patch[:30000] + "\n… [patch truncated]"
    if patch:
        lines.append("Patch:\n" + patch)
    tail = result.get("final_tests_tail") or ""
    if tail:
        lines.append("Final tests:\n" + tail)
    if result.get("workdir"):
        lines.append(f"Workspace: {result['workdir']}")
    lines.append("Nothing was applied to your project; review the patch and "
                 "apply it yourself.")
    return "\n".join(lines)


DEFAULT_MAX_PARALLEL = 24


def _max_parallel():
    try:
        n = int(os.environ.get("AEDELGARD_DRONE_MAX_PARALLEL",
                              str(DEFAULT_MAX_PARALLEL)))
    except (TypeError, ValueError):
        n = DEFAULT_MAX_PARALLEL
    return max(1, n)


def _write_marker(job_id, model, result, text, verdict=None, convoy=None,
                  started_at=None, max_steps=None):
    """Write the completion marker atomically (.tmp then os.replace)."""
    d = done_dir()
    if not d:
        return
    os.makedirs(d, exist_ok=True)
    result = result or {}
    marker = {
        "id": job_id,
        "model": model,
        "verdict": verdict or result.get("verdict", "error"),
        "stop_reason": result.get("stop_reason"),
        "steps": result.get("steps"),
        "usd": result.get("usd"),
        "summary": result.get("summary"),
        "final_tests_tail": result.get("final_tests_tail"),
        "diffstat": result.get("diffstat"),
        "branch": result.get("branch"),
        "commit": result.get("commit"),
        "convoy": convoy,
        "started_at": started_at,
        "max_steps": max_steps,
        "ended_at": datetime.now(timezone.utc).isoformat(),
        "text": text,
    }
    tmp = os.path.join(d, f"{job_id}.json.tmp")
    final = os.path.join(d, f"{job_id}.json")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(marker, fh)
    # The publish (os.replace) and the waiting-set add are ONE atomic step
    # against a concurrent reseed or delivery: the common lock is held across
    # both. A failed write therefore never counts as waiting.
    with _waiting_lock:
        os.replace(tmp, final)
        _waiting.add(job_id)
    # Durable completion fact: the marker is on disk, so record the transition.
    try:
        assignments.advance(job_id, "result_ready")
    except Exception as exc:
        log.warning(f"Drone marker recorded but assignment advance failed for {job_id}: {exc}")


def _run_background(job, chat, runner, home_dir, model):
    """Run one job on a daemon thread; always leaves a marker.

    The durable running ledger is cleared ONLY once a completion marker has
    been durably written. If every marker attempt fails (the disk fills, the
    directory is unwritable) the ledger is retained so the bell's sweep can
    still recover the job. A successful marker write is durable evidence of
    completion even if the bell later moves the marker to inflight/delivered.
    """
    marker_written = False
    convoy = job.get("convoy")
    started_at = job.get("started_at")
    max_steps = job.get("max_steps")
    try:
        try:
            result = drone_room.run_job(
                job, chat, runner, home_dir,
                price=price_for(_catalogue_row(job["source"], model)),
                on_step=lambda info: record_progress(job["id"], info))
        except drone_room.DroneRefusal as exc:
            _write_marker(job["id"], model, None,
                          f"Dispatch refused: {exc}", verdict="refused", convoy=convoy,
                          started_at=started_at, max_steps=max_steps)
            marker_written = True
            return
        except Exception as exc:
            _write_marker(job["id"], model, None,
                          f"{type(exc).__name__}: {exc}", verdict="error", convoy=convoy,
                          started_at=started_at, max_steps=max_steps)
            marker_written = True
            return
        try:
            _write_marker(job["id"], model, result, _format_result(result), convoy=convoy,
                          started_at=started_at, max_steps=max_steps)
            marker_written = True
        except Exception as exc:
            # A finished job must never end without a marker: if formatting the
            # text or writing the marker fails, leave an error marker instead.
            try:
                _write_marker(job["id"], model, None,
                              f"{type(exc).__name__}: {exc}", verdict="error", convoy=convoy,
                              started_at=started_at, max_steps=max_steps)
                marker_written = True
            except Exception:
                pass
    finally:
        with _running_lock:
            _running.pop(job["id"], None)
        if marker_written:
            _remove_running_ledger(job["id"])


def _dispatch(inputs, conversation=None):
    if _config is None:
        return _refuse("The worker drone is not configured; qualification is "
                       "required before dispatch.")
    inputs = inputs or {}
    convoy = inputs.get("convoy")
    if convoy is not None and (not isinstance(convoy, str)
                               or not _CONVOY_RE.match(convoy)):
        return _refuse("Dispatch refused: convoy must match "
                       "^[A-Za-z0-9_-]{1,40}$ (letters, digits, '_' or '-', "
                       "1 to 40 characters).")
    store = _store()
    selected = store.selected()
    sandbox = _sandbox()
    if not selected:
        return _refuse("No drone is selected; choose one with /drone and "
                       "qualify it before dispatch.")
    source = selected["source"]
    model = selected["model"]
    if health(source, model) == "retired":
        return _refuse(f"Aedelsten no longer lists {model} as active. "
                       "Choose another with /drone.")
    allowed, reason = drone_setup.dispatch_allowed(store, source, model, sandbox)
    if not allowed:
        if not sandbox.get("available", False):
            return _refuse("Dispatch refused: "
                           f"{sandbox.get('remedy') or reason}")
        return _refuse("The selected drone is not qualified yet; run "
                       "/drone setup first.")

    path = inputs.get("path")
    if not isinstance(path, str) or not os.path.isabs(path):
        return _refuse("Dispatch refused: path must be an absolute existing "
                       "directory.")
    path = os.path.realpath(path)
    if not os.path.isdir(path):
        return _refuse("Dispatch refused: path must be an absolute existing "
                       "directory.")
    data_root = os.path.realpath(_config["data_root"])
    if (path == data_root or path.startswith(data_root + os.sep)
            or data_root.startswith(path + os.sep)):
        return _refuse("Dispatch refused: the project must not be inside the "
                       "body's data root.")

    brief = inputs.get("brief")
    composed = ""
    if brief is not None:
        try:
            composed = drone_brief.compose(brief)
        except (ValueError, TypeError) as exc:
            return _refuse(f"Dispatch refused: brief {exc}")
    task = inputs.get("task")
    task = task.strip() if isinstance(task, str) else ""
    if not task and not composed:
        return _refuse("Dispatch refused: a non-empty task is required.")

    # THE SCAR TISSUE: the mind's earned gates ride the drone's brief as extra
    # avoid= lines, sanitized by harness.scars. Nothing here may fail a dispatch
    # — the tissue is advice, and advice that cannot be read is simply absent.
    # The target project's own portable tissue (`.aedelgard/scars.md`) rides
    # along: the ground the drone will walk on keeps the fences it earned.
    scar_lines = _drone_scar_lines(Path(data_root) / "config", repo_dir=Path(path))
    scars_injected = False
    if scar_lines and isinstance(brief, dict):
        merged = _brief_with_scars(brief, scar_lines)   # never mutate the input
        if merged is not None:
            try:
                composed = drone_brief.compose(merged)
            except (ValueError, TypeError) as exc:
                log.warning(f"Drone scar lines not injected: {exc}")
            else:
                scars_injected = True
    elif scar_lines:
        # Task-only dispatch: no brief to carry the gates, so they become lines
        # of their own at the end of the task, in the brief's own vocabulary.
        task = task + "\n\n" + "\n".join(f"avoid={s}" for s in scar_lines)
        scars_injected = True

    task_sources = []
    if task:
        task_sources.append("task")
    if composed:
        task_sources.append("brief")
    if scars_injected:
        task_sources.append("scars")
    if task and composed:
        task = task + "\n\n" + composed
    elif composed:
        task = composed
    test_cmd = inputs.get("test_cmd")
    if (not isinstance(test_cmd, list) or not test_cmd
            or not all(isinstance(a, str) for a in test_cmd)):
        return _refuse("Dispatch refused: test_cmd must be a list of strings.")
    if not runtime.is_python_named(test_cmd[0]):
        return _refuse("Dispatch refused: the test command must start with a "
                       "python-named interpreter; run tools as python -m <tool> "
                       f"(e.g. python -m pytest), not {test_cmd[0]!r}.")
    gated = _test_cmd_gate(test_cmd, path, data_root)
    if gated:
        return gated

    protected = inputs.get("protected")
    if not isinstance(protected, list) or not all(isinstance(p, str) for p in protected):
        return _refuse("Dispatch refused: protected must be a list of strings.")

    ro_binds = inputs.get("ro_binds") or []
    if not isinstance(ro_binds, list) or not all(isinstance(p, str) for p in ro_binds):
        return _refuse("Dispatch refused: ro_binds must be a list of strings.")
    # ONE PYTHON: the only read-only bind admitted is the body's own browser
    # store (PLAYWRIGHT_BROWSERS_PATH, preset at boot), by exact path. Host
    # venvs, conda envs and every other folder are refused.
    browser_store = os.environ.get("PLAYWRIGHT_BROWSERS_PATH", "")
    browser_store = os.path.realpath(browser_store) if browser_store else ""
    for bind in ro_binds:
        if (os.path.isabs(bind) and os.path.isdir(bind) and browser_store
                and os.path.realpath(bind) == browser_store):
            continue
        return _refuse("Dispatch refused: ro_binds may only name the body's "
                       "browser store (PLAYWRIGHT_BROWSERS_PATH): "
                       f"{bind}")

    try:
        max_steps = int(inputs.get("max_steps", DEFAULT_MAX_STEPS))
    except (TypeError, ValueError):
        max_steps = DEFAULT_MAX_STEPS
    max_steps = max(1, min(max_steps, MAX_STEPS_CEILING))
    try:
        max_usd = float(inputs.get("max_usd", DEFAULT_MAX_USD))
    except (TypeError, ValueError):
        max_usd = DEFAULT_MAX_USD
    max_usd = max(0.0, min(max_usd, MAX_USD_CEILING))

    entry = _config["key_for"](_slot_for(source))
    if not drone_setup.credential_ready(_slot_for(source), entry):
        return _refuse("Dispatch refused: no key is available for the selected "
                       "drone.")

    base = drone_room.base_url_for(source, entry)
    chat = drone_room.openai_chat(base, entry.get("key", ""), model,
                                  transport=_config["transport"])
    try:
        resolved, kind, binds = runtime.resolve_test_cmd(data_root, path, test_cmd)
    except runtime.RuntimeRefusal as exc:
        return _refuse("Dispatch refused: " + str(exc))
    ro_binds = with_eye_binds(list(ro_binds) + list(binds))
    forbidden = runtime.forbidden_for_runner(data_root)
    runner = _config["runner_factory"](sandbox.get("kind"), _config["home"],
                                       ro_binds, forbidden)
    job = {
        "id": uuid.uuid4().hex[:12],
        "src": path,
        "task": task,
        "test_cmd": resolved,
        "interpreter": kind,
        "protected": list(protected),
        "max_steps": max_steps,
        "max_usd": max_usd,
        "model": model,
        "source": source,
        "task_sources": list(task_sources),
        "convoy": convoy,
        **_runtime_facts(data_root),
    }
    home_dir = os.path.join(data_root, "drone")
    if inputs.get("background"):
        limit = _max_parallel()
        with _running_lock:
            running = len(_running)
            if running >= limit:
                return (f"Dispatch refused: {running} background drone job(s) "
                        f"already running (limit {limit}).")
            _running[job["id"]] = True
        job["started_at"] = datetime.now(timezone.utc).isoformat()
        _write_running_ledger(job["id"], model, task, convoy,
                              max_steps=max_steps, max_usd=max_usd)
        try:
            assignments.open(job["id"], conversation)
        except Exception as exc:
            log.warning(f"Drone job {job['id']} dispatched but assignment open failed: {exc}")
        thread = threading.Thread(
            target=_run_background,
            args=(job, chat, runner, home_dir, model),
            daemon=True)
        thread.start()
        return (f"Drone job {job['id']} dispatched in the background "
                f"(model {model}). You will be woken when it ends.")
    try:
        result = drone_room.run_job(job, chat, runner, home_dir,
                                    price=price_for(_catalogue_row(source, model)))
    except drone_room.DroneRefusal as exc:
        return _refuse(f"Dispatch refused: {exc}")
    return _format_result(result)


def dispatch(inputs, conversation=None):
    """Run one drone job. Always returns plain text; never raises."""
    try:
        return _dispatch(inputs, conversation=conversation)
    except Exception as exc:
        return f"Drone dispatch failed: {type(exc).__name__}: {exc}"


from . import drone_footwork as _df
FOOTWORK_TOOL_DEFINITION = _df.FOOTWORK_TOOL_DEFINITION
footwork = lambda inputs, conversation=None: _df.footwork(inputs, conversation=conversation)
mission_nudge = lambda plan_items=None: _df.mission_nudge(plan_items)
