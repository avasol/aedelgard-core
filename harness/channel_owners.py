"""OWNERS — who the body will listen to (SPEC_channels.md §5/§6, C2).

The body, not the channel, decides who the owner is. Bindings live in core
state ``channels/owners.json``; the default place lives in
``channels/routing.json``. Both ride the mind. A stranger's message is counted
and dropped before any prompt is built; pairing codes are the only text the
body reads from an unbound sender, and only compared, never stored.

Stdlib only. No processes, no network.
"""
from __future__ import annotations

import asyncio
import base64
import hmac
import json
import logging
import os
import secrets
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from .response_status import present
from harness import channel_migration

log = logging.getLogger("aedelgard.channels")

# (owners root, ext) keys already warned about an unpaired channel.
_UNPAIRED_WARNED: set = set()

CODE_TTL_SECONDS = 600
MAX_PAIR_ATTEMPTS = 20
MAX_TEXT_CHARS = 32000
MAX_ATTACHMENTS = 8
MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024

# A fixed list of short, distinct, lowercase, unambiguous English words.
# Codes are three of these joined by single spaces.
WORDS = [
    "able", "acid", "acorn", "actor", "adobe", "after", "again", "agent",
    "agile", "alarm", "album", "alert", "alien", "alley", "almond", "alpha",
    "amber", "amble", "anchor", "angle", "ankle", "apple", "april", "apron",
    "arbor", "arch", "arena", "argon", "arrow", "ash", "aspen", "atlas",
    "atom", "attic", "aunt", "autumn", "avenue", "axis", "azure", "bacon",
    "badge", "bagel", "baker", "balcony", "balloon", "bamboo", "banana",
    "bandit", "banjo", "banner", "barley", "basil", "basket", "beacon",
    "beaver", "bench", "berry", "bicycle", "birch", "bishop", "bison",
    "blanket", "blossom", "blue", "board", "bonus", "border", "bottle",
    "boulder", "bracket", "branch", "brave", "bread", "breeze", "bridge",
    "bright", "bronze", "brook", "brush", "bubble", "bucket", "buffalo",
    "bugle", "bundle", "bunny", "burrow", "butter", "button", "cabin",
    "cactus", "camera", "candle", "canoe", "canyon", "carbon", "carpet",
    "carrot", "castle", "cedar", "cello", "chalk", "cherry", "chess",
    "chime", "cider", "cinema", "circle", "citrus", "clay", "clever",
    "cliff", "cloud", "clover", "coast", "cobalt", "cocoa", "coffee",
    "comet", "compass", "copper", "coral", "cotton", "cougar", "coyote",
    "crane", "crater", "crayon", "cream", "cricket", "crimson", "crystal",
    "cymbal", "daisy", "dance", "dandy", "dawn", "delta", "denim", "desert",
    "diamond", "diesel", "dinner", "dolphin", "domino", "donut", "dragon",
    "drum", "dune", "eagle", "earth", "easel", "echo", "eclipse", "elbow",
    "elder", "ember", "emerald", "engine", "envelope", "ermine", "ethics",
    "fabric", "falcon", "fable", "fancy", "feather", "fennel", "ferry",
    "fiddle", "field", "fig", "finch", "flame", "flute", "forest", "fossil",
    "fountain", "fox", "freckle", "frost", "galaxy", "garden", "garlic",
    "gazelle", "gecko", "ginger", "glacier", "globe", "glove", "gold",
    "granite", "grape", "grass", "gravel", "green", "guitar", "gull",
    "hammer", "harbor", "hazel", "heron", "hickory", "honey", "hornet",
    "horse", "hotel", "hunter", "igloo", "indigo", "iris", "island",
    "ivory", "jacket", "jaguar", "jasmine", "jelly", "jewel", "jigsaw",
    "jungle", "juniper", "kayak", "kettle", "kitten", "koala", "ladder",
    "lagoon", "lantern", "lark", "laser", "lattice", "lava", "lemon",
    "leopard", "lever", "lilac", "lily", "linen", "lion", "lizard",
    "lobster", "lotus", "lumber", "lunar", "lynx", "magnet", "mango",
    "maple", "marble", "marigold", "meadow", "melon", "meteor", "midnight",
    "mint", "mirror", "mitten", "monsoon", "moon", "moose", "mosaic",
    "moss", "mountain", "muffin", "mulberry", "mustard", "nectar", "needle",
    "nickel", "noodle", "north", "nutmeg", "oasis", "ocean", "olive",
    "onyx", "opal", "orange", "orbit", "orchid", "otter", "owl", "oyster",
    "paddle", "palace", "panda", "pansy", "papaya", "parrot", "pastel",
    "peach", "pearl", "pebble", "pelican", "penguin", "pepper", "petal",
    "piano", "pigeon", "pillow", "pine", "pixel", "planet", "plum",
    "pocket", "polar", "pollen", "pomelo", "poppy", "prairie", "prism",
    "puffin", "pumpkin", "puzzle", "quartz", "quilt", "rabbit", "raccoon",
    "radish", "rainbow", "raven", "ribbon", "river", "robin", "rocket",
    "rose", "ruby", "rustic", "saddle", "saffron", "sage", "salmon",
    "sandal", "sapphire", "saturn", "scarlet", "scooter", "seashell",
    "shadow", "silver", "siren", "sketch", "sky", "slate", "sleigh",
    "snow", "socket", "solar", "sonnet", "sparrow", "spider", "spiral",
    "spring", "spruce", "squash", "squirrel", "star", "statue", "steam",
    "stone", "storm", "straw", "stream", "summit", "sunset", "swallow",
    "sweater", "syrup", "table", "tangerine", "tapestry", "teapot",
    "temple", "thistle", "thunder", "tiger", "timber", "toffee", "tomato",
    "topaz", "torch", "tortoise", "tower", "tractor", "trail", "tulip",
    "tundra", "turtle", "twilight", "umbrella", "unicorn", "valley",
    "vanilla", "velvet", "violet", "violin", "volcano", "voyage", "walnut",
    "walrus", "water", "weasel", "whale", "wheat", "willow", "window",
    "winter", "wizard", "wombat", "wonder", "yarrow", "yellow", "yogurt",
    "zebra", "zenith", "zephyr", "zinnia",
]


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


# Billing/quota failure hints. A depleted prepayment key is NOT a timeout: it
# will fail identically on every retry until the human tops it up or switches
# brains, so the notice must say so rather than send them round again.
_BILLING_HINTS = (
    "402", "payment required", "prepayment", "depleted", "credit balance",
    "insufficient_quota", "quota exceeded", "billing", "out of credits",
    "over quota",
)


def _is_vision_error(exc) -> bool:
    """True when an inbound turn died at the body's vision guard. The body
    knows the exact cause (a text-only brain cannot see waiting images), so the
    notice must say it rather than blame the way to the provider."""
    try:
        from .providers import ProviderVisionError
    except Exception:
        return False
    return isinstance(exc, ProviderVisionError)


def failure_notice(exc) -> str:
    """An honest, human-facing notice for an inbound turn that died.

    Names the real cause instead of defaulting to a fabricated "timed out":
    a billing/quota stop reads as billing, a genuine timeout reads as a
    timeout, and anything else is honestly generic.
    """
    msg = str(exc or "")
    low = msg.lower()
    if _is_vision_error(exc):
        return ("My brain couldn't respond — this model is text-only and cannot "
                "see the images waiting in this conversation. Switch to a "
                "vision-capable brain, or clear the images first.")
    if any(h in low for h in _BILLING_HINTS):
        return ("My brain couldn't respond — the provider stopped us on "
                "credits/quota (billing). Top up the key or switch brains, "
                "then try again.")
    if isinstance(exc, (asyncio.TimeoutError, TimeoutError)) \
            or "timed out" in low or "timeout" in low:
        return ("My brain timed out — the provider took too long to answer. "
                "Please try again.")
    return ("My brain failed to respond — something went wrong on the way to "
            "the provider. Please try again.")


def _atomic_write(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    os.replace(tmp, path)


class Owners:
    """Bindings, pairing codes, the default place and stranger counts."""

    # Process-wide so every Owners instance of the same mind shares them
    # (SPEC_channels.md §5: the Tower pairs, the channel process consumes).
    _lock = threading.Lock()
    _codes: dict = {}       # (root, ext) -> (code, expires_at)
    _attempts: dict = {}    # (root, ext) -> wrong try_pair count
    _strangers: dict = {}   # (root, ext) -> {"count", "last_at"}

    def __init__(self, mind_root):
        self.root = Path(mind_root)
        self.dir = self.root / "channels"
        self._key = str(self.root.resolve())

    def _k(self, ext) -> tuple:
        return (self._key, str(ext))

    # ── files ────────────────────────────────────────────────────────────
    def _owners_path(self) -> Path:
        return self.dir / "owners.json"

    def _routing_path(self) -> Path:
        return self.dir / "routing.json"

    def _load_owners(self) -> dict:
        try:
            data = json.loads(self._owners_path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        if not isinstance(data, dict):
            return {}
        out = {}
        for ext, rows in data.items():
            if not isinstance(rows, list):
                continue
            clean = []
            for row in rows:
                if isinstance(row, dict) and row.get("sender") is not None:
                    clean.append(row)
            out[str(ext)] = clean
        return out

    def _save_owners(self, data: dict) -> None:
        _atomic_write(self._owners_path(), data)

    def _load_routing(self) -> dict:
        try:
            data = json.loads(self._routing_path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    # ── bindings ─────────────────────────────────────────────────────────
    def bound(self, ext) -> list:
        return list(self._load_owners().get(str(ext), []))

    def is_owner(self, ext, sender) -> bool:
        sender = str(sender)
        return any(str(b.get("sender")) == sender for b in self.bound(ext))

    def bind(self, ext, sender, name=None, conv=None) -> None:
        ext = str(ext)
        sender = str(sender)
        data = self._load_owners()
        rows = data.setdefault(ext, [])
        for row in rows:
            if str(row.get("sender")) == sender:
                if name is not None:
                    row["name"] = name
                if conv is not None:
                    row["conv"] = conv
                self._save_owners(data)
                return
        rows.append({"sender": sender, "name": name, "conv": conv,
                     "bound_at": _now_iso()})
        self._save_owners(data)

    def unbind(self, ext, sender) -> None:
        ext = str(ext)
        sender = str(sender)
        data = self._load_owners()
        rows = data.get(ext)
        if not rows:
            return
        data[ext] = [r for r in rows if str(r.get("sender")) != sender]
        self._save_owners(data)

    # ── pairing ──────────────────────────────────────────────────────────
    def start_pairing(self, ext, now=None) -> str:
        ext = str(ext)
        if now is None:
            now = time.time()
        code = " ".join(secrets.choice(WORDS) for _ in range(3))
        with self._lock:
            self._codes[self._k(ext)] = (code, now + CODE_TTL_SECONDS)
            self._attempts.pop(self._k(ext), None)
        return code

    # Short alias kept so callers may mint a code without the "-ing" suffix.
    start_pair = start_pairing

    def try_pair(self, ext, sender, text, conv=None, name=None, now=None) -> bool:
        ext = str(ext)
        if not isinstance(text, str):
            return False
        if now is None:
            now = time.time()
        key = self._k(ext)
        with self._lock:
            entry = self._codes.get(key)
            if entry is None:
                return False
            code, expires = entry
            if now > expires:
                self._codes.pop(key, None)
                self._attempts.pop(key, None)
                return False
            candidate = " ".join(text.split()).lower()
            # compare_digest only accepts the same type on both sides and raises
            # TypeError for non-ASCII str input on some builds; comparing UTF-8
            # bytes keeps a stranger's accented/emoji text a clean failed attempt.
            candidate_b = candidate.encode("utf-8", "surrogatepass")
            code_b = code.encode("utf-8", "surrogatepass")
            if not hmac.compare_digest(candidate_b, code_b):
                self._attempts[key] = self._attempts.get(key, 0) + 1
                if self._attempts[key] >= MAX_PAIR_ATTEMPTS:
                    self._codes.pop(key, None)
                    self._attempts.pop(key, None)
                return False
            self._codes.pop(key, None)
            self._attempts.pop(key, None)
        self.bind(ext, sender, name=name, conv=conv)
        if self.default_place() is None and conv is not None:
            self.set_default_place(ext, conv)
        return True

    # ── default place ────────────────────────────────────────────────────
    def default_place(self):
        data = self._load_routing()
        place = data.get("default")
        if not isinstance(place, dict):
            return None
        ext = place.get("ext")
        conv = place.get("conv")
        if ext is None or conv is None:
            return None
        return {"ext": str(ext), "conv": str(conv)}

    def set_default_place(self, ext, conv) -> None:
        data = self._load_routing()
        if ext is None or conv is None:
            data["default"] = None
        else:
            data["default"] = {"ext": str(ext), "conv": str(conv)}
        _atomic_write(self._routing_path(), data)

    # ── strangers ────────────────────────────────────────────────────────
    def note_stranger(self, ext, sender, now=None) -> None:
        ext = str(ext)
        if now is None:
            now = time.time()
        key = self._k(ext)
        with self._lock:
            rec = self._strangers.setdefault(key, {"count": 0, "last_at": None})
            rec["count"] += 1
            rec["last_at"] = now

    def strangers(self, ext) -> dict:
        with self._lock:
            rec = self._strangers.get(self._k(ext))
            if rec is None:
                return {"count": 0, "last_at": None}
            return {"count": rec["count"], "last_at": rec["last_at"]}

    # ── conversations ────────────────────────────────────────────────────
    def conv_for(self, ext):
        ext = str(ext)
        rows = self.bound(ext)
        if not rows:
            return None
        place = self.default_place()
        if place and place["ext"] == ext:
            return place["conv"]
        for row in rows:
            conv = row.get("conv")
            if conv:
                return str(conv)
        return None


def unpaired_lines(owners, live) -> list:
    """One loud line per connected channel that has nobody paired."""
    out = []
    try:
        for name in sorted(live):
            try:
                ch = live.get(name)
                if ch is None:
                    continue
                try:
                    connected = ch.connected()
                except Exception:
                    continue
                if not connected:
                    continue
                if owners.bound(name):
                    continue
                count = owners.strangers(name)["count"]
                out.append(
                    f"\u26a0 **{name}:** connected, but nobody is paired, so "
                    f"every message is ignored ({count} so far). Type /coms in "
                    f"the app to pair."
                )
            except Exception:
                continue
    except Exception:
        pass
    return out


def _sniff_image(data: bytes):
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"GIF87a") or data.startswith(b"GIF89a"):
        return "image/gif"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def _safe_name(name) -> str:
    base = os.path.basename(str(name or ""))
    safe = "".join(c if (c.isascii() and (c.isalnum() or c in "._-")) else "_"
                   for c in base)
    return safe or "file"


def _accepts_kw(fn, name) -> bool:
    import inspect
    try:
        params = inspect.signature(fn).parameters.values()
    except (TypeError, ValueError):
        return False
    return any(p.name == name or p.kind is p.VAR_KEYWORD for p in params)


class InboundRouter:
    """Turns channel notifications into prompts, replies and notes."""

    def __init__(self, ext, owners, respond, send, command=None, mind_name="",
                 inbox=None, ask_choice=None, media=None, whose_move=None,
                 on_owner_turn=None, on_owner_turn_start=None):
        self.ext = ext
        self.owners = owners
        self.respond = respond
        self.send = send
        self.command = command
        self.mind_name = mind_name
        self.inbox = inbox
        self.ask_choice = ask_choice
        self.media = media
        self.whose_move = whose_move
        # Told about every unified owner-DM turn so the hub can mirror it onto
        # every other surface (the DM has no surface of its own to draw it on).
        self.on_owner_turn = on_owner_turn
        # Told when the unified owner-DM turn STARTS, so every other surface can
        # see the in-flight user prompt before the reply exists.
        self.on_owner_turn_start = on_owner_turn_start
        self._send_takes_reply_to = _accepts_kw(send, "reply_to")
        self._send_takes_pill_group_id = _accepts_kw(send, "pill_group_id")

    def _journal_key(self, conv) -> str:
        """'tower' for the unified owner DM, else the extension's own key."""
        return channel_migration.owner_journal_key(self.ext, conv, self.owners)

    def _is_owner_dm(self, conv) -> bool:
        return channel_migration.is_owner_dm(self.ext, conv, self.owners)

    def _claim_or_drop(self, params, text):
        """Answer a tapped pill first; False means "already answered, stop".

        A tap arriving from this surface carries the shared ``pill_group_id`` of
        the question it answers. The first tap on ANY surface wins the group, so
        a racing duplicate is retired here for $0.00 — no respond, no send.
        """
        gid = params.get("pill_group_id")
        if not gid:
            return True
        from . import pill_sync
        try:
            res = pill_sync.claim(gid, choice=text, surface="discord")
        except Exception as exc:
            log.warning(f"pill claim failed: {exc}")
            return True
        return bool(res.get("accepted"))

    def _open_group(self, reply) -> str:
        """The shared pill group this reply opens on 'tower', or '' for none."""
        from . import pills, pill_sync
        if not pills.enabled():
            return ""
        try:
            _, opts = pills.split(reply or "")
        except Exception:
            return ""
        if not opts:
            return ""
        try:
            return pill_sync.register_group(opts, channel="tower")
        except Exception as exc:
            log.warning(f"pill group registration failed: {exc}")
            return ""

    def _tell_owner_turn(self, user_text, reply_text, pill_group_id) -> None:
        """Mirror this DM turn onto the other surfaces; never breaks the turn."""
        fn = self.on_owner_turn
        if not callable(fn):
            return
        try:
            fn(user_text=user_text, reply_text=reply_text,
               origin_surface="discord", pill_group_id=pill_group_id)
        except Exception as exc:
            log.warning(f"owner-turn mirror failed: {exc}")

    def _tell_owner_turn_start(self, user_text) -> None:
        """Announce that this DM turn started; never breaks the turn."""
        fn = self.on_owner_turn_start
        if not callable(fn):
            return
        try:
            fn(user_text=user_text, origin_surface="discord")
        except Exception as exc:
            log.warning(f"owner-turn start failed: {exc}")

    def _reply_to(self, params):
        """The inbound message id this turn answers (SPEC_reply_threading)."""
        if os.environ.get("AEDELGARD_REPLY_THREADING", "1").strip() == "0":
            return None
        if not self._send_takes_reply_to:
            return None
        mid = params.get("message_id")
        if isinstance(mid, str) and mid.isdigit() and 1 <= len(mid) <= 32:
            return mid
        return None

    def _move_chip(self):
        """The whose-move chip for this reply, or None. Never raises."""
        if self.whose_move is None:
            return None
        try:
            return self.whose_move()
        except Exception as exc:
            log.warning(f"Whose-move chip failed: {exc}")
            return None

    def _warn_unpaired(self) -> None:
        try:
            if self.owners.bound(self.ext):
                return
            key = self.owners._k(self.ext)
            if key in _UNPAIRED_WARNED:
                return
            _UNPAIRED_WARNED.add(key)
            log.warning(f"{self.ext}: a message was ignored because nobody is "
                        f"paired yet. Type /coms in the app to pair.")
        except Exception:
            pass

    async def on_message(self, params) -> None:
        from .media import attachment_name
        conv = None
        try:
            if not isinstance(params, dict):
                return
            conv = params.get("conv")
            if not isinstance(conv, str):
                return
            sender = params.get("sender")
            if sender is None:
                return
            sender = str(sender)
            text = params.get("text")

            if not self.owners.is_owner(self.ext, sender):
                if isinstance(text, str) and self.owners.try_pair(
                        self.ext, sender, text, conv=conv,
                        name=params.get("sender_name")):
                    who = self.mind_name or "your mind"
                    await self.send(conv, f"Paired with {who}.")
                else:
                    self.owners.note_stranger(self.ext, sender)
                    self._warn_unpaired()
                return

            if not isinstance(text, str):
                text = ""
            if len(text) > MAX_TEXT_CHARS:
                await self.send(conv, "That message is too long (limit 32,000 "
                                      "characters). Please split it.")
                return

            notes = []
            images = []
            saved_notes = []
            attachments = params.get("attachments")
            if isinstance(attachments, list):
                for att in attachments[:MAX_ATTACHMENTS]:
                    if not isinstance(att, dict):
                        continue
                    name = att.get("name")
                    raw = att.get("data_b64")
                    if not isinstance(raw, str):
                        notes.append(f"skipped {name or 'attachment'}: no data")
                        continue
                    if len(raw) > MAX_ATTACHMENT_BYTES * 4 // 3 + 4:
                        notes.append(f"skipped {name or 'attachment'}: too large")
                        continue
                    try:
                        data = base64.b64decode(raw, validate=True)
                    except Exception:
                        notes.append(f"skipped {name or 'attachment'}: bad data")
                        continue
                    if len(data) > MAX_ATTACHMENT_BYTES:
                        notes.append(f"skipped {name or 'attachment'}: too large")
                        continue
                    kind = att.get("kind")
                    if kind == "image":
                        media = _sniff_image(data)
                        if media is None:
                            notes.append(f"skipped {name or 'image'}: "
                                         "unrecognised image")
                            continue
                        images.append({
                            "type": "image",
                            "source": {
                                "type": "base64",
                                "media_type": media,
                                "data": base64.b64encode(data).decode("ascii"),
                            },
                        })
                    else:
                        if self.inbox is None:
                            notes.append(f"skipped {name or 'file'}: no inbox")
                            continue
                        safe = _safe_name(name)
                        filename = f"{int(time.time() * 1000)}-{safe}"
                        try:
                            inbox = Path(self.inbox)
                            inbox.mkdir(parents=True, exist_ok=True)
                            (inbox / filename).write_bytes(data)
                        except OSError as exc:
                            notes.append(f"skipped {name or 'file'}: {exc}")
                            continue
                        saved_notes.append(f"[file saved to inbox: {filename}]")

            if notes:
                await self.send(conv, "Skipped or saved: " + "; ".join(notes))

            text_parts = [text] if text else []
            text_parts.extend(saved_notes)
            joined = "\n".join(text_parts)

            if not images:
                content = joined
            else:
                content = list(images)
                if joined:
                    content.append({"type": "text", "text": joined})

            if not content:
                return

            # A tap that already won on another surface retires here for $0.00.
            if not self._claim_or_drop(params, joined):
                return

            owner_dm = self._is_owner_dm(conv)
            if owner_dm and not params.get("pill_group_id"):
                from . import pill_sync
                pill_sync.settle_for_freeform("tower", surface="discord")

            jkey = self._journal_key(conv)
            if owner_dm:
                from . import channel_models
                self._tell_owner_turn_start(joined)
                try:
                    with channel_models.owner_surface_scope(conv):
                        reply = await self.respond(content, jkey)
                except Exception:
                    # Never leave the active owner turn stuck "running".
                    self._tell_owner_turn(joined, "", "")
                    raise
            else:
                reply = await self.respond(content, jkey)
            if not reply or not str(reply).strip():
                text = present("(nothing to add — acknowledged.)",
                               move=self._move_chip())
            else:
                text = present(reply, move=self._move_chip())
            attachments = []
            if self.media:
                try:
                    records = self.media(jkey)
                except Exception:
                    records = []
                extras = []
                for rec in records or []:
                    if not isinstance(rec, dict):
                        continue
                    if len(attachments) >= MAX_ATTACHMENTS:
                        extras.append(str(rec.get("name") or rec.get("id") or "?"))
                        continue
                    path = rec.get("abs_path")
                    try:
                        data = Path(path).read_bytes()
                    except Exception:
                        continue
                    if len(data) > MAX_ATTACHMENT_BYTES:
                        continue
                    attachments.append({
                        "kind": rec.get("kind"),
                        "media_type": rec.get("media_type"),
                        "name": attachment_name(rec.get("name"), rec.get("media_type")),
                        "data_b64": base64.b64encode(data).decode("ascii"),
                    })
                if extras:
                    text += "\nNot attached (limit 8): " + ", ".join(extras)
            out_pgid = self._open_group(reply) if owner_dm else ""
            kwargs = {}
            if out_pgid and self._send_takes_pill_group_id:
                kwargs["pill_group_id"] = out_pgid
            reply_to = self._reply_to(params)
            if reply_to is not None:
                await self.send(conv, text, attachments or None,
                                reply_to=reply_to, **kwargs)
            elif attachments:
                await self.send(conv, text, attachments, **kwargs)
            else:
                await self.send(conv, text, **kwargs)
            if owner_dm:
                self._tell_owner_turn(joined, reply or "", out_pgid)
        except Exception as exc:
            log.warning(f"Channel inbound message failed: {type(exc).__name__}: {exc!r}")
            # Never fail silently: the user's turn would just vanish. Best-effort
            # notice only — a broken send path must not raise in turn.
            try:
                if isinstance(conv, str):
                    await self.send(conv, failure_notice(exc))
            except Exception:
                pass
            return

    async def on_command(self, params) -> None:
        conv = None
        try:
            if not isinstance(params, dict):
                return
            conv = params.get("conv")
            if not isinstance(conv, str):
                return
            sender = params.get("sender")
            if sender is None:
                return
            sender = str(sender)
            if not self.owners.is_owner(self.ext, sender):
                self.owners.note_stranger(self.ext, sender)
                self._warn_unpaired()
                return
            if self.command is None:
                return
            args = params.get("args")
            if not isinstance(args, str):
                args = ""
            if len(args) > 4000:
                await self.send(conv, "That command is too long for a command "
                                      "(4,000 characters at most).")
                return
            result = await self.command(params.get("name"), conv,
                                        self._journal_key(conv), args)
            if isinstance(result, dict):
                if result.get("kind") == "choice" and self.ask_choice is not None:
                    await self.ask_choice(conv, result.get("question", ""),
                                          result.get("options") or [])
                    return
                text = result.get("text")
                if text:
                    await self.send(conv, str(text))
                return
            if result:
                await self.send(conv, str(result))
        except Exception as exc:
            log.warning(f"Channel inbound command failed: {type(exc).__name__}: {exc!r}")
            try:
                if isinstance(conv, str) and conv:
                    await self.send(conv, "Command failed — please try again.")
            except Exception:
                pass
            return

    def accept_approval_answer(self, params):
        try:
            if not isinstance(params, dict):
                return None
            approval_id = params.get("id")
            if not isinstance(approval_id, str):
                return None
            sender = params.get("sender")
            if sender is None:
                return None
            if not self.owners.is_owner(self.ext, str(sender)):
                return None
            return (approval_id, params.get("approved") is True)
        except Exception:
            return None
