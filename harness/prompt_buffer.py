"""THE HELD THOUGHT: prompts written while a turn runs wait in a side buffer.

While the mind is working on a turn, the operator can keep writing. Nothing
written then reaches the mind. Each prompt is HELD: stamped with a sha256, the
turn it was written during, and the time, and kept here in the order written.

The harness alone decides when a turn has ended. A held prompt is bound to the
turn that was running when it was written, and it becomes ready only once that
turn has left the agent's own running set (``Agent._running_turns``, kept in
``Agent.respond``'s finally, after every tool loop and retry). Model text never
ends a turn. A drone the turn dispatched may still be at work after the turn
ends; its report comes back as a turn of its own, so it does not hold the
buffer shut. The Tower shows it beside the buffer so the operator knows.

At the end of a turn the Tower lays the ready prompts out in its harness tray,
with no model involved. For each, the operator chooses:

  discard   it is dropped and never sent
  insert    it rides along with the operator's next prompt
  carry     it is sent, on its own, as the next prompt

``compose`` builds the user message for insert and carry. It always tells the
mind, in the harness's voice, that the text was written BEFORE the last result,
so a stale thought is not read as a reaction to what the mind just did.

Held text lives only here and, once sent, in the conversation as a user message.
It never enters the system prompt, so the cached stable prefix is untouched.

Nothing here calls a model. State is one small JSON file, written atomically,
so a restart of the body does not lose a thought.
"""
from __future__ import annotations

import hashlib
import json
import threading
import time
from pathlib import Path
from typing import Iterable

from harness.atomic_write import write_text_atomic

CHANNEL = "tower"
MAX_HELD = 24              # a stack, not an archive
MAX_CHARS = 20000          # one held prompt; the composer's own limit is looser
PREVIEW_CHARS = 140        # the shortened line the tray shows before the fold-out
MAX_IMAGES = 5             # the composer's own per-message cap (tower/app.py _IMG_MAX_COUNT)
MAX_IMAGE_CHARS = 7_200_000  # one data URL: 5 MiB of image, base64, plus its header


class HoldRefused(ValueError):
    """A request the buffer refuses; the message is safe to show the operator."""


def running_turn(agent, channel: str = CHANNEL) -> str | None:
    """The turn the harness is running on ``channel`` right now, or None.

    Read from the agent's own maps, the same ones halt relies on. Never raises."""
    try:
        running = set(getattr(agent, "_running_turns", ()) or ())
        channels = dict(getattr(agent, "__dict__", {}).get("_running_channels", {}) or {})
    except Exception:
        return None
    for turn_id, ch in channels.items():
        if ch == channel and turn_id in running:
            return turn_id
    return None


def turn_is_running(agent, turn_id: str | None) -> bool:
    if not turn_id:
        return False
    try:
        return turn_id in (getattr(agent, "_running_turns", ()) or ())
    except Exception:
        return False


def _sha(text: str, turn_id: str | None, ts: float, images: list[str] = ()) -> str:
    raw = f"{turn_id or '-'}\n{ts:.6f}\n{text}"
    for image in images:  # a held screenshot is part of what was written
        raw += "\n" + hashlib.sha256(image.encode("utf-8")).hexdigest()
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _images(images) -> list[str]:
    """The screenshots held with a prompt, as the composer's data URLs."""
    if images is None:
        return []
    if not isinstance(images, list) or not all(isinstance(i, str) for i in images):
        raise HoldRefused("Images must be a list of data URLs.")
    if len(images) > MAX_IMAGES:
        raise HoldRefused(f"A held prompt keeps at most {MAX_IMAGES} images.")
    for image in images:
        if not image.startswith("data:image/") or len(image) > MAX_IMAGE_CHARS:
            raise HoldRefused("One of the images could not be held — try re-attaching it.")
    return list(images)


def _clock(ts: float) -> str:
    return time.strftime("%H:%M:%S UTC", time.gmtime(ts))


class PromptBuffer:
    """The ordered stack of held prompts, persisted at ``path``."""

    def __init__(self, path: str | Path | None = None):
        self._path = Path(path) if path else None
        self._lock = threading.Lock()
        self._items: list[dict] = []
        self._load()

    # ── persistence ──
    def _load(self) -> None:
        if not self._path or not self._path.exists():
            return
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
            self._items = [i for i in data.get("held", []) if isinstance(i, dict) and i.get("sha")]
        except Exception:
            self._items = []

    def _save(self) -> None:
        if not self._path:
            return
        self._path.parent.mkdir(parents=True, exist_ok=True)
        write_text_atomic(self._path, json.dumps({"held": self._items}, indent=1))

    # ── the operator's acts ──
    def hold(self, text: str, turn_id: str | None, now: float | None = None,
             images: list[str] | None = None, wake: str | None = None) -> dict:
        """Hold one prompt. ``wake`` names the self-wake it was held for
        (harness/wake_hold.py): such a prompt stays sealed while that hold lasts."""
        text = (text or "").strip()
        images = _images(images)
        if not text and not images:
            raise HoldRefused("Nothing to hold.")
        if len(text) > MAX_CHARS:
            raise HoldRefused(f"A held prompt is limited to {MAX_CHARS} characters.")
        ts = time.time() if now is None else now
        with self._lock:
            if len(self._items) >= MAX_HELD:
                raise HoldRefused(f"The buffer holds at most {MAX_HELD} prompts. "
                                  "Discard or send some first.")
            item = {"sha": _sha(text, turn_id, ts, images), "text": text,
                    "turn_id": turn_id, "ts": ts}
            if images:
                item["images"] = images
            if wake:
                item["wake"] = str(wake)
            self._items.append(item)
            self._save()
        return dict(item)

    def attach(self, sha: str, images: list[str] | None, now: float | None = None) -> dict:
        """Add screenshots to a prompt already held.

        The sha stays the stamp of the thought as it was first written; the
        late images are counted and timed apart, so the mind is told they
        joined after the prompt was held. Refuses past the per-message cap."""
        images = _images(images)
        if not images:
            raise HoldRefused("No image to attach.")
        ts = time.time() if now is None else now
        with self._lock:
            item = next((i for i in self._items if i["sha"] == sha), None)
            if item is None:
                raise HoldRefused("That held prompt is gone (already sent or discarded).")
            have = len(item.get("images") or [])
            if have + len(images) > MAX_IMAGES:
                raise HoldRefused(f"A held prompt keeps at most {MAX_IMAGES} images; "
                                  f"it has {have}, and {len(images)} would make {have + len(images)}.")
            item["images"] = (item.get("images") or []) + images
            item["late_images"] = int(item.get("late_images") or 0) + len(images)
            item["late_ts"] = ts
            self._save()
            out = dict(item)
        return out

    def discard(self, sha: str) -> bool:
        with self._lock:
            before = len(self._items)
            self._items = [i for i in self._items if i["sha"] != sha]
            if len(self._items) == before:
                return False
            self._save()
        return True

    def discard_all(self) -> int:
        with self._lock:
            n = len(self._items)
            self._items = []
            self._save()
        return n

    # ── reading ──
    def items(self, agent=None, hushed: bool = False) -> list[dict]:
        """The stack in the order written, each with its readiness.

        ``hushed``: a self-wake hold is on, so prompts held for it stay sealed."""
        with self._lock:
            items = [dict(i) for i in self._items]
        for pos, item in enumerate(items, 1):
            held_open = (turn_is_running(agent, item.get("turn_id"))
                         or bool(hushed and item.get("wake")))
            item["position"] = pos
            item["ready"] = not held_open
            item["short"] = item["sha"][:12]
            item["preview"] = _preview(item["text"])
            item["folded"] = item["preview"] != item["text"]
            item["written"] = _clock(item["ts"])
            # The tray polls this: it gets a count, never the image bytes.
            item["image_count"] = len(item.pop("images", None) or [])
        return items

    def take(self, shas: Iterable[str], agent=None, attached: int = 0,
             hushed: bool = False) -> list[dict]:
        """Remove and return the named prompts, in the order written.

        Refuses, removing nothing, if any is unknown or its turn still runs:
        the harness, not the page, decides that a turn has ended. Refuses too
        when their screenshots plus the ``attached`` ones already in the
        composer would pass the chat's per-message cap: the send would be
        refused AFTER the tray let go, and the held prompts would be lost."""
        wanted = list(dict.fromkeys(s for s in shas if s))
        if not wanted:
            raise HoldRefused("No held prompt named.")
        with self._lock:
            by_sha = {i["sha"]: i for i in self._items}
            missing = [s for s in wanted if s not in by_sha]
            if missing:
                raise HoldRefused("A held prompt is gone (already sent or discarded).")
            still = [s for s in wanted if turn_is_running(agent, by_sha[s].get("turn_id"))
                     or (hushed and by_sha[s].get("wake"))]
            if still:
                raise HoldRefused("The turn these were written during is still running. "
                                  "They open when it ends.")
            shots = attached + sum(len(by_sha[s].get("images") or []) for s in wanted)
            if shots > MAX_IMAGES:
                raise HoldRefused(f"That send would carry {shots} images; a message "
                                  f"takes at most {MAX_IMAGES}. Send fewer at once.")
            taken = [dict(i) for i in self._items if i["sha"] in wanted]
            self._items = [i for i in self._items if i["sha"] not in wanted]
            self._save()
        return taken


def _preview(text: str) -> str:
    first = text.strip().split("\n", 1)[0]
    if len(first) > PREVIEW_CHARS:
        return first[:PREVIEW_CHARS - 1].rstrip() + "…"
    if first != text.strip():
        return first + " …"
    return first


def compose(held: list[dict], current: str = "") -> str:
    """The user message for insert (``current`` given) or carry (none).

    Held prompts come first, in the order written, each under its stamp; the
    operator's current prompt, written after the result, comes last. The
    harness's note opens the message so the mind reads the held text as what
    it is: thoughts from before the last result."""
    if not held:
        raise HoldRefused("No held prompt to send.")
    current = (current or "").strip()
    n = len(held)
    noun = "prompt" if n == 1 else f"{n} prompts"
    woke = sorted({str(i["wake"]) for i in held if i.get("wake")})
    if woke:
        opener = (f"[Harness · prompt buffer] The operator wrote the held {noun} below "
                  f"while your own {' / '.join(w.lower() for w in woke)} turn was due "
                  "or running. The harness held them so the two turns would not "
                  "collide, and sends them now that it has ended. They were written "
                  "before your last result: some may already be answered by it.")
    else:
        opener = (f"[Harness · prompt buffer] The operator wrote the held {noun} below "
                  "while your previous turn was still running, before they saw its result. "
                  "Read them as earlier thoughts, not as reactions to your last reply: some "
                  "may already be answered or overtaken by it. The operator has seen your "
                  "result and chose to send them.")
    lines = [opener]
    for pos, item in enumerate(held, 1):
        turn = (item.get("turn_id") or "")[:8] or "none"
        shots = len(item.get("images") or [])
        late = min(shots, int(item.get("late_images") or 0))
        stamp = f" · {shots} image{'' if shots == 1 else 's'} attached" if shots else ""
        if late:
            stamp += f" ({late} added at {_clock(item.get('late_ts') or item['ts'])}, after it was held)"
        lines.append("")
        lines.append(f"── Held prompt {pos} of {n} · sha {item['sha'][:12]} "
                     f"· written {_clock(item['ts'])} during turn {turn}" + stamp + " ──")
        lines.append(item["text"] or "(an image, no text)")
    if current:
        lines.append("")
        lines.append("── Current prompt (written after the result) ──")
        lines.append(current)
    return "\n".join(lines)
