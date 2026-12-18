"""Two Venues for Worker Drones — Venue 2 (Direct Sync Footwork) & Venue 1 Mission Nudge."""
from __future__ import annotations

import json
import logging
import os
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from . import drone_brief

log = logging.getLogger("aedelgard.drone_footwork")

# Maximum footwork steps and USD caps
MAX_STEPS_CAP = 100
MAX_USD_CAP = 2.00
DEFAULT_MAX_USD = 1.00
DEFAULT_MAX_STEPS = 40


# The footwork drone's own instructions. It must not get the build drone's
# prompt (drone_room._SYSTEM_PROMPT): that one tells it to edit code and run
# tests, and footwork has neither.
FOOTWORK_SYSTEM_PROMPT = (
    "You are a worker drone doing read-only reconnaissance in a copy of a "
    "project. You have no network and you cannot change anything: your tools "
    "are list_dir, read_file and grep. Answer the question with as few steps "
    "as you can, starting from any files the question names. Then call finish "
    "with a short report and findings: each finding names the file (and line, "
    "where it matters) it rests on. Say plainly what you could not find."
)


# ── Footwork Tools (read-only) ────────────────────────────────────────────────

FOOTWORK_TOOLS: list[dict] = [
    {"type": "function", "function": {
        "name": "list_dir",
        "description": "List the entries of a directory inside the workspace.",
        "parameters": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Relative directory path."}
            },
            "required": []
        }
    }},
    {"type": "function", "function": {
        "name": "read_file",
        "description": "Read a text file with numbered lines.",
        "parameters": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "start_line": {"type": "integer"},
                "end_line": {"type": "integer"}
            },
            "required": ["path"]
        }
    }},
    {"type": "function", "function": {
        "name": "grep",
        "description": "Search files for a regex; returns rel:line: text.",
        "parameters": {
            "type": "object",
            "properties": {
                "pattern": {"type": "string"},
                "path": {"type": "string"},
                "glob": {"type": "string"},
                "ignore_case": {"type": "boolean"}
            },
            "required": ["pattern"]
        }
    }},
    {"type": "function", "function": {
        "name": "finish",
        "description": "Declare the footwork done with report and findings.",
        "parameters": {
            "type": "object",
            "properties": {
                "report": {"type": "string"},
                "findings": {"type": "array", "items": {"type": "string"}},
                "summary": {"type": "string"}
            },
            "required": []
        }
    }},
]

FOOTWORK_TOOL_DEFINITION: dict = {
    "name": "drone_footwork",
    "description": (
        "Direct synchronous channel to the cheap worker drone for fast codebase "
        "footwork, reconnaissance, symbol/call-site tracing, file auditing, and "
        "mechanical Q&A — without writing tests first. Runs read-only "
        "(list_dir, read_file, grep, finish) inside a zero-secret workspace copy "
        "and returns a compact answer + findings in this turn so the main brain "
        "saves tokens."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "path": {
                "type": "string",
                "description": "Absolute path to the project directory to inspect."
            },
            "question": {
                "type": "string",
                "description": (
                    "The reconnaissance, audit, or footwork question/task for the "
                    "drone to investigate and answer."
                )
            },
            "files": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Optional list of relative file or directory hints to inspect first."
            },
            "max_steps": {
                "type": "integer",
                "description": "Maximum footwork steps (default 40, max 100)."
            },
            "max_usd": {
                "type": "number",
                "description": "Maximum spend in USD (default 1.00, max 2.00)."
            }
        },
        "required": ["path", "question"]
    }
}


# ── Helpers ────────────────────────────────────────────────────────────────────

def _clip(text: str, limit: int = 200) -> str:
    text = str(text).strip()
    if len(text) > limit:
        return text[:limit] + "…"
    return text


def _clamp_max_steps(max_steps: int | None) -> int:
    if max_steps is None:
        return DEFAULT_MAX_STEPS
    try:
        val = int(max_steps)
    except (TypeError, ValueError):
        return DEFAULT_MAX_STEPS
    return max(1, min(val, MAX_STEPS_CAP))


def _clamp_max_usd(max_usd: float | None) -> float:
    if max_usd is None:
        return DEFAULT_MAX_USD
    try:
        val = float(max_usd)
    except (TypeError, ValueError):
        return DEFAULT_MAX_USD
    return max(0.01, min(val, MAX_USD_CAP))


def _validate_path(path: str, data_root: str) -> str:
    if not isinstance(path, str) or not os.path.isabs(path):
        raise dr.DroneRefusal("path must be an absolute existing directory.")
    path = os.path.realpath(path)
    if not os.path.isdir(path):
        raise dr.DroneRefusal("path must be an absolute existing directory.")
    data_root = os.path.realpath(data_root)
    if (path == data_root or
        path.startswith(data_root + os.sep) or
        data_root.startswith(path + os.sep)):
        raise dr.DroneRefusal("the project must not be inside the body's data root.")
    return path


def _noop_runner(argv: list[str], wd: str) -> tuple[int, str]:
    return 0, ""


def _rate(value: Any) -> float | None:
    """A positive per-million rate, or None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if value > 0 else None


def _rate_pair(row: Any) -> tuple[float, float] | None:
    """The ``(input, output)`` per-million rates of a catalogue row, or None.

    Both shapes are read: the Aedelsten catalogue's nested ``cost`` block and a
    row that carries the two rates flat.
    """
    if not isinstance(row, dict):
        return None
    cost = row.get("cost") if isinstance(row.get("cost"), dict) else row
    inp = _rate(cost.get("input_per_1m", cost.get("input_per_m")))
    out = _rate(cost.get("output_per_1m", cost.get("output_per_m")))
    if inp is None or out is None:
        return None
    return inp, out


def _rates_cost(rates: tuple[float, float], usage: dict) -> float:
    """USD for one ``usage`` dict at per-million ``(input, output)`` rates."""
    inp, out = float(rates[0]), float(rates[1])
    usage = usage or {}
    prompt = float(usage.get("prompt_tokens") or 0)
    completion = float(usage.get("completion_tokens") or 0)
    return (prompt * inp + completion * out) / 1_000_000.0


def _rates_price(rates: tuple[float, float]) -> Callable[[dict], float]:
    """A ``price(usage) -> usd`` callable at fixed per-million rates."""
    def price(usage: dict) -> float:
        try:
            return _rates_cost(rates, usage)
        except (TypeError, ValueError, IndexError):
            return 0.0
    return price


def _row_price(ds, row) -> Callable[[dict], float] | None:
    """The ``price(usage) -> usd`` callable for a catalogue row, or None.

    The service's ``price_for`` prices the Aedelsten catalogue's nested ``cost``
    block; a row that carries its two rates flat (``input_per_m`` /
    ``output_per_m``) is priced from those instead, so a drone whose model is
    listed is never reported "not priced" for the shape of its row alone.
    """
    price = ds.price_for(row)
    if price is not None:
        return price
    rates = _rate_pair(row)
    return _rates_price(rates) if rates else None


def _extract_usage_cost(response: dict, price) -> float:
    """USD for one response, from a price callable or an ``(in, out)`` rate pair."""
    if not price:
        return 0.0
    usage = response.get("usage", {}) or {}
    try:
        if isinstance(price, (tuple, list)):
            return _rates_cost(price, usage)
        return float(price(usage))
    except Exception:
        return 0.0


def _tool_call(tc: dict) -> tuple[str, dict]:
    fn = tc.get("function", {}) or {}
    name = fn.get("name", "")
    try:
        args = json.loads(fn.get("arguments", "{}") or "{}")
    except json.JSONDecodeError:
        args = {}
    return name, args


def _refuse_result(tc: dict, msg: str) -> dict:
    return {"role": "tool", "content": msg, "tool_call_id": tc.get("id")}


def _finish_result(tc: dict) -> dict:
    return {"role": "tool", "content": "Footwork complete.", "tool_call_id": tc.get("id")}


def _execute_tool(room: dr.Room, name: str, args: dict, files_examined: set[str]) -> str:
    if name == "list_dir":
        return room.list_dir(args.get("path", "."))
    if name == "read_file":
        path = args.get("path", "")
        full = os.path.join(room.wd, path)
        if os.path.isfile(full):
            rel = os.path.relpath(full, room.wd).replace(os.sep, "/")
            files_examined.add(rel)
        return room.read_file(path, args.get("start_line") or 1, args.get("end_line"))
    if name == "grep":
        result = room.grep(
            args.get("pattern", ""),
            args.get("path", "."),
            args.get("glob"),
            args.get("ignore_case", False)
        )
        search_path = args.get("path", ".")
        full_search = room._resolve(search_path, must_exist=True)
        if os.path.isdir(full_search):
            for rel in dr._iter_files(full_search):
                files_examined.add(rel)
        else:
            files_examined.add(room._rel(full_search))
        return result
    raise dr.DroneRefusal(f"unknown tool: {name}")


# ── Main Execution: run_footwork ──────────────────────────────────────────────

def run_footwork(
    job: dict,
    chat: Callable[[list[dict], list[dict]], dict],
    home_dir: str,
    price: Callable[[dict], float] | tuple[float, float] | None = None,
    retry_wait: float | None = None,
    on_step: Callable[[dict], None] | None = None,
) -> dict:
    home_dir = str(home_dir)
    job_id = job["id"]
    src = _validate_path(str(job["src"]), os.environ.get("AEDELGARD_DATA_DIR", "") or "")
    question = job.get("question", "").strip()
    max_steps = _clamp_max_steps(job.get("max_steps"))
    max_usd = _clamp_max_usd(job.get("max_usd"))
    model = job.get("model", "m1")
    source = job.get("source", "openai")

    if not question:
        raise dr.DroneRefusal("empty question")

    workdir = os.path.join(home_dir, "jobs", job_id, "work")
    steps = 0
    usd = 0.0
    report_text = ""
    findings: list[str] = []
    files_examined: set[str] = set()
    finished_by_drone = False
    stop_reason = "finished"
    verdict = "error"

    try:
        # Only a workspace THIS call created is ever pruned: a pre-existing
        # workdir (a repeated job id) makes prepare_workspace refuse, and what
        # lives there must survive that refusal untouched.
        created_workdir = False
        os.makedirs(os.path.dirname(workdir), exist_ok=True)
        dr.prepare_workspace(src, workdir)
        created_workdir = True

        room = dr.Room(workdir, protected=[], test_cmd=[], runner=_noop_runner)

        drone_brief.record(
            home_dir, job_id,
            user_text=question,
            system_text=FOOTWORK_SYSTEM_PROMPT,
            tools=FOOTWORK_TOOLS,
            sources=["task"]
        )

        dr._ledger(home_dir, {
            "event": "start",
            "job_id": job_id,
            "model": model,
            "source": source,
            "task": _clip(question),
            "venue": "footwork",
        })

        messages = [
            {"role": "system", "content": FOOTWORK_SYSTEM_PROMPT},
            {"role": "user", "content": question},
        ]

        # Pre-load files/directories from hints
        for rel_path in job.get("files", []) or []:
            full_path = os.path.join(workdir, rel_path)
            if os.path.isfile(full_path):
                content = room.read_file(rel_path, 1, 250)
                files_examined.add(rel_path.replace(os.sep, "/"))
                messages[1]["content"] += (
                    "\n\n--- Pre-loaded file: " + rel_path + " ---\n" + content
                )
            elif os.path.isdir(full_path):
                content = room.list_dir(rel_path)
                messages[1]["content"] += (
                    "\n\n--- Pre-loaded directory: " + rel_path + " ---\n" + content
                )

        while steps < max_steps and usd < max_usd:
            try:
                response = chat(messages, FOOTWORK_TOOLS)
            except Exception as exc:
                log.warning(f"Footwork chat error: {exc}")
                stop_reason = "error"
                break

            usage = response.get("usage", {}) or {}
            step_cost = _extract_usage_cost(response, price)
            usd += step_cost
            dr._ledger(home_dir, dr._call_row(job_id, steps + 1, usage, step_cost))
            if usd >= max_usd:
                stop_reason = "budget"
                break

            steps += 1
            message = response.get("message", {}) or {}
            messages.append(message)
            tool_calls = message.get("tool_calls", []) or []
            content = message.get("content", "") or ""

            if not tool_calls:
                if content.strip():
                    report_text = content.strip()
                    finished_by_drone = True
                    stop_reason = "finished"
                    break
                messages.append({"role": "user", "content": "Please use tools to investigate and call finish with report and findings."})
                if on_step:
                    on_step({"steps": steps, "usd": usd, "last_tool": "nudge"})
                continue

            tool_results = []
            for tc in tool_calls:
                name, args = _tool_call(tc)
                if name == "finish":
                    rpt = str(args.get("report") or args.get("summary") or "").strip()
                    fnd = [str(f).strip() for f in (args.get("findings") or []) if str(f).strip()]
                    if rpt:
                        report_text = rpt
                    if fnd:
                        findings = fnd
                    finished_by_drone = True
                    stop_reason = "finished"
                    tool_results.append(_finish_result(tc))
                    break
                if name in ("write_file", "replace_in_file", "run_tests"):
                    tool_results.append(_refuse_result(tc, f"REFUSED: {name} is not available in footwork (read-only venue)."))
                    continue
                try:
                    result = _execute_tool(room, name, args, files_examined)
                    tool_results.append({"role": "tool", "content": result, "tool_call_id": tc.get("id")})
                except dr.DroneRefusal as exc:
                    tool_results.append(_refuse_result(tc, f"REFUSED: {exc}"))
                except Exception as exc:
                    tool_results.append(_refuse_result(tc, f"ERROR: {type(exc).__name__}: {exc}"))
                if on_step:
                    on_step({"steps": steps, "usd": usd, "last_tool": name})

            messages.extend(tool_results)
            if finished_by_drone:
                break
        else:
            if steps >= max_steps:
                stop_reason = "max_steps"
            elif usd >= max_usd:
                stop_reason = "budget"
            if not report_text:
                for m in reversed(messages):
                    if m.get("role") == "assistant" and (m.get("content") or "").strip():
                        report_text = m["content"].strip()
                        break

    finally:
        if created_workdir and os.path.isdir(workdir):
            shutil.rmtree(workdir, ignore_errors=True)

        verdict = "ok" if finished_by_drone else ("incomplete" if stop_reason in ("max_steps", "budget") else "error")
        dr._ledger(home_dir, {
            "event": "end",
            "job_id": job_id,
            "verdict": verdict,
            "stop_reason": stop_reason,
            "steps": steps,
            "usd": usd,
            "venue": "footwork",
        })

    return {
        "job_id": job_id,
        "venue": "footwork",
        "model": job.get("model", "unknown"),
        "verdict": verdict,
        "stop_reason": stop_reason,
        "steps": steps,
        "usd": round(usd, 6),
        "priced": price is not None,
        "report": report_text,
        "findings": findings,
        "files_examined": sorted(files_examined),
        "work_pruned": not os.path.isdir(workdir),
    }


# ── The room ──────────────────────────────────────────────────────────────────
# ``drone_room`` imports THIS module at its own tail (``FOOTWORK_TOOLS`` and
# ``run_footwork``), so it may only be imported here, after those two names
# exist: that order breaks the cycle whichever module is loaded first.
from . import drone_room as dr  # noqa: E402


# ── The service's answers ──────────────────────────────────────────────────────
# The footwork venue asks the service three questions — where the body's data
# root is, whether the service is configured at all, and which drone is chosen —
# so it never reads the service's private configuration directly.

def _service_state(service) -> dict:
    """``{"selected": ..., "qualified": ...}`` from the service's own store."""
    if service._config is None:
        return {"selected": None, "qualified": None}
    store = service._store()
    selected = store.selected()
    qualified = None
    if selected:
        try:
            qualified = store.is_qualified(selected["source"], selected["model"])
        except Exception:
            qualified = None
    return {"selected": selected, "qualified": qualified}


def _publish_service_accessors() -> None:
    """Give the service the three accessors this venue asks it for.

    A service build that already names them keeps its own; the thin read-only
    ones published here only fill the gap, so footwork asks the service for the
    data root, its readiness and its stored selection by name rather than
    reaching into ``_config``/``_store()`` itself.
    """
    try:
        from . import drone_service as service
    except ImportError:      # a body without the service cannot run footwork at all
        return
    if not hasattr(service, "data_root"):
        service.data_root = lambda: str((service._config or {}).get("data_root") or "")
    if not hasattr(service, "ready"):
        service.ready = lambda: service._config is not None
    if not hasattr(service, "_load_state"):
        service._load_state = lambda: _service_state(service)


# ── Formatting for the Mind ────────────────────────────────────────────────────

def footwork(inputs: dict, conversation: str | None = None) -> str:
    from . import drone_service as ds

    if not ds.ready():
        return "Drone footwork: error (not configured)"

    job = {
        "id": inputs.get("id") or uuid.uuid4().hex[:12],
        "src": inputs.get("path", ""),
        "question": inputs.get("question", ""),
        "files": inputs.get("files", []),
        "max_steps": inputs.get("max_steps"),
        "max_usd": inputs.get("max_usd"),
    }

    try:
        job["src"] = _validate_path(str(inputs.get("path", "")), ds.data_root())
    except dr.DroneRefusal as exc:
        return f"Footwork refused: {exc}"

    selected = (ds._load_state() or {}).get("selected")
    if not selected:
        return "Drone footwork: error (no drone selected)"

    source = selected["source"]
    model = selected["model"]
    # The drone that answers IS the selected model, and it is priced exactly as
    # the dispatch venue prices it: from its Aedelsten catalogue row.
    job["model"] = model
    job["source"] = source
    price = _row_price(ds, ds._catalogue_row(source, model))

    entry = ds._config["key_for"](ds._slot_for(source))
    base = dr.base_url_for(source, entry)
    chat_fn = dr.openai_chat(base, entry.get("key", ""), model, transport=ds._config["transport"])

    home_dir = os.path.join(str(ds.data_root()), "drone")

    res = run_footwork(job, chat_fn, home_dir, price=price)

    model_name = res.get("model", "unknown")
    lines = [
        f"Drone footwork: {res['verdict']} (model: {model_name}, steps: {res['steps']}, cost: ${res['usd']:.4f})" if res["priced"]
        else f"Drone footwork: {res['verdict']} (model: {model_name}, steps: {res['steps']}, cost: not priced)",
        f"Files examined: {', '.join(res['files_examined']) if res['files_examined'] else 'none'}",
        f"Report:\n{res['report']}",
    ]
    if res.get("findings"):
        lines.append("Findings:")
        for f in res["findings"]:
            lines.append(f"- {f}")

    return "\n".join(lines)


# ── Venue 1 Mission Nudge ─────────────────────────────────────────────────────

def mission_nudge(plan_items: list[dict] | None = None) -> str:
    if not plan_items:
        return ""

    coding_keywords = ("implement", "write", "code", "function", "class", "module",
                       "refactor", "fix", "add", "create", "build", "develop")
    recon_keywords = ("audit", "trace", "find", "search", "grep", "read", "inspect",
                      "explore", "recon", "discover", "analyze", "review", "footwork")

    has_coding = False
    has_recon = False
    for item in plan_items:
        text = str(item.get("text", "")).lower()
        if any(kw in text for kw in coding_keywords):
            has_coding = True
        if any(kw in text for kw in recon_keywords):
            has_recon = True

    if not (has_coding or has_recon):
        return ""

    from . import drone_service as ds
    if ds._config is None:
        return ""

    store = ds._store()
    selected = store.selected()
    if not selected:
        return ""

    qualified = store.is_qualified(selected["source"], selected["model"])
    if not qualified:
        return ""

    st = ds.state()
    if not (st.get("sandbox") or {}).get("available"):
        return ""

    hints = []
    if has_coding:
        hints.append("Decompose into N parallel 1-file worker drones (convoy=<name>) via drone_dispatch.")
    if has_recon:
        hints.append("Use drone_footwork for direct synchronous reconnaissance.")
    return "WORKSHOP nudge: " + " ".join(hints)


_publish_service_accessors()