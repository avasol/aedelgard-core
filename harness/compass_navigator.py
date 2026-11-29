"""compass_navigator.py — autonomous heading selection.

After each completed turn, scores the recent conversation against the headings
this body already knows (its own corridor registry) and shifts the compass
corridor if the evidence is unambiguous.

Design:
  - Conservative: only shifts when signal gap is clear (DOMINANCE_RATIO)
  - Non-destructive: never touches corridors opened by the user
  - Transparent: every auto-shift is logged
  - Zero API cost: pure local pattern scoring
  - Generic: candidates are the body's own headings; patterns come from each
    heading's name plus an optional `keywords` list in config/visions/<slug>.json
"""
from __future__ import annotations

import json
import logging
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

log = logging.getLogger("aedelgard.compass")

MIN_WINNER_SCORE: float = 3.0
DOMINANCE_RATIO:  float = 2.0
LOOKBACK_TURNS:   int   = 8
AUTO_BEARING:     str   = "auto-navigated"

# I-065: a heading the user just cleared must not be re-opened by the navigator
# on its own say-so. A clear is honoured for this long before auto-navigation
# may resume — long enough for the "clear" turn's own words to age out.
CLEAR_COOLDOWN_SEC: float = 120.0

# Tools whose presence in the CURRENT turn make that turn's evidence the mind's
# own steering, not fresh conversation signal.
_TURN_BLOCKING_TOOLS = frozenset({"compass_clear", "compass_set"})


def is_conversation_channel(channel_id) -> bool:
    """ALLOWLIST of channels where a human is actually talking.

    "tower" (the Tower chat) and numeric Discord channel ids. Everything else
    (reflection, morning, goodnight, heartbeat, wake, job_watcher, knock-*, and
    any system channel added later) is excluded BY DEFAULT, not by memory.
    2026-10-05: a silent reflection tick's dream thread steered a live heading.
    """
    ch = str(channel_id or "")
    return ch == "tower" or ch.isdigit()


def _last_user_text(messages: list[dict]) -> str:
    for msg in reversed(messages or []):
        if msg.get("role") != "user":
            continue
        content = msg.get("content", "")
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            for block in content:
                if isinstance(block, dict) and block.get("type") == "text":
                    return block.get("text", "") or ""
            # a tool_result-only user message is not the human; keep looking
            continue
    return ""


def _is_real_user_message(msg) -> bool:
    """True for a user message the human actually wrote.

    A tool_result-only user message is plumbing the API inserted, not a turn
    boundary: "the last human word" must skip it.
    """
    if not isinstance(msg, dict) or msg.get("role") != "user":
        return False
    content = msg.get("content", "")
    if isinstance(content, str):
        return True
    if isinstance(content, list):
        return any(isinstance(b, dict) and b.get("type") == "text"
                   for b in content)
    return False


def _turn_start(messages: list[dict]) -> int:
    """Index of the last real human user message (0 when there is none)."""
    for i in range(len(messages) - 1, -1, -1):
        if _is_real_user_message(messages[i]):
            return i
    return 0


def _tool_use_names(msg) -> frozenset[str]:
    """Names of the tool_use blocks in an assistant message (empty otherwise)."""
    if not isinstance(msg, dict):
        return frozenset()
    content = msg.get("content", "")
    if not isinstance(content, list):
        return frozenset()
    return frozenset(str(b.get("name")) for b in content
                     if isinstance(b, dict) and b.get("type") == "tool_use"
                     and b.get("name"))


def _window_after_clear(messages: list[dict]) -> Optional[list[dict]]:
    """Conversation window that starts after the most recent compass_clear.

    Pre-clear talk is not evidence about where the mind should head NOW — a
    clear is the human saying "that heading is done". The window opens at the
    next real human message; when there is none yet, the caller gets None
    (i.e. "no post-clear evidence at all").
    """
    for i in range(len(messages) - 1, -1, -1):
        if "compass_clear" not in _tool_use_names(messages[i]):
            continue
        for j in range(i + 1, len(messages)):
            if _is_real_user_message(messages[j]):
                return messages[j:]
        return None
    return messages


def _compass_op_ran_this_turn(messages: list[dict]) -> bool:
    """True when compass_clear/compass_set ran in the current (last) turn."""
    for msg in messages[_turn_start(messages):]:
        if _tool_use_names(msg) & _TURN_BLOCKING_TOOLS:
            return True
    return False


def _closed_age_seconds(stamp) -> Optional[float]:
    """Age in seconds of an ISO timestamp, or None when absent/unparsable."""
    if not isinstance(stamp, str) or not stamp.strip():
        return None
    try:
        when = datetime.fromisoformat(stamp.strip())
    except ValueError:
        return None
    now = datetime.now(timezone.utc) if when.tzinfo else datetime.now()
    return (now - when).total_seconds()


def _cleared_recently(compass_mod) -> bool:
    """True when the newest corridor was closed inside CLEAR_COOLDOWN_SEC.

    Covers a clear that left no tool_use in the transcript (e.g. the Tower UI's
    DELETE /api/compass). Entries with no closed_at — or an unreadable one —
    never block: a mock registry without timestamps must stay navigable.
    """
    try:
        recent = compass_mod.history(1)
    except Exception:
        return False
    newest = recent[0] if recent else None
    if not isinstance(newest, dict):
        return False
    age = _closed_age_seconds(newest.get("closed_at"))
    return age is not None and age < CLEAR_COOLDOWN_SEC


def is_deliberate(corridor: dict | None) -> bool:
    """A heading the mind set on purpose: it carries a written bearing that the
    navigator did not write. Such a heading changes only by compass_set, out loud."""
    if not corridor:
        return False
    bearing = (corridor.get("bearing") or "").strip()
    return bool(bearing) and bearing != AUTO_BEARING


def _turn_weights(n: int) -> list[float]:
    return [max(0.3, 1.0 - i * 0.1) for i in range(n)]


def _name_pattern(name: str) -> Optional[re.Pattern]:
    """Compile a heading name into a word-boundary pattern.

    Separators ("-", "_", spaces) in the name match any single separator
    (space, "-", "_") or none at all.
    """
    name = (name or "").strip()
    if not name:
        return None
    parts: list[str] = []
    for ch in name:
        if ch in " -_":
            parts.append(r"[\s_-]?")
        else:
            parts.append(re.escape(ch))
    try:
        return re.compile(r"\b" + "".join(parts) + r"\b", re.IGNORECASE)
    except re.error:
        return None


def _keyword_patterns(name: str, config_dir) -> list[re.Pattern]:
    """Read optional regex keywords for a heading from config/visions/<slug>.json."""
    if not config_dir:
        return []
    try:
        from . import compass as _compass
        slug = _compass.slug(name)
    except Exception:
        return []
    if not slug:
        return []
    path = Path(config_dir) / "visions" / f"{slug}.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(data, dict):
        return []
    kws = data.get("keywords")
    if not isinstance(kws, list):
        return []
    out: list[re.Pattern] = []
    for kw in kws:
        if not isinstance(kw, str):
            continue
        try:
            out.append(re.compile(kw, re.IGNORECASE))
        except re.error:
            continue
    return out


def _patterns_for(name: str, config_dir) -> list[re.Pattern]:
    pats: list[re.Pattern] = []
    np = _name_pattern(name)
    if np is not None:
        pats.append(np)
    pats.extend(_keyword_patterns(name, config_dir))
    return pats


def _score_text(text: str, patterns: list[re.Pattern]) -> float:
    return sum(1.0 for p in patterns if p.search(text))


def _repo_shoulders(available, config_dir):
    """Map each heading to the repo records bound to it (1-to-many shoulders).

    A repo belongs to heading ``v`` when its bound ``heading`` slug matches
    ``slug(v)`` (registry ``config/repos.json`` beside ``config_dir``), or when
    its slug is listed in that heading's profile ``repos``
    (``visions/<slug>.json``). Entirely generic — no project, client or repo
    name is ever hardcoded.
    """
    out = {v: [] for v in available}
    if not config_dir:
        return out
    try:
        from . import compass as _compass
        from . import compass_profile as _cprof
        from . import repos as _repos
        registered = _repos.list_repos(Path(config_dir).parent)
    except Exception:
        return out
    for v in available:
        try:
            s = _compass.slug(v)
        except Exception:
            continue
        hits = []
        for r in registered:
            heading = r.get("heading") or ""
            if heading and _compass.slug(heading) == s:
                hits.append(r)
        try:
            prof = _cprof.load(config_dir, s)
            listed = {str(x) for x in (prof.get("repos") or [])}
        except Exception:
            listed = set()
        if listed:
            for r in registered:
                if r.get("slug") in listed and r not in hits:
                    hits.append(r)
        out[v] = hits
    return out


def _matches_repo(text, low, rec):
    path = rec.get("path") or ""
    if path and path.lower() in low:
        return True
    slug = rec.get("slug") or ""
    if slug:
        try:
            return bool(re.search(re.escape(slug), text, re.IGNORECASE))
        except re.error:
            return slug.lower() in low
    return False


def score_conversation(messages: list[dict], available: list[str],
                       config_dir=None) -> dict[str, float]:
    # I-065: a cleared heading is not re-opened by words spoken before the clear.
    window = _window_after_clear(list(messages or []))
    if window is None:
        return {v: 0.0 for v in available}
    texts: list[str] = []
    for msg in reversed(window[-LOOKBACK_TURNS * 2:]):
        content = msg.get("content", "")
        if isinstance(content, str):
            texts.append(content)
        elif isinstance(content, list):
            for block in content:
                if isinstance(block, dict) and block.get("type") == "text":
                    texts.append(block.get("text", ""))
        if len(texts) >= LOOKBACK_TURNS:
            break
    weights = _turn_weights(len(texts))
    compiled = {v: _patterns_for(v, config_dir) for v in available}
    shoulders = _repo_shoulders(available, config_dir)
    scores: dict[str, float] = {v: 0.0 for v in available}
    for i, text in enumerate(texts):
        w = weights[i] if i < len(weights) else 0.3
        low = text.lower()
        for vision in available:
            scores[vision] += _score_text(text, compiled[vision]) * w
            # A physical sight of the repo's path or slug is a shoulder signal:
            # it names where the work lives, even when the heading name is never
            # spoken. Two such turns clear MIN_WINNER_SCORE on their own.
            for rec in shoulders.get(vision, []):
                if _matches_repo(text, low, rec):
                    scores[vision] += 2.0 * w
    return scores


def auto_shift_compass(messages: list[dict], config_dir=None,
                       channel_id=None) -> Optional[str]:
    """Score the conversation and shift the compass corridor if warranted.

    Returns the new corridor name if shifted, None otherwise.

    Shifts only (a) after a conversation turn (allowlisted channel, and not a
    [SYSTEM:...] turn), (b) away from an empty heading or one the navigator
    itself chose; never from a user-set or deliberate mind-set heading, and
    (c) a current score of 0 is "no evidence", so the bar is doubled.
    channel_id=None (direct callers, tests) skips the channel gate only.
    """
    try:
        from . import compass as _compass

        if channel_id is not None and not is_conversation_channel(channel_id):
            return None
        if _compass_op_ran_this_turn(list(messages or [])):
            # compass_clear / compass_set ran in this very turn: the human (or the
            # mind, out loud) just spoke about the heading. Not ours to overrule.
            log.debug("compass_navigator: compass op ran this turn — standing down")
            return None
        if _last_user_text(messages).lstrip().startswith("[SYSTEM:"):
            return None

        # Available = only the headings this body already knows.
        available = [c.get("name", "") for c in _compass._load()
                     if isinstance(c, dict) and c.get("name")]
        if not available:
            return None

        scores = score_conversation(messages, available, config_dir=config_dir)
        if not scores or all(v == 0.0 for v in scores.values()):
            return None

        winner = max(scores, key=lambda k: scores[k])
        winner_score = scores[winner]

        if winner_score < MIN_WINNER_SCORE:
            return None

        # Get current heading
        current_corridor = _compass.current()
        if current_corridor is None and _cleared_recently(_compass):
            log.debug("compass_navigator: recently cleared — honouring cooldown")
            return None
        current_name = (current_corridor or {}).get("name", "") or ""
        current_set_by = (current_corridor or {}).get("set_by", "mind")

        # Deference clause: never auto-override a user-set heading
        if current_name and current_set_by == "user":
            log.debug("compass_navigator: current heading set by user — deferring")
            return None
        # ...nor one the mind set deliberately (it has its own bearing).
        if current_name and is_deliberate(current_corridor):
            log.debug("compass_navigator: current heading is deliberate — deferring")
            return None

        current_slug = _compass.slug(current_name) if current_name else ""
        winner_slug  = _compass.slug(winner)

        if current_slug and current_slug == winner_slug:
            return None  # already there

        current_score = scores.get(current_name, 0.0) if current_name else 0.0
        if current_name and current_score == 0.0 and winner_score < MIN_WINNER_SCORE * DOMINANCE_RATIO:
            return None  # zero is no evidence, not evidence against
        if current_name and winner_score < current_score * DOMINANCE_RATIO:
            log.debug(
                f"compass_navigator: {winner}={winner_score:.1f} vs "
                f"{current_name}={current_score:.1f} — insufficient dominance"
            )
            return None

        _compass.set_compass(winner, bearing=AUTO_BEARING, set_by="mind")
        log.info(
            f"compass_navigator: AUTO-SHIFT {current_name!r} → {winner!r} "
            f"(score {winner_score:.1f} vs {current_score:.1f})"
        )
        # Announce it in the reply itself (presentation only, never journaled).
        try:
            from .response_status import note_heading_shift
            note_heading_shift(current_name, winner)
        except Exception:
            pass
        # Broadcast to all open Tower frontends so the bubble appears immediately.
        try:
            from tower.app import _compass_push  # only available in body mode
            _compass_push({"type": "heading_switch", "name": winner,
                           "slug": _compass.slug(winner), "set_by": "mind",
                           "from": current_name})
        except Exception:
            pass  # not in body mode, or tower not started yet
        return winner

    except Exception as exc:
        log.warning(f"compass_navigator.auto_shift_compass: {exc}")
        return None
