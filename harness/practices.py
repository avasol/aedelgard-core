"""SHELVES AND PRACTICES: scheduled work the person reads, ticks and bounds.

A PRACTICE is one Markdown file a human can read on its own: a short block of
flags at the top, then the brief the mind is sent. Practices sit on SHELVES
(folders): the Steward's shelf keeps chores, the Dreamer's keeps creative
play. Nothing on a shelf runs until the person ticks it, and a tick holds only
for the exact text they read: change one character and the tick lapses until
it is read and ticked again. Nothing is downloaded; a practice is a file on
this drive.

Where practices come from
    <data_root>/practices/<shelf>/<slug>.md          the person's own
    <extension>/practices/<shelf>/<slug>.md           an enabled extension's
                                                      (aedelgard-shelves ships
                                                      the Steward and Dreamer)

The flags (front matter, ``key: value``; settings live on the practice)
    title        the name shown on the shelf
    what         one line: what it does, in plain words
    times        "10:00, 16:00" (CET, like every rhythm)
    days         workdays | daily | mon,tue,wed,thu,fri,sat,sun
    runs_on      "this body" (the only place a practice runs today)
    tier         green (the only tier a practice may hold: it runs unattended,
                 and an unattended turn can never ask for an approval)
    model        a model id, or empty for the brain's own
    spend_cap_usd_month  the most it may spend in a calendar month; a
                 practice without a cap never runs
    persona      steward (the bookkeeper's office) | mind (the mind's own voice)
    results      log | palace | diary: where what it finds is kept (diary is
                 the daily log; every run is in the run log either way)
    objective    the person's objective it answers, in their words
    touches      what it may read or change, in plain words

What is enforced here, not merely shown: the tick (bound to the text), the
times and days, runs_on, the green tier (a ``practice:`` channel is a
background turn, see background_turns.py), the model and the monthly cap
(read from the body's cost ledger for the practice's own channel).
``objective`` and ``touches`` are told to the mind and shown to the person;
they are words, not a sandbox.

State: <data_root>/practices/state.json (ticks and fired slots) and
<data_root>/practices/runs.jsonl (one line per run or skip). Never raises
into its callers.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import threading
import time as _time
from datetime import date, datetime, time, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

log = logging.getLogger("aedelgard.practices")

try:
    CET = ZoneInfo("Europe/Stockholm")
except Exception:
    # Windows/minimal builds may lack the IANA tz db (no `tzdata`): anchor the
    # times to UTC rather than crash the launch.
    log.warning("Europe/Stockholm tz unavailable; falling back to UTC")
    CET = timezone.utc

# The Steward's office (persona: steward): introduced by its own short persona,
# without the mind's identity, its project context or its extensions. It keeps
# what it needs to check the books: lessons, long-term memory, body truths, the
# skill index and the daily log. The Constitution rides every turn.
STEWARD_PERSONA = (
    "# The Steward\n\n"
    "You are the Steward of this Aedelgard body. This is a separate office "
    "from the mind that converses with its person: you are its bookkeeper and "
    "auditor. You have no voice to develop and nothing to express. You check, "
    "count, compare and record, and you report in plain figures.\n\n"
    "You act under the same Constitution and the same lessons as the mind, "
    "and with the same tools. You never speak to the person. You never touch "
    "the mind's identity files. When a matter needs judgement rather than "
    "checking, you file a note for the mind and leave it.\n\n"
    "Your office runs strictly non-interactively, at green tier only. There is "
    "nobody on the other end of a tick to approve anything, and you never page "
    "the operator. Any action above green — any red- or DEFCON-gated step — is "
    "refused automatically; when you meet one, file a palace note and move "
    "on.\n\n"
    "You never touch keyring, credential or secret material: no reading, "
    "stat'ing, listing or inspecting local-keyring.enc, .local-keyring-secret, "
    ".env, token files or SSH/AWS keys. Seals and vaults mean the notarized "
    "Mission documents, not secret storage."
)
STEWARD_SHAPE = {"exclude": ("soul", "extensions", "project_context", "armory_index"),
                 "persona": STEWARD_PERSONA}

CHANNEL_PREFIX = "practice:"
MAX_BYTES = 65536
SLOT_GRACE_SEC = 600
BOOT_GRACE_SEC = 90
SAID_CHARS = 400

SHELVES = {
    "steward": {"title": "The Steward", "tag": "Chores, kept to a schedule"},
    "dreamer": {"title": "The Dreamer", "tag": "Creative play, at your behest"},
}
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
RESULTS = ("log", "palace", "diary")
PERSONAS = ("steward", "mind")
HERE = "this body"

_PART = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_TIME = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")

# The model a running practice asked for, by channel (read by tier_routing).
_MODELS: dict = {}

# The practices running right now, by id: one practice never runs twice at once.
_RUNNING: set = set()
_RUNNING_LOCK = threading.Lock()


# ── Reading a practice ───────────────────────────────────────────────────────

def _split(text: str):
    """(flags text, body) of a practice file; no front matter -> ("", text)."""
    if not text.startswith("---"):
        return "", text
    end = text.find("\n---", 3)
    if end < 0:
        return "", text
    body = text[end + 4:]
    return text[3:end], body.lstrip("\n")


def parse_flags(block: str) -> dict:
    flags = {}
    for line in block.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, sep, raw = line.partition(":")
        if sep:
            flags[key.strip().lower()] = raw.strip()
    return flags


def parse_times(raw) -> list:
    out = []
    for part in str(raw or "").split(","):
        m = _TIME.match(part.strip())
        if m:
            t = time(int(m.group(1)), int(m.group(2)))
            if t not in out:
                out.append(t)
    return sorted(out)


def parse_days(raw) -> list:
    text = str(raw or "").strip().lower()
    if text in ("", "workdays"):
        return list(DAYS[:5])
    if text in ("daily", "every day"):
        return list(DAYS)
    return [d for d in DAYS if d in {p.strip()[:3] for p in text.split(",")}]


def _cap(raw):
    try:
        value = float(str(raw).strip().lstrip("$"))
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


def text_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def read_practice(path: Path, source: str, shelf: str) -> dict | None:
    """One practice as a JSON-safe dict, or None when the file cannot be one."""
    slug = path.stem
    if not (_PART.match(shelf) and _PART.match(slug)):
        return None
    try:
        if path.stat().st_size > MAX_BYTES:
            return None
        text = path.read_text(encoding="utf-8")
    except (OSError, ValueError):
        return None
    block, body = _split(text)
    flags = parse_flags(block)
    times = parse_times(flags.get("times"))
    tier = (flags.get("tier") or "green").lower()
    runs_on = (flags.get("runs_on") or HERE).lower()
    persona = (flags.get("persona") or "mind").lower()
    results = (flags.get("results") or "log").lower()
    cap = _cap(flags.get("spend_cap_usd_month"))
    problems = []
    if not body.strip():
        problems.append("The practice has no brief below its flags.")
    if not times:
        problems.append("No valid times (write them like 10:00, 16:00).")
    if tier != "green":
        problems.append("Only green tier is allowed: a practice runs unattended and can never ask you.")
    if runs_on != HERE:
        problems.append(f"runs_on is {runs_on!r}; a practice runs only on this body for now.")
    if cap is None:
        problems.append("No spend cap: a practice without spend_cap_usd_month never runs.")
    if persona not in PERSONAS:
        problems.append(f"persona must be one of: {', '.join(PERSONAS)}.")
    if results not in RESULTS:
        problems.append(f"results must be one of: {', '.join(RESULTS)}.")
    pid = f"{source}/{shelf}/{slug}"
    return {
        "id": pid,
        "channel": CHANNEL_PREFIX + pid,
        "source": source,
        "shelf": shelf,
        "slug": slug,
        "title": flags.get("title") or slug.replace("-", " ").capitalize(),
        "what": flags.get("what", ""),
        "times": [t.strftime("%H:%M") for t in times],
        "days": parse_days(flags.get("days")),
        "runs_on": runs_on,
        "tier": tier,
        "model": flags.get("model") or None,
        "spend_cap_usd_month": cap,
        "persona": persona,
        "results": results,
        "objective": flags.get("objective", ""),
        "touches": flags.get("touches", ""),
        "brief": body.strip(),
        "text": text,
        "hash": text_hash(text),
        "path": str(path),
        "problems": problems,
    }


def _shelf_files(root: Path):
    if not root.is_dir():
        return
    for shelf_dir in sorted(p for p in root.iterdir() if p.is_dir()):
        for f in sorted(shelf_dir.glob("*.md")):
            yield shelf_dir.name, f


def discover(data_root) -> list:
    """Every practice on this body: the person's own first, then extensions'."""
    root = Path(data_root)
    out = []
    try:
        for shelf, f in _shelf_files(root / "practices"):
            p = read_practice(f, "mine", shelf)
            if p:
                out.append(p)
    except OSError:
        pass
    try:
        from . import extensions as ex
        for rec in ex._enabled_records(root):
            if rec.get("dormant"):
                continue
            ext_root = ex._layer_path(ex.extensions_dir(root) / rec["name"], "practices")
            if ext_root is None:
                continue
            for shelf, f in _shelf_files(ext_root):
                p = read_practice(f, rec["name"], shelf)
                if p:
                    out.append(p)
    except Exception as e:  # noqa: BLE001 - a bad extension never hides the person's own
        log.warning(f"Practices: extension shelves skipped ({e})")
    return out


def find(data_root, pid: str) -> dict | None:
    return next((p for p in discover(data_root) if p["id"] == pid), None)


# ── Ticks and the run log ────────────────────────────────────────────────────

def _state_path(data_root) -> Path:
    return Path(data_root) / "practices" / "state.json"


def _runs_path(data_root) -> Path:
    return Path(data_root) / "practices" / "runs.jsonl"


def read_state(data_root) -> dict:
    try:
        data = json.loads(_state_path(data_root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    ticks = data.get("ticked")
    fired = data.get("fired")
    return {"ticked": ticks if isinstance(ticks, dict) else {},
            "fired": [f for f in fired if isinstance(f, str)] if isinstance(fired, list) else []}


def write_state(data_root, state: dict) -> None:
    from .atomic_write import write_text_atomic
    path = _state_path(data_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    write_text_atomic(path, json.dumps(state, indent=2, sort_keys=True))


def tick_state(practice: dict, state: dict) -> str:
    """'ticked', 'unticked', or 'changed' (ticked once, but the text moved since)."""
    held = state["ticked"].get(practice["id"])
    if not held:
        return "unticked"
    return "ticked" if held == practice["hash"] else "changed"


def set_tick(data_root, pid: str, ticked: bool, seen_hash: str | None = None) -> dict:
    """Tick or untick. A tick names the text the person read (seen_hash)."""
    practice = find(data_root, pid)
    if practice is None:
        raise KeyError(pid)
    state = read_state(data_root)
    if ticked:
        if seen_hash != practice["hash"]:
            raise ValueError("The practice changed since you read it. Read it again, then tick.")
        if practice["problems"]:
            raise ValueError(practice["problems"][0])
        state["ticked"][pid] = practice["hash"]
    else:
        state["ticked"].pop(pid, None)
    write_state(data_root, state)
    log_run(data_root, pid, "ticked" if ticked else "unticked", "by you")
    return practice


def log_run(data_root, pid: str, outcome: str, note: str = "", **extra) -> dict:
    row = {"at": datetime.now().isoformat(timespec="seconds"), "id": pid,
           "outcome": outcome, "note": note}
    row.update(extra)
    try:
        path = _runs_path(data_root)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row) + "\n")
    except OSError as e:
        log.warning(f"Practices: run log not written ({e})")
    return row


def runs(data_root, pid: str | None = None, limit: int = 50) -> list:
    from .economy import _rows
    rows = [r for r in _rows(_runs_path(data_root)) if pid is None or r.get("id") == pid]
    return rows[-limit:][::-1]


def month_spend(data_root, channel: str, today: date | None = None) -> float:
    """USD this calendar month for one channel, priced like the economy view."""
    from . import economy as ec
    today = today or date.today()
    month = today.isoformat()[:7]
    root = Path(data_root)
    try:
        prices, _ = ec._catalogue(root)
    except Exception:  # noqa: BLE001
        prices = {}
    total = 0.0
    for row in ec._rows(root / "memory" / "cost_ledger.jsonl"):
        if str(row.get("channel") or "") != channel or str(row.get("ts") or "")[:7] != month:
            continue
        tokens = tuple(int(ec._num(row.get(k))) for k in ("input", "cache_read", "cache_write", "output"))
        cost = ec._cost(prices, row, tokens)
        total += cost[0] if cost else 0.0
    return round(total, 6)


# ── Running ──────────────────────────────────────────────────────────────────

def is_practice_channel(channel) -> bool:
    return isinstance(channel, str) and channel.startswith(CHANNEL_PREFIX)


def shelf_name(channel) -> str:
    """The name a running practice is shown under: its shelf's ('Steward')."""
    parts = channel[len(CHANNEL_PREFIX):].split("/") if is_practice_channel(channel) else []
    shelf = parts[1] if len(parts) > 2 else "practice"
    return SHELVES.get(shelf, {}).get("title", shelf.capitalize()).replace("The ", "")


def model_for(channel) -> str | None:
    return _MODELS.get(channel)


def is_running(pid: str) -> bool:
    """True while a run of this practice is in flight."""
    with _RUNNING_LOCK:
        return pid in _RUNNING


def _claim(pid: str) -> bool:
    """Take the in-flight slot for pid; False when another run already holds it."""
    with _RUNNING_LOCK:
        if pid in _RUNNING:
            return False
        _RUNNING.add(pid)
        return True


def _release(pid: str) -> None:
    with _RUNNING_LOCK:
        _RUNNING.discard(pid)


_RESULT_LINES = {
    "log": "Keep what you find in your reply: its first lines go into the run log the person reads.",
    "palace": "File what is worth keeping with palace_add_drawer, then say in a line what you filed.",
    "diary": "If something is worth keeping, write it to today's daily log with memory_log in your own voice, then say in a line what you kept.",
}


def prompt(practice: dict) -> str:
    """The brief as sent: the person's boundaries first, then the practice."""
    lines = [
        f"[SYSTEM:PRACTICE {practice['id']}] A practice the person ticked on the "
        f"{shelf_name(practice['channel'])}'s shelf: "
        f"\"{practice['title']}\". Nobody reads this turn as chat and nothing is sent anywhere.",
        "",
        "Boundaries the person set (keep inside them):",
        "- Green tier only. Anything that needs an approval is refused at once; note it and move on.",
        f"- Spend: at most ${practice['spend_cap_usd_month']:.2f} this month, across all runs.",
    ]
    if practice["touches"]:
        lines.append(f"- It may touch: {practice['touches']}. Nothing else.")
    if practice["objective"]:
        lines.append(f"- It answers the person's objective: {practice['objective']}")
    lines += [
        "- Never read, list or inspect keyring, credential, token, .env, SSH or AWS key files.",
        "- Bounded turn: commit each step before starting the next.",
        f"- {_RESULT_LINES[practice['results']]}",
        "",
        practice["brief"],
    ]
    return "\n".join(lines)


def _shape(practice: dict):
    return STEWARD_SHAPE if practice["persona"] == "steward" else None


async def send_agent_silent(scheduler, prompt: str, channel_id: str, shape=None) -> str:
    """Run a prompt for its side effects only and return what the mind said.

    Nothing is spoken to any channel. ``shape`` (the Steward's office, or None
    for the mind's own prompt) rides this turn alone.
    """
    from . import memory as _memory
    from .agent import watchdog_progress
    from .scheduler import _agent_deadline

    shaped = _memory.PROMPT_SHAPE.set(shape)
    try:
        clock = {"t": None}

        # An ACTIVITY WATCHDOG, not a human surface: it only feeds
        # `_agent_deadline` (I-015), and marks the turn surface-less so a red
        # gate fail-closes at once instead of waiting on a card nobody sees.
        def _beat(*a, **k):
            clock["t"] = _time.monotonic()
        _beat = watchdog_progress(_beat)

        resp = await _agent_deadline(
            scheduler.agent.respond(prompt, channel_id=channel_id, progress=_beat,
                                    origin="system"),
            f"silent turn [{channel_id}]",
            activity=lambda: clock["t"])
        if resp is None:
            log.warning(f"Practice [{channel_id}] DID NOT COMPLETE — abandoned by the "
                        f"watchdog; its turn was dropped.")
            return ""
        log.info(f"Practice [{channel_id}] complete")
        return resp or ""
    except Exception as e:
        log.exception(f"Practice [{channel_id}] error: {e}")
        return ""
    finally:
        _memory.PROMPT_SHAPE.reset(shaped)


async def run(scheduler, practice: dict, data_root, why: str = "scheduled") -> dict:
    """Run one practice now, inside its flags. Returns the run-log row.

    A practice already in flight is skipped at once: the same practice never
    runs twice at the same time, and the duplicate never touches its model.
    """
    pid = practice["id"]
    state = read_state(data_root)
    if tick_state(practice, state) != "ticked":
        return log_run(data_root, pid, "skipped", "Not ticked for this text.")
    if practice["problems"]:
        return log_run(data_root, pid, "skipped", practice["problems"][0])
    if not _claim(pid):
        return log_run(data_root, pid, "skipped", "Already running.")
    try:
        return await _run_claimed(scheduler, practice, data_root, why)
    finally:
        _release(pid)


async def _run_claimed(scheduler, practice: dict, data_root, why: str) -> dict:
    """One claimed run: the spend check, the turn itself, then the run log."""
    pid, channel = practice["id"], practice["channel"]
    before = month_spend(data_root, channel)
    if before >= practice["spend_cap_usd_month"]:
        return log_run(data_root, pid, "skipped",
                       f"Spend cap reached: ${before:.2f} of ${practice['spend_cap_usd_month']:.2f} this month.")
    if practice["model"]:
        _MODELS[channel] = practice["model"]
    try:
        said = await send_agent_silent(scheduler, prompt(practice), channel, shape=_shape(practice))
    finally:
        _MODELS.pop(channel, None)
    cost = max(0.0, month_spend(data_root, channel) - before)
    return log_run(data_root, pid, "ran" if said else "ran, no reply", why,
                   said=(said or "")[:SAID_CHARS], usd=round(cost, 4))


def due(practices: list, state: dict, now: datetime) -> list:
    """(practice, slot key) for each ticked practice whose slot is open now."""
    out = []
    today = now.strftime("%Y-%m-%d")
    for p in practices:
        if tick_state(p, state) != "ticked" or p["problems"] or DAYS[now.weekday()] not in p["days"]:
            continue
        for hhmm in p["times"]:
            key = f"{today} {hhmm} {p['id']}"
            if key in state["fired"]:
                continue
            hh, mm = hhmm.split(":")
            at = now.replace(hour=int(hh), minute=int(mm), second=0, microsecond=0)
            if now >= at and (now - at).total_seconds() < SLOT_GRACE_SEC:
                out.append((p, key))
    return out


async def loop(scheduler, data_root):
    """Once a minute: run each ticked practice whose slot has come, one at a time."""
    try:
        await asyncio.sleep(BOOT_GRACE_SEC)
        while True:
            try:
                now = datetime.now(CET)
                state = read_state(data_root)
                for practice, key in due(discover(data_root), state, now):
                    # Claim the slot on disk BEFORE the turn: a restart never fires it twice.
                    state = read_state(data_root)
                    today = now.strftime("%Y-%m-%d")
                    state["fired"] = [f for f in state["fired"] if f[:10] == today] + [key]
                    write_state(data_root, state)
                    log.info(f"Practice [{practice['id']}]: firing")
                    await run(scheduler, practice, data_root)
            except Exception as e:  # noqa: BLE001
                log.exception(f"Practices tick error: {e}")
            await asyncio.sleep(60)
    except asyncio.CancelledError:
        log.info("Practices loop cancelled.")


def start(scheduler):
    """Start the practices loop on the scheduler's event loop. Never raises."""
    try:
        data_root = Path(scheduler._memory_dir).parent
        scheduler._practices_task = asyncio.ensure_future(loop(scheduler, data_root))
        log.info("Shelves: practices loop started (only ticked practices run).")
    except Exception as e:  # noqa: BLE001
        log.warning(f"Shelves: practices loop could not be started: {e}")
