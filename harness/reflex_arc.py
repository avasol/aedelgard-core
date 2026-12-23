"""THE REFLEX ARC — self-made commands for the body (SPEC_reflex_arc.md).

A command is a declarative recipe: a named list of shell steps, each run
through the existing run_shell path and each classified by the existing
safety gate at run time. No new execution path exists. This module holds the
logic with its side effects injected (run_step, ask, classify), so the agent
supplies the real shell runner and the real approval routing.
"""

from __future__ import annotations

import json
import os
import platform
import re
from datetime import date, datetime
from pathlib import Path

# ── constants ───────────────────────────────────────────────────────────

NAME_RE = re.compile(r"^[a-z][a-z0-9-]{1,39}$")
PLACEHOLDER_RE = re.compile(r"\{(\w+)\}")
DEFAULT_ARG_PATTERN = r"^[A-Za-z0-9._/:-]{1,200}$"
# A non-zero exit marker on its own ("[exit 1]", "[exit code: 2]", "[exit: 127]").
_EXIT_MARK_RE = re.compile(r"\[exit(?:\s+code)?\s*:?\s*-?[1-9]\d*\]", re.IGNORECASE)

DIGEST_MARKER = "## Command ledger — today's runs"
MAX_DIGEST_RECORDS = 20
MAX_INDEX_ENTRIES = 30
MAX_INDEX_BYTES = 3072
_FIELD_CAP = 120
# A recipe may declare the raw CLI patterns it owns (docs/SPEC_shell_discipline.md).
MAX_SHADOWS = 16
MAX_SHADOW_CHARS = 200
SHADOW_RE_PREFIX = "re:"

_TIER_ORDER = {"green": 0, "yellow": 1, "red": 2, "defcon": 3}


class RecipeError(Exception):
    """A recipe could not be resolved, parsed, or validated."""


# ── resolution ──────────────────────────────────────────────────────────

def commands_dir(memory_dir) -> Path:
    """The commands dir resolves like the skills dir: an explicit env
    override, else a sibling of memory/ under the same data root."""
    explicit = os.environ.get("AEDELGARD_COMMANDS_DIR")
    if explicit:
        return Path(explicit)
    return Path(memory_dir).parent / "commands"


def load_recipe(commands_dir, name: str) -> dict:
    """Load and validate one recipe by name. Raises RecipeError on any
    traversal, bad name, missing file, or schema violation."""
    if not isinstance(name, str) or not NAME_RE.match(name):
        raise RecipeError(f"invalid command name: {name!r}")
    path = Path(commands_dir) / f"{name}.json"
    if not path.is_file():
        raise RecipeError(f"no such command: {name}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise RecipeError(f"command {name} is not valid JSON: {e}")
    if not isinstance(data, dict):
        raise RecipeError(f"command {name} is not an object")
    if data.get("name") != name:
        raise RecipeError(
            f"command {name}: declared name {data.get('name')!r} does not match file")
    steps = data.get("steps")
    if isinstance(steps, list):
        # A flat list of steps applies to every body (OS-agnostic shorthand).
        if not steps or not all(isinstance(s, str) and s for s in steps):
            raise RecipeError(
                f"command {name}: a 'steps' list must hold non-empty strings")
        data["steps"] = {"windows": list(steps), "posix": list(steps)}
        steps = data["steps"]
    if not isinstance(steps, dict):
        raise RecipeError(f"command {name}: 'steps' must be an object")
    ok = False
    for key in ("windows", "posix"):
        val = steps.get(key)
        if isinstance(val, list) and val and all(isinstance(s, str) for s in val):
            ok = True
    if not ok:
        raise RecipeError(
            f"command {name}: 'steps' needs a non-empty windows or posix list")
    data.setdefault("stale", False)
    shadows = data.get("shadows")
    if shadows is not None:
        data["shadows"] = _validate_shadows(name, shadows)
    return data


def _validate_shadows(name: str, shadows) -> list:
    """Validate a recipe's optional `shadows` list — the raw CLI patterns it
    owns. Raises RecipeError on any bad type, empty/oversized entry, too many
    entries, or invalid `re:` regex."""
    if not isinstance(shadows, list):
        raise RecipeError(
            f"command {name}: 'shadows' must be a list of pattern strings")
    if not shadows:
        raise RecipeError(f"command {name}: 'shadows' must not be empty")
    if len(shadows) > MAX_SHADOWS:
        raise RecipeError(
            f"command {name}: at most {MAX_SHADOWS} shadows are allowed")
    out = []
    for pattern in shadows:
        if not isinstance(pattern, str) or not pattern.strip():
            raise RecipeError(
                f"command {name}: every shadow must be a non-empty string")
        if len(pattern) > MAX_SHADOW_CHARS:
            raise RecipeError(
                f"command {name}: shadow {pattern[:40]!r}... is longer than "
                f"{MAX_SHADOW_CHARS} chars")
        if pattern.startswith(SHADOW_RE_PREFIX):
            body = pattern[len(SHADOW_RE_PREFIX):]
            if not body.strip():
                raise RecipeError(
                    f"command {name}: shadow regex {pattern!r} must not be empty")
            try:
                re.compile(body)
            except re.error as e:
                raise RecipeError(
                    f"command {name}: shadow regex {pattern!r} is invalid: {e}")
        out.append(pattern)
    return out


# ── argument validation + rendering ─────────────────────────────────────

def _declared_args(recipe: dict) -> dict:
    args = recipe.get("args") or {}
    if not isinstance(args, dict):
        raise RecipeError("recipe 'args' must be an object")
    return args


def _resolve_args(recipe: dict, supplied: dict) -> dict:
    declared = _declared_args(recipe)
    supplied = supplied or {}
    if not isinstance(supplied, dict):
        raise RecipeError("supplied args must be an object")
    for key in supplied:
        if key not in declared:
            raise RecipeError(f"undeclared argument: {key}")
    resolved: dict = {}
    for key, spec in declared.items():
        spec = spec if isinstance(spec, dict) else {}
        pattern = spec.get("pattern", DEFAULT_ARG_PATTERN)
        if key in supplied:
            value = supplied[key]
        elif "default" in spec:
            value = spec["default"]
        else:
            raise RecipeError(f"missing required argument: {key}")
        if not isinstance(value, str):
            raise RecipeError(f"argument {key} must be a string")
        if "\n" in value or "\r" in value:
            raise RecipeError(f"argument {key} must not contain a newline")
        try:
            matched = re.fullmatch(pattern, value)
        except re.error as e:
            raise RecipeError(f"argument {key}: bad pattern: {e}")
        if not matched:
            raise RecipeError(f"argument {key} does not match its pattern")
        resolved[key] = value
    return resolved


def _render_one(step: str, resolved: dict) -> str:
    def sub(m):
        key = m.group(1)
        if key not in resolved:
            raise RecipeError(f"unknown placeholder: {{{key}}}")
        return resolved[key]
    return PLACEHOLDER_RE.sub(sub, step)


def render_steps(recipe: dict, args: dict, os_key: str) -> list:
    """Render the recipe's steps for one OS, with the optional verify step
    appended last. Raises RecipeError on any bad argument or placeholder."""
    resolved = _resolve_args(recipe, args)
    steps = recipe.get("steps") or {}
    raw = steps.get(os_key) or []
    out = [_render_one(s, resolved) for s in raw]
    verify = recipe.get("verify") or {}
    if isinstance(verify, dict):
        v = verify.get(os_key)
        if isinstance(v, str) and v:
            out.append(_render_one(v, resolved))
    return out


# ── the safety gate ─────────────────────────────────────────────────────

def _os_key(system=None) -> str:
    system = platform.system() if system is None else system
    return "windows" if system == "Windows" else "posix"


def os_key(system=None) -> str:
    """Map a platform.system() value to a recipe OS key."""
    return _os_key(system)


def highest_tier(steps, classify=None) -> str:
    """The highest safety tier over every step: red > yellow > green."""
    if classify is None:
        from harness.safety import classify_command as classify
    top = "green"
    for step in steps:
        tier = classify(step)
        if _TIER_ORDER.get(tier, 0) > _TIER_ORDER.get(top, 0):
            top = tier
    return top


def is_failed_output(text: str) -> bool:
    """Substance check on a step's output — never the exit code alone."""
    if not isinstance(text, str):
        return False
    if text.startswith("[error]") or text.startswith("[BLOCKED]"):
        return True
    if "[exit code:" in text:
        return True
    if _EXIT_MARK_RE.search(text):
        return True
    try:
        from harness.tools import _TIMEOUT_MSG
        prefix = _TIMEOUT_MSG.split("{", 1)[0]
        if prefix and text.startswith(prefix):
            return True
    except Exception:
        pass
    return False


# ── the ledger ──────────────────────────────────────────────────────────

def _ledger_path(ledger_dir, name: str) -> Path:
    return Path(ledger_dir) / f"{name}.jsonl"


def _read_ledger(ledger_dir, name=None) -> list:
    """Read one command's ledger records. With no name, read every ledger in
    the dir (name order), which is what a whole-ledger view wants."""
    if name is None:
        ldir = Path(ledger_dir)
        if not ldir.is_dir():
            return []
        out: list = []
        for f in sorted(ldir.glob("*.jsonl")):
            out.extend(_read_ledger(ldir, f.stem))
        return out
    path = _ledger_path(ledger_dir, name)
    if not path.is_file():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def _append_ledger(ledger_dir, name: str, record: dict) -> None:
    path = _ledger_path(ledger_dir, name)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(record) + "\n")


def _mark_stale(commands_dir, name: str) -> None:
    """Rewrite the recipe file with stale: true, preserving every other field."""
    path = Path(commands_dir) / f"{name}.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if not isinstance(data, dict):
        return
    data["stale"] = True
    try:
        path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    except OSError:
        pass


def _previous_verdict(records: list):
    """The most recent ok/fail verdict, looking back past refused/unavailable."""
    for rec in reversed(records):
        v = rec.get("verdict")
        if v in ("ok", "fail"):
            return v
    return None


def _linked_skill_slug(recipe: dict):
    """The skill slug a recipe names in its ``skill`` field, or None when it
    names nothing usable (a bare slug only — never a path)."""
    slug = (recipe or {}).get("skill")
    if not isinstance(slug, str):
        return None
    slug = slug.strip()
    if slug.lower().startswith("skill:"):
        slug = slug.split(":", 1)[1].strip()
    if not slug:
        return None
    if "/" in slug or "\\" in slug or slug.startswith("."):
        return None
    return slug


def _record_linked_skill_use(commands_dir, recipe) -> None:
    """Best-effort: a recipe that names the skill it was born of counts as a
    use of that skill (skills/.usage.json, a sibling of commands/). Any
    failure here is swallowed — telemetry must never fail a command run."""
    try:
        slug = _linked_skill_slug(recipe)
        if not slug:
            return
        skills_dir = Path(commands_dir).parent / "skills"
        if not (skills_dir / f"{slug}.md").is_file():
            return
        from harness import skill_usage
        skill_usage.record_skill_use(skills_dir, slug)
    except Exception:
        pass


# ── the run ─────────────────────────────────────────────────────────────

async def _deny_all(_text, _tier) -> bool:
    """Default approval surface: when no one can be asked, nothing red is
    approved (the run then records a clean refusal)."""
    return False


def _sanctified_tier(data_root, commands_dir, name, resolved_args) -> tuple:
    """The tier a red local recipe may flow at when sealed & safe: (tier, note).

    Sanctification trusts the RECIPE's bytes, never the caller's arguments, so a
    metacharacter in a resolved argument refuses the downgrade even when the
    recipe declares an over-permissive pattern. Any plumbing failure (missing
    key, corrupt store, no recipe) also refuses: (``"red"``, ``""``).
    """
    try:
        from harness import sanctified as _sanct
        sealed, _ = _sanct.is_sanctified(data_root, commands_dir, name)
        args_ok, _ = _sanct.args_safe_for_sanctification(resolved_args)
        if not (sealed and args_ok):
            return "red", ""
        sha = _sanct.recipe_sha256(commands_dir, name)
    except Exception:
        return "red", ""
    return "yellow", f"sanctified (sha256:{sha[:8]})"


def _recipe_card(commands_dir, name, data_root):
    """The approval card's recipe metadata, or None (no local recipe to pin)."""
    if data_root is None:
        return None
    try:
        from harness import sanctified as _sanct
        return {"recipe_name": name,
                "recipe_sha256": _sanct.recipe_sha256(commands_dir, name)}
    except Exception:
        return None


def _ask_accepts_card(ask) -> bool:
    """True when ``ask`` can be handed a ``card=`` keyword.

    Legacy approval callbacks speak ``ask(text, tier)`` only — a card must never
    turn a working gate into a TypeError, so the signature is asked first.
    """
    import inspect
    try:
        sig = inspect.signature(ask)
    except (TypeError, ValueError):
        return False
    for param in sig.parameters.values():
        if param.name == "card":
            return True
        if param.kind is inspect.Parameter.VAR_KEYWORD:
            return True
    return False


def _named_first_order(first, middle, third) -> bool:
    """True for the ``(name, commands_dir, ledger_dir)`` call order. The legacy
    shape puts a directory first, so a string first slot is the tell; when both
    outer slots are strings, a real recipe in the middle dir settles it."""
    if not isinstance(first, str) or isinstance(first, os.PathLike):
        return False
    if isinstance(third, os.PathLike):
        return True
    try:
        return bool(NAME_RE.match(first)) and (
            Path(middle) / f"{first}.json").is_file()
    except (TypeError, OSError):
        return False


async def run_recipe(commands_dir, ledger_dir, name, args=None, *, run_step,
                     ask=None, os_key=None, classify=None, ledger_name=None,
                     stale=None, mark_stale=None, adjudicate=None,
                     data_root=None) -> str:
    """Load, validate, gate, run, and record one recipe. Returns the result
    text the mind sees. Never raises for a bad recipe — it refuses cleanly.

    Two call orders are accepted: the named-first
    ``run_recipe(name, commands_dir, ledger_dir)`` and the legacy
    ``run_recipe(commands_dir, ledger_dir, name, args)``.
    """
    if _named_first_order(commands_dir, ledger_dir, name):
        name, commands_dir, ledger_dir = commands_dir, ledger_dir, name
    if ask is None:
        ask = _deny_all
    if os_key is None:
        os_key = _os_key()
    args = args or {}
    version = ""
    note = ""
    steps_run = 0
    verdict = "refused"
    result = ""
    _ledger_name = ledger_name or name

    def record():
        rec = {
            "ts": datetime.now().isoformat(timespec="seconds"),
            "name": _ledger_name,
            "version": version,
            "args": args,
            "os": os_key,
            "steps_run": steps_run,
            "verdict": verdict,
            "note": note,
        }
        _append_ledger(ledger_dir, _ledger_name, rec)
        return rec

    # A name that cannot even be resolved writes no record.
    if not isinstance(name, str) or not NAME_RE.match(name):
        return f"[refused] invalid command name: {name!r}"

    try:
        recipe = load_recipe(commands_dir, name)
    except RecipeError as e:
        note = str(e)
        record()
        return f"[refused] {e}"

    version = str(recipe.get("version", ""))

    if recipe.get("stale") or stale is True:
        born = recipe.get("born_of", "")
        note = f"stale — playbook: {born}"
        record()
        return (f"[refused] command '{name}' is stale. Its playbook is: {born}. "
                f"Re-author it (a write into commands/) to un-stale it.")

    try:
        steps = render_steps(recipe, args, os_key)
        resolved_args = _resolve_args(recipe, args)
    except RecipeError as e:
        note = str(e)
        record()
        return f"[refused] {e}"

    if not steps:
        verdict = "unavailable"
        note = f"no steps for {os_key}"
        record()
        return f"[unavailable] command '{name}' is not available on this body."

    tier = highest_tier(steps, classify=classify)
    _adj_reasons: list[str] = []
    _adj_denied = False
    _adj_escalated = False
    if adjudicate is not None:
        # SecurityAdjudicator: every step is evidence, before any ask or run.
        # Exceptions are swallowed; enforce/delegate may raise, hard-deny, or delegate-allow.
        _classify = classify
        if _classify is None:
            from harness.safety import classify_command as _classify
        _eff_tiers: list[str] = []
        for _step in steps:
            _st = _classify(_step)
            _det_tier = _st          # the deterministic tier, before Jev
            try:
                _dec = adjudicate(_step, _st)
                if _dec is not None and getattr(_dec, "tier", None) == "deny":
                    _adj_denied = True
                    for _r in (getattr(_dec, "reasons", None) or []):
                        if _r not in _adj_reasons:
                            _adj_reasons.append(_r)
                elif _dec is not None and getattr(_dec, "mode", None) == "delegate" and getattr(_dec, "tier", None) == "yellow" and _st in ("red", "defcon"):
                    _st = "yellow"
                elif _dec is not None and getattr(_dec, "tier", None) in ("red", "defcon"):
                    if _TIER_ORDER.get(_dec.tier, 0) > _TIER_ORDER.get(_st, 0):
                        _st = _dec.tier
                    if _TIER_ORDER.get(_dec.tier, 0) > _TIER_ORDER.get(_det_tier, 0):
                        _adj_escalated = True   # Jev raised this step above its tier
                    for _r in (getattr(_dec, "reasons", None) or []):
                        if _r not in _adj_reasons:
                            _adj_reasons.append(_r)
            except Exception:
                pass
            _eff_tiers.append(_st)
        if _eff_tiers:
            tier = max(_eff_tiers, key=lambda t: _TIER_ORDER.get(t, 0))
    if _adj_denied:
        note = "adjudicator-denied"
        record()
        try:
            from harness.adjudicator import format_hard_deny_reason
            return f"{format_hard_deny_reason(_adj_reasons)} Recipe: {name}"
        except Exception:
            return f"[BLOCKED BY SECURITY ADJUDICATOR (Jev)] Recipe denied: {name}" 
    # ── SANCTIFICATION (SPEC_sanctified_recipes.md §2.4) ────────────────────
    # A local recipe whose exact bytes are sealed, run with metacharacter-free
    # arguments, and NOT escalated by Jev flows at yellow (audited, zero cards).
    # Hard floor: defcon never downgrades, a Jev deny or escalation never
    # downgrades, metacharacter arguments never downgrade, and only local
    # commands/<name>.json recipes pass data_root at all.
    _sanct_note = ""
    if tier == "red" and data_root is not None and not _adj_escalated:
        tier, _sanct_note = _sanctified_tier(
            data_root, commands_dir, name, resolved_args)
    if tier in ("red", "defcon"):
        listing = "\n".join(f"  {i + 1}. {s}" for i, s in enumerate(steps))
        _why = ""
        if _adj_reasons:
            try:
                from harness.adjudicator import format_card_reason
                _why = "\n" + format_card_reason(_adj_reasons)
            except Exception:
                _why = f"\nRaised to {tier} by Security Adjudicator: {', '.join(_adj_reasons)}."
        text = (f"Command '{name}' has {tier}-tier steps and needs your approval "
                f"before anything runs:{_why}\n{listing}")
        # The card names the recipe and its pinned bytes so the Tower can offer
        # "allow & sanctify" (legacy 2-arg ask callbacks stay compatible).
        _card = _recipe_card(commands_dir, name, data_root)
        approved = (await ask(text, tier, card=_card)
                    if _card is not None and _ask_accepts_card(ask)
                    else await ask(text, tier))
        if not approved:
            note = "red-tier denied"
            record()
            return (f"[BLOCKED] Denied — the user did not approve this red-tier "
                    f"command: {name}")

    outputs = []
    failed = False
    for step in steps:
        out = await run_step(step)
        steps_run += 1
        outputs.append((step, out))
        if is_failed_output(out):
            failed = True
            break

    verdict = "fail" if failed else "ok"
    note = "stopped at first failing step" if failed else _sanct_note

    lines = []
    for step, out in outputs:
        lines.append(f"$ {step}")
        if out:
            lines.append(str(out).rstrip())
    result = "\n".join(lines).strip()

    # A recipe that names its skill counts as a use of it (best-effort, and
    # only once the steps actually ran).
    if steps_run:
        _record_linked_skill_use(commands_dir, recipe)

    # The staleness verdict is decided *before* the record is written, so the
    # note that explains it lands on disk with the failing run itself (and so
    # shows up in the goodnight digest) instead of only in memory.
    if verdict == "fail":
        prior = _previous_verdict(_read_ledger(ledger_dir, _ledger_name))
        if prior == "fail":
            if mark_stale is not None:
                mark_stale()
            else:
                _mark_stale(commands_dir, name)
            note = "two consecutive fails — marked stale"

    record()

    return result


# ── writes into commands/ ───────────────────────────────────────────────

def is_command_path(path, commands_dir) -> bool:
    """True when a write target resolves inside the commands dir."""
    try:
        target = Path(path).resolve()
        root = Path(commands_dir).resolve()
    except (OSError, ValueError):
        return False
    return target == root or root in target.parents


# ── the armoury index ───────────────────────────────────────────────────

def _first_clause(text: str) -> str:
    text = (text or "").strip()
    for sep in (";", ".", "—", " - "):
        if sep in text:
            text = text.split(sep, 1)[0].strip()
            break
    return text


def armoury_index_text(commands_dir, extra=None, *, data_root=None) -> str:
    """A compact, cache-friendly list of the mind's own commands. Empty when
    there are none; broken recipes are skipped, never raised.

    With ``data_root``, an intact sanctified recipe is marked ``[sanctified]``
    so the mind can say which of its own commands already carry an operator's
    trust pin (SPEC_sanctified_recipes.md §3)."""
    cdir = Path(commands_dir)
    entries = []
    _sealed: set = set()
    if data_root is not None:
        try:
            from harness import sanctified as _sanct
            _sealed = {r["name"] for r in
                       _sanct.list_sanctified(data_root, cdir) if r.get("intact")}
        except Exception:
            _sealed = set()
    if cdir.is_dir():
        for f in sorted(cdir.glob("*.json")):
            try:
                recipe = load_recipe(cdir, f.stem)
            except RecipeError:
                continue
            name = recipe.get("name", f.stem)
            purpose = str(recipe.get("purpose", "") or "")[:_FIELD_CAP]
            success = _first_clause(str(recipe.get("success", "") or ""))[:_FIELD_CAP]
            line = f"- `{name}` — {purpose} — success: {success}"
            if recipe.get("stale"):
                line += " — ⚠ STALE"
            else:
                shadows = recipe.get("shadows") or []
                if shadows:
                    line += " — owns: " + ", ".join(str(s) for s in shadows)
            if name in _sealed:
                line += " [sanctified]"
            entries.append(line)
            if len(entries) >= MAX_INDEX_ENTRIES:
                break
    for e in (extra or []):
        if len(entries) >= MAX_INDEX_ENTRIES:
            break
        try:
            purpose = str(e.get("purpose", "") or "")[:_FIELD_CAP]
            success = _first_clause(str(e.get("success", "") or ""))[:_FIELD_CAP]
            line = (f"- `{e['name']}` — {purpose} — success: {success}"
                    f" — from extension {e['ext']}")
            if e.get("stale"):
                line += " — ⚠ STALE"
        except (KeyError, TypeError, AttributeError):
            continue
        entries.append(line)
    if not entries:
        return ""
    header = "# The Armoury — commands you can run by name"
    out = [header] + entries
    text = "\n".join(out)
    while len(text.encode("utf-8")) > MAX_INDEX_BYTES and len(out) > 1:
        out.pop()
        text = "\n".join(out)
    return text


# ── the goodnight digest ────────────────────────────────────────────────

def ledger_digest(ledger_dir, day) -> str:
    """Today's command runs, capped, for the daily log. Empty when none."""
    ldir = Path(ledger_dir)
    if not ldir.is_dir():
        return ""
    records = []
    for f in sorted(ldir.glob("*.jsonl")):
        for line in f.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            ts = rec.get("ts", "")
            try:
                when = datetime.fromisoformat(ts)
            except (ValueError, TypeError):
                continue
            if when.tzinfo is not None:
                # A ledger line written with an offset ("Z", "+01:00") is read
                # as local time, so a mixed ledger still sorts.
                when = when.astimezone().replace(tzinfo=None)
            if when.date() != day:
                continue
            records.append((when, rec))
    if not records:
        return ""
    records.sort(key=lambda x: x[0])
    records = records[-MAX_DIGEST_RECORDS:]
    lines = [DIGEST_MARKER]
    for when, rec in records:
        note = rec.get("note", "")
        line = f"{when.strftime('%H:%M')} {rec.get('name', '?')} -> {rec.get('verdict', '?')}"
        if note:
            line += f" ({note})"
        lines.append(line)
    return "\n".join(lines)


def goodnight_digest(ledger_dir, day=None) -> str:
    """The goodnight digest of the command ledger — today's runs by default."""
    return ledger_digest(ledger_dir, date.today() if day is None else day)
