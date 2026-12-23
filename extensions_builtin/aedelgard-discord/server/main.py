"""Discord as a CHANNEL EXTENSION (SPEC_channels.md §3, §4, §4.1, §5).

A channel forwards; the body decides. This file never filters by owner: it
reports who sent a message and lets the body compare that against its own
binding. It runs as its own process with an empty environment plus the one
granted key (`AEDELGARD_KEY_DISCORD`), speaks newline-delimited JSON-RPC 2.0
over stdio, and keeps a discord.py client alive on its own thread and loop.

Nothing but protocol messages is ever written to stdout.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json
import logging
import math
import os
import re
import sys
import threading
import time
import unicodedata
from pathlib import Path
from typing import Optional

try:
    import discord
except ImportError:  # pragma: no cover - the extension ships without discord.py
    discord = None

_ROOT = str(Path(__file__).resolve().parents[3])
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from harness.channel_server import ChannelServer

logging.basicConfig(stream=sys.stderr, level=logging.WARNING)
log = logging.getLogger("aedelgard.discord")

MAX_MESSAGE = 2000
MAX_ATTACHMENTS = 8
MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024
#: Above this many chars a reply is sent as a fence-safe 2-message preview plus
#: the complete reply attached as a Markdown file (10+ messages flood a channel).
MAX_INLINE_CHARS = 4000
TYPING_MAX_SECONDS = 7200

# A pill's custom id, unchanged since the first version (docs/SPEC_convoy3.md S2).
PILL_TEMPLATE = r"pill:(?:(?P<group>[A-Za-z0-9_-]+):)?(?P<index>\d+)"


# ── pure helpers (tested) ────────────────────────────────────────────────────


HOURGLASS = "\u23f3"
DONE = "\u2705"


def receipts_enabled() -> bool:
    """THE RECEIPT (docs/SPEC_discord_receipt.md); off via AEDELGARD_DISCORD_RECEIPTS=0."""
    v = os.environ.get("AEDELGARD_DISCORD_RECEIPTS", "").strip().lower()
    return v not in ("0", "false", "off")


async def mark_received(message) -> None:
    try:
        await message.add_reaction(HOURGLASS)
    except Exception:
        log.warning("could not add the received mark")


async def mark_answered(channel, message_id, me) -> None:
    mid = str(message_id or "")
    if not (mid.isdigit() and 1 <= len(mid) <= 32):
        return
    try:
        msg = channel.get_partial_message(int(mid))
        if me is not None:
            await msg.remove_reaction(HOURGLASS, me)
        await msg.add_reaction(DONE)
    except Exception:
        log.warning("could not swap the received mark")


# ── fence-aware chunking ─────────────────────────────────────────────────────
# Discord parses Markdown per message: a fenced code block split in two leaves
# the first message unclosed and flips the closing fence of the second into an
# opening one, inverting prose/code and inline backtick parity. So every chunk
# closes the fence it cuts inside and the next chunk reopens it.

_FENCE_LINE_RE = re.compile(r"^( {0,3})(`{3,}|~{3,})(.*)$")


def _fence_open(line: str):
    """``(char, length, header)`` when ``line`` opens a fenced block, else None."""
    match = _FENCE_LINE_RE.match(line)
    if match is None:
        return None
    marker = match.group(2)
    # A backtick fence's info string may not itself contain a backtick.
    if marker[0] == "`" and "`" in match.group(3):
        return None
    return (marker[0], len(marker), line.strip())


def _fence_closes(line: str, fchar: str, flen: int) -> bool:
    """Whether ``line`` closes a fence opened with ``fchar * flen``."""
    match = _FENCE_LINE_RE.match(line)
    if match is None:
        return False
    marker = match.group(2)
    return (marker[0] == fchar and len(marker) >= flen
            and match.group(3).strip() == "")


def _fence_closer(state) -> str:
    """The line that closes ``state``'s fence."""
    return state[0] * max(int(state[1]), 3)


def _fence_reserve(state) -> int:
    """Chars a chunk must keep free to close ``state``'s fence (newline + closer)."""
    return len(_fence_closer(state)) + 1


def _fence_block_fits(text: str, opener_pos: int, limit: int) -> bool:
    """Whether the fenced block starting at ``opener_pos`` fits in one chunk.

    A small block crowded out by the prose before it belongs in the next
    message whole; only a block too big for any single message is split.
    """
    n = len(text)
    nl = text.find("\n", opener_pos)
    first_end = n if nl < 0 else nl + 1
    first = text[opener_pos:first_end]
    state = _fence_open(first[:-1] if first.endswith("\n") else first)
    if state is None:
        return False
    total = len(first)
    p = first_end
    while p < n:
        nl = text.find("\n", p)
        end = n if nl < 0 else nl + 1
        line = text[p:end]
        content = line[:-1] if line.endswith("\n") else line
        total += len(line)
        if _fence_closes(content, state[0], state[1]):
            return total <= limit
        if total > limit:
            return False
        p = end
    return False


def _next_chunk(text: str, pos: int, state, mid_line: bool, limit: int):
    """Build one chunk from ``text[pos:]``; return ``(chunk, pos, state, mid)``.

    ``state`` is the fence already open at ``pos`` (``(char, length, header)``)
    or None; ``mid_line`` says ``pos`` sits inside a line already sent in part.
    The chunk closes whatever fence it cuts inside and reports the fence the
    next chunk must reopen, so no bytes are dropped and no message is left with
    an unclosed fence.
    """
    n = len(text)
    limit = max(int(limit), 1)
    parts: list[str] = []
    cur = 0
    ends_nl = True
    if state is not None:
        head = str(state[2]) + "\n"
        parts.append(head)
        cur = len(head)
    fence = state
    opener_at = None
    opener_index = 0
    opener_pos = None
    body = 0
    marks: list[tuple[int, int, int]] = []   # (part index, cur before, text pos)
    p = pos

    def finish(next_pos, next_state, next_mid):
        chunk = "".join(parts)
        if next_state is not None:
            if not ends_nl:
                chunk += "\n"
            chunk += _fence_closer(next_state)
        return chunk, next_pos, next_state, next_mid

    while p < n:
        nl = text.find("\n", p)
        if nl < 0:
            line_end, has_nl = n, False
        else:
            line_end, has_nl = nl + 1, True
        line_full = text[p:line_end]
        content = line_full[:-1] if has_nl else line_full
        at_start = not mid_line

        opener = _fence_open(content) if (fence is None and at_start) else None
        closes = (fence is not None and at_start
                  and _fence_closes(content, fence[0], fence[1]))
        if opener is not None:
            next_fence, next_body = opener, 0
        elif closes:
            next_fence, next_body = None, 0
        else:
            next_fence = fence
            next_body = body + (1 if line_full else 0)

        reserve = 0 if next_fence is None else _fence_reserve(next_fence)
        if cur + len(line_full) + reserve <= limit:
            part_index = len(parts)
            before = cur
            parts.append(line_full)
            cur += len(line_full)
            ends_nl = has_nl
            if opener is not None:
                opener_at = before
                opener_index = part_index
                opener_pos = p
                body, marks = 0, []
            elif closes:
                body, marks = 0, []
            elif fence is not None:
                body = next_body
                marks.append((part_index, before, p))
            fence = next_fence
            p = line_end
            mid_line = False
            continue

        # ── the line does not fit: decide where to cut ──────────────────────
        # (0) A fence opened in this chunk with no body line yet, or a block
        #     that would fit in one whole message: hand the opening fence line
        #     (and its block) to the next chunk instead of a stub fence.
        if (fence is not None and opener_at is not None and opener_at > 0
                and (body == 0
                     or _fence_block_fits(text, opener_pos, limit))):
            return "".join(parts[:opener_index]), opener_pos, None, False

        # (a) The closing fence lands just past the limit. Cutting here would
        #     reopen an empty fence, so one body line moves to the next chunk.
        if closes and body >= 1:
            part_index, before, line_p = marks.pop()
            del parts[part_index:]
            cur = before
            p = line_p
            mid_line = False
            body -= 1
            if body >= 1:
                ends_nl = parts[-1].endswith("\n") if parts else True
                return finish(p, fence, False)
            # body == 0 now: re-read the line that moved (handled just below).
            nl = text.find("\n", p)
            if nl < 0:
                line_end, has_nl = n, False
            else:
                line_end, has_nl = nl + 1, True
            line_full = text[p:line_end]
            content = line_full[:-1] if has_nl else line_full
            at_start = True

        # (b) A fence opened in this chunk with no body line yet: hand the
        #     opening fence line to the next chunk instead of a stub fence.
        if fence is not None and body == 0:
            if opener_at is not None and opener_at > 0:
                return "".join(parts[:opener_index]), opener_pos, None, False
            # Overlong body line: cut it cleanly, keeping room for the closer.
            frag = text[p:line_end]
            budget = limit - cur - _fence_reserve(fence)
            if budget < 1:
                budget = 1
            piece = frag[:budget]
            if (len(piece) < len(frag) and frag[len(piece):len(piece) + 1] == "\n"
                    and cur + len(piece) + 1 + _fence_reserve(fence) <= limit):
                piece = frag[:len(piece) + 1]
            parts.append(piece)
            cur += len(piece)
            ends_nl = piece.endswith("\n")
            return finish(p + len(piece), fence, not ends_nl)

        # (c) A body line is already packed: close the fence here and reopen it
        #     in the next chunk.
        if fence is not None:
            return finish(p, fence, False)

        # (d) Prose: cut at the last newline boundary. Complete lines already
        #     packed stay whole, and a whole opening fence line is handed
        #     forward rather than splitting the marker across two messages.
        if fence is None and cur > 0:
            return "".join(parts), p, None, False

        # (e) Prose hard cut — only reachable for a single overlong (>limit)
        #     line, i.e. nothing packed yet (cur == 0). Never inside an inline
        #     code span.
        budget = limit - cur
        rest = text[p:]
        if budget <= 0:
            if cur > 0:
                return "".join(parts), p, None, mid_line
            budget = limit
        piece = rest[:budget]
        if piece.count("`") % 2 == 1:
            open_idx = piece.rfind("`")
            if open_idx > 0:
                piece = rest[:open_idx]
        if not piece:
            piece = rest[:budget]
        if (len(piece) < len(rest) and rest[len(piece):len(piece) + 1] == "\n"
                and cur + len(piece) + 1 <= limit):
            piece = rest[:len(piece) + 1]
        parts.append(piece)
        return "".join(parts), p + len(piece), None, not piece.endswith("\n")

    # Everything left fitted: the chunk is the rest of the text.
    return finish(p, fence, mid_line)


def chunk_text(text: str, limit: int = 2000) -> list[str]:
    """Split ``text`` into chunks of at most ``limit`` chars, losslessly.

    Every chunk is a standalone Markdown message: a fenced code block that has
    to be cut is closed in one chunk and reopened (with its own header) in the
    next, and a prose cut never lands inside an inline ``code`` span. Empty
    input yields no chunks.
    """
    if not text:
        return []
    limit = max(int(limit), 1)
    chunks: list[str] = []
    pos, state, mid = 0, None, False
    while pos < len(text):
        chunk, pos, state, mid = _next_chunk(text, pos, state, mid, limit)
        if not chunk:
            break
        if len(chunk) > limit:  # paranoia: never exceed the transport cap
            chunk = chunk[:limit]
        chunks.append(chunk)
    return chunks


def strip_mention(content: str, bot_id) -> str:
    """Remove every ``<@ID>`` / ``<@!ID>`` for ``bot_id``, collapse spaces."""
    text = content or ""
    for token in (f"<@{bot_id}>", f"<@!{bot_id}>"):
        text = text.replace(token, " ")
    return " ".join(text.split()).strip()


def should_forward(is_dm: bool, mentioned: bool, author_is_bot: bool) -> bool:
    """Whether a message should reach the body at all."""
    if author_is_bot:
        return False
    return bool(is_dm or mentioned)


def parse_conv(conv) -> tuple[str, int]:
    """Parse a conversation id into ``("dm", id)`` or ``("channel", id)``.

    ``"dm:<digits>"`` opens a DM with that user; a bare ``"<digits>"`` is a
    channel id. Anything else raises ``ValueError``.
    """
    text = str(conv or "").strip()
    if text.startswith("dm:"):
        rest = text[3:]
        if rest.isdigit():
            return ("dm", int(rest))
        raise ValueError(f"bad dm conversation id: {conv!r}")
    if text.isdigit():
        return ("channel", int(text))
    raise ValueError(f"bad conversation id: {conv!r}")


def _clean_description(value):
    """The attachment description as alt text: controls gone, stripped, capped."""
    if not isinstance(value, str):
        return None
    cleaned = "".join(ch for ch in value if unicodedata.category(ch) != "Cc")
    return cleaned.strip()[:1024]


def files_from_attachments(attachments, limit_bytes: int,
                           with_descriptions: bool = False):
    """Turn wire attachments into ``(files, notes)``.

    By default ``files`` is a list of ``(safe_name, data)`` where ``safe_name``
    is the basename with only ``[A-Za-z0-9._-]`` kept. With
    ``with_descriptions=True`` each file is ``(safe_name, data, description)``
    where ``description`` is the attachment's ``"description"`` if it is a str
    (control characters removed, stripped, at most 1024 chars) else ``None``.
    Non-dicts are skipped silently; bad base64 or a payload over ``limit_bytes``
    yields a note naming the file. At most 10 files are returned.
    """
    files: list = []
    notes: list[str] = []
    for att in attachments or []:
        if not isinstance(att, dict):
            continue
        name = str(att.get("name") or "file")
        safe = re.sub(r"[^A-Za-z0-9._-]", "", os.path.basename(name)) or "file"
        try:
            data = base64.b64decode(att.get("data_b64") or "", validate=True)
        except Exception:
            notes.append(f"{safe}: could not decode attachment")
            continue
        if len(data) > limit_bytes:
            notes.append(f"{safe}: attachment too large ({len(data)} bytes)")
            continue
        if len(files) >= 10:
            notes.append(f"{safe}: too many attachments")
            continue
        if with_descriptions:
            files.append((safe, data, _clean_description(att.get("description"))))
        else:
            files.append((safe, data))
    return files, notes


def split_choice_value(value) -> tuple[str, str]:
    """Split a select value into (command name, argument string)."""
    text = (value or "").strip()
    if not text:
        return ("", "")
    parts = text.split(None, 1)
    name = parts[0]
    rest = parts[1].strip() if len(parts) > 1 else ""
    return (name, rest)


def select_options(options) -> list[discord.SelectOption]:
    """Map choice rows to Discord select options (max 25)."""
    out: list[discord.SelectOption] = []
    for row in options or []:
        if not isinstance(row, dict):
            continue
        value = str(row.get("value") or "").strip()
        if not value or len(value) > 100:
            continue
        label = str(row.get("label") or value)[:100]
        hint = row.get("hint")
        description = str(hint)[:100] if hint else None
        out.append(discord.SelectOption(label=label, value=value, description=description))
        if len(out) >= 25:
            break
    return out


def pill_tap_params(conv, user_id, user_name, label, message_id,
                    pill_group_id=None) -> dict:
    """The body-facing message params for a pill tap (all strings).

    Without a ``pill_group_id`` the payload is exactly the legacy five keys;
    a synced pill group adds the group id so the body can settle the same
    question across every surface.
    """
    params = {
        "conv": str(conv),
        "sender": str(user_id),
        "sender_name": str(user_name),
        "text": str(label),
        "message_id": str(message_id),
    }
    if pill_group_id:
        params["pill_group_id"] = str(pill_group_id)
    return params


def _pill_callback(view, label, on_tap, button):
    async def callback(interaction: discord.Interaction):
        # A tap disables the buttons on that message, then rides the ordinary
        # inbound path — a tap has no extra authority (docs/SPEC_pills.md P3).
        # The tapped button turns success so the user sees it registered.
        button.style = discord.ButtonStyle.success
        for child in view.children:
            child.disabled = True
        try:
            await interaction.response.edit_message(view=view)
        except Exception:
            log.warning("could not disable a pill's buttons")
        try:
            await on_tap(interaction, label)
        except Exception:
            log.exception("pill tap failed")
    return callback


def pill_view(options, on_tap, pill_group_id=None) -> discord.ui.View:
    """One button per label; a tap calls ``on_tap(interaction, label)``.

    Legacy ids stay exactly ``pill:<index>``; a synced pill group carries its
    id in the custom id (``pill:<group>:<index>``) so a tap on any surface can
    be matched back to the one question.
    """
    view = discord.ui.View(timeout=None)
    prefix = f"pill:{pill_group_id}" if pill_group_id else "pill"
    buttons = []
    for index, label in enumerate(options):
        button = discord.ui.Button(
            label=(str(label) if len(str(label)) <= 80 else str(label)[:79] + "\u2026"),
            custom_id=f"{prefix}:{index}",
            style=discord.ButtonStyle.secondary)
        buttons.append((button, str(label)))
    for button, label in buttons:
        button.callback = _pill_callback(view, label, on_tap, button)
        view.add_item(button)
    return view


def pill_label_from_message(message, custom_id):
    """The label of the button with ``custom_id`` on ``message`` (None when absent).

    Rows are read via ``.children``; each child carries ``.custom_id`` and
    ``.label``. Anything missing or malformed yields None (never raises).
    """
    if message is None:
        return None
    wanted = str(custom_id or "")
    rows = getattr(message, "components", None)
    if not rows:
        return None
    try:
        for row in rows:
            for child in getattr(row, "children", None) or []:
                if str(getattr(child, "custom_id", "") or "") == wanted:
                    label = getattr(child, "label", None)
                    return None if label is None else str(label)
    except Exception:
        log.warning("could not read a pill's label from its message")
        return None
    return None


def _orphan_pill_view(message, custom_id) -> discord.ui.View:
    """A disabled copy of a message's pill row, the tapped one marked success."""
    view = discord.ui.View(timeout=None)
    rows = getattr(message, "components", None) or []
    tapped = str(custom_id or "")
    for row in rows:
        for child in getattr(row, "children", None) or []:
            cid = str(getattr(child, "custom_id", "") or "")
            view.add_item(discord.ui.Button(
                label=str(getattr(child, "label", "") or ""),
                custom_id=cid,
                style=(discord.ButtonStyle.success if cid == tapped
                       else discord.ButtonStyle.secondary),
                disabled=True))
    return view


if discord is not None:

    class PillButton(discord.ui.DynamicItem[discord.ui.Button], template=PILL_TEMPLATE):
        """Restart-proof pills (docs/SPEC_convoy3.md S2).

        A ``discord.ui.View`` lives only in memory, so after a body restart an old
        pill message has no view. This dynamic item answers those taps instead,
        riding the same inbound path as a live tap. Custom ids stay ``pill:<index>``
        so buttons sent by older versions still answer.
        """

        #: The running worker, bound when the client is wired.
        worker = None

        @classmethod
        async def from_custom_id(cls, interaction, item, match, /):
            return cls(discord.ui.Button(custom_id=match.group(0)))

        async def callback(self, interaction: discord.Interaction):
            await handle_orphan_pill_tap(PillButton.worker, interaction, self.custom_id)

else:  # pragma: no cover - the extension ships without discord.py
    PillButton = None


def _pill_tap_handler(worker, conv, pill_group_id=None):
    """Build the tap handler: notify the body the label as the user's words."""
    async def on_tap(interaction, label):
        user = getattr(interaction, "user", None)
        message = getattr(interaction, "message", None)
        worker.srv.notify("message", pill_tap_params(
            conv,
            getattr(user, "id", ""),
            getattr(user, "display_name", "") or getattr(user, "name", ""),
            label,
            getattr(message, "id", ""),
            pill_group_id=pill_group_id,
        ))
        try:
            worker._start_typing(conv)
        except Exception:
            log.warning("could not start typing after a pill tap")
        if receipts_enabled():
            try:
                await mark_received(message)
            except Exception:
                log.warning("could not mark a pill's message received")
    return on_tap


async def handle_orphan_pill_tap(worker, interaction, custom_id) -> None:
    """A tap on a pill whose live view is gone (docs/SPEC_convoy3.md S2).

    discord.py dispatches a tap to BOTH a dynamic item and a live view; a
    message this worker still holds the view for is left entirely to it.
    Otherwise the message is marked answered, then the tap rides exactly the
    ordinary path. Every step swallows its own failure; nothing raises.
    """
    # Never act twice: a live view answers its own message.
    try:
        message = getattr(interaction, "message", None)
        live = getattr(worker, "_live_pill_ids", None) or set()
        if getattr(message, "id", None) in live:
            return
    except Exception:
        log.warning("could not check whether a pill was live")

    try:
        label = pill_label_from_message(getattr(interaction, "message", None), custom_id)
    except Exception:
        log.warning("could not read an orphaned pill's label")
        return
    if label is None:
        return

    # A grouped custom id still names the pill group the tap belongs to, so
    # the body can settle that one question across every surface.
    pill_group_id = None
    try:
        match = re.fullmatch(PILL_TEMPLATE, str(custom_id or ""))
        if match is not None:
            pill_group_id = match.group("group")
    except Exception:
        pill_group_id = None

    try:
        view = _orphan_pill_view(getattr(interaction, "message", None), custom_id)
        await interaction.response.edit_message(view=view)
    except Exception:
        log.warning("could not disable orphaned pill buttons")

    try:
        handler = _pill_tap_handler(worker, str(interaction.channel_id),
                                    pill_group_id=pill_group_id)
        await handler(interaction, label)
    except Exception:
        log.exception("orphan pill tap failed")


def commands_hash(commands) -> str:
    """A stable 16-hex digest of the command list."""
    blob = json.dumps(commands, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def register_commands(tree, commands, runner) -> list[str]:
    """Render the body's command list as Discord app commands.

    Replaces whatever the tree held before. Returns the registered names in
    order.
    """
    tree.clear_commands(guild=None)
    names: list[str] = []
    for c in commands or []:
        if not isinstance(c, dict):
            continue
        name = c.get("name")
        description = c.get("description")
        if not isinstance(name, str) or not name:
            continue
        if not re.match(r"^[a-z][a-z0-9-]{0,31}$", name):
            continue
        if not isinstance(description, str) or not description:
            continue
        description = description[:100]
        if c.get("arg") == "none":
            def make_none(command_name):
                async def cb(interaction: discord.Interaction):
                    await runner(interaction, command_name, "")
                return cb

            callback = make_none(name)
        else:
            def make_text(command_name):
                async def cb(interaction: discord.Interaction,
                             text: Optional[str] = None):
                    await runner(interaction, command_name, text or "")
                return cb

            callback = make_text(name)
        tree.add_command(discord.app_commands.Command(
            name=name, description=description, callback=callback))
        names.append(name)
    return names


def outcome_text(outcome) -> str:
    """Plain words for an approval outcome."""
    return {
        "allowed": "Allowed.",
        "denied": "Denied.",
        "timed_out": "Timed out (not a refusal).",
        "answered_elsewhere": "Answered elsewhere.",
    }.get(outcome, "Closed.")


MAX_PRESENCE_TEXT = 128

# Whose move → the bot's own dot on Discord. 'mine'/'none' mean work is being
# done here (online); 'yours'/'unknown' mean the human may need to look (idle).
_PRESENCE_STATUS = {"mine": "online", "none": "online",
                    "yours": "idle", "unknown": "idle"}


def presence_for(params):
    """Map a presence broadcast to ``(status, text)`` or None (SPEC W1).

    Unknown state keys, or an empty/non-string text, are refused; Discord caps
    a custom status at 128 characters.
    """
    if not isinstance(params, dict):
        return None
    state = params.get("state")
    text = params.get("text")
    if not isinstance(state, str) or not isinstance(text, str) or not text:
        return None
    status = _PRESENCE_STATUS.get(state)
    if status is None:
        return None
    return (status, text[:MAX_PRESENCE_TEXT])


class PresenceGate:
    """Discord rate-limits presence; latest wins (SPEC W1)."""

    def __init__(self, min_interval: float = 12.0):
        self.min_interval = float(min_interval)
        self.last = None
        self._pending = None
        self._last_at = None

    def offer(self, value, now=None):
        """The value to send now, or None (identical → dropped, too soon → held)."""
        if now is None:
            now = time.monotonic()
        if value is None:
            return None
        if value == self.last:
            self._pending = None
            return None
        if self._last_at is None or now - self._last_at >= self.min_interval:
            self.last = value
            self._last_at = now
            self._pending = None
            return value
        self._pending = value
        return None

    def due(self, now=None):
        """The held value once the interval has passed (and clear it)."""
        if now is None:
            now = time.monotonic()
        if self._pending is None:
            return None
        if self._last_at is not None and now - self._last_at < self.min_interval:
            return None
        value = self._pending
        self._pending = None
        self.last = value
        self._last_at = now
        return value

    @property
    def pending(self):
        return self._pending


class PendingInteractions:
    """Interactions awaiting a follow-up, keyed by conversation, with a TTL."""

    def __init__(self, ttl: float = 840):
        self.ttl = ttl
        self._lock = threading.Lock()
        self._items: dict = {}

    def put(self, conv, interaction, now=None):
        if now is None:
            now = time.monotonic()
        with self._lock:
            self._items[conv] = (now, interaction)

    def take(self, conv, now=None):
        if now is None:
            now = time.monotonic()
        with self._lock:
            item = self._items.pop(conv, None)
        if item is None:
            return None
        put_at, interaction = item
        if now - put_at <= self.ttl:
            return interaction
        return None


class _FallbackFile:
    """The duck-typed stand-in for ``discord.File`` when discord.py is absent.

    Only the three attributes a sender touches are exposed, so a reply can
    still be attached (and its bytes read back) without discord.py installed.
    """

    def __init__(self, fp, filename, description=None):
        self.fp = fp
        self.filename = filename
        self.description = description


# ── the worker ───────────────────────────────────────────────────────────────


class DiscordWorker:
    """A discord.py client on its own thread and asyncio loop."""

    def __init__(self, srv: ChannelServer, token: str):
        self.srv = srv
        self.token = token
        self.loop = None
        self.client = None
        self.thread = None
        self.started = False
        self.connected = False
        self.mind_name = ""
        self.commands: list = []
        self.pending = PendingInteractions()
        self._typing_tasks: dict = {}
        self._approvals: dict = {}
        self._activity_leases: dict = {}
        self._activity_watchers: dict = {}
        self._lock = threading.Lock()
        self.gate = PresenceGate()
        self._gate_lock = threading.Lock()
        self._flush_timer = None

    # ── lifecycle ────────────────────────────────────────────────────────
    def start(self):
        with self._lock:
            if self.started:
                return
            self.started = True
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self):
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)
        intents = discord.Intents.default()
        intents.message_content = True
        intents.dm_messages = True
        self.client = discord.Client(intents=intents)
        self.client.tree = discord.app_commands.CommandTree(self.client)
        self._wire(self.client)
        try:
            self.loop.run_until_complete(self.client.start(self.token))
        except discord.LoginFailure:
            self._status(False, error=(
                "Discord rejected the bot token. Reset it in the Discord "
                "developer portal and save the new one in the app."))
        except discord.PrivilegedIntentsRequired:
            self._status(False, error=(
                "Message Content Intent is off. Turn it on under Bot in the "
                "Discord developer portal."))
        except Exception as exc:  # noqa: BLE001
            self._status(False, error=f"Could not reach Discord: {type(exc).__name__}")

    def _status(self, connected, account=None, error=None):
        params = {"connected": connected}
        if account is not None:
            params["account"] = account
        if error is not None:
            params["error"] = error
        try:
            self.srv.notify("status", params)
        except Exception:
            log.exception("could not notify status")

    def _wire(self, client):
        worker = self
        # Restart-proof pills: the dynamic item answers taps on older messages
        # once the in-memory view is gone (docs/SPEC_convoy3.md S2). Without
        # discord.py there is no dynamic item to register.
        if PillButton is not None:
            PillButton.worker = worker
            try:
                client.add_dynamic_items(PillButton)
            except Exception:
                log.exception("could not register the pill dynamic item")

        @client.event
        async def on_ready():
            try:
                worker.connected = True
                register_commands(client.tree, worker.commands, worker.runner)
                await worker._sync_if_changed()
                worker._status(True, account=str(client.user))
                await worker._reapply_presence()
            except Exception:
                log.exception("on_ready failed")

        @client.event
        async def on_disconnect():
            worker.connected = False
            worker._status(False)

        @client.event
        async def on_resumed():
            worker.connected = True
            worker._status(True, account=str(client.user))
            await worker._reapply_presence()

        @client.event
        async def on_message(message):
            try:
                await worker._on_message(message)
            except Exception:
                log.exception("on_message failed")

    async def _sync_if_changed(self):
        client = self.client
        app_id = client.application_id or (client.user.id if client.user else 0)
        path = Path(os.environ["HOME"]) / f"command_hash_{app_id}.txt"
        current = commands_hash(self.commands)
        try:
            stored = path.read_text(encoding="utf-8").strip() if path.exists() else None
        except Exception:
            stored = None
        if stored == current:
            return
        try:
            await client.tree.sync()
        except Exception:
            log.exception("slash command sync failed")
            return
        try:
            path.write_text(current, encoding="utf-8")
        except Exception:
            log.exception("could not write command hash")

    # ── inbound ──────────────────────────────────────────────────────────
    async def _on_message(self, message):
        client = self.client
        if client.user is not None and message.author.id == client.user.id:
            return
        is_dm = message.guild is None
        mentioned = client.user in message.mentions
        author_is_bot = bool(getattr(message.author, "bot", False))
        if not should_forward(is_dm, mentioned, author_is_bot):
            return
        text = strip_mention(message.content, client.user.id)
        attachments = []
        for attachment in list(message.attachments)[:MAX_ATTACHMENTS]:
            try:
                if attachment.size and attachment.size > MAX_ATTACHMENT_BYTES:
                    continue
                data = await attachment.read()
                if len(data) > MAX_ATTACHMENT_BYTES:
                    continue
                ct = (attachment.content_type or "").split(";")[0].strip().lower()
                kind = "image" if ct.startswith("image/") else "file"
                attachments.append({
                    "kind": kind,
                    "media_type": ct or "application/octet-stream",
                    "name": attachment.filename,
                    "data_b64": base64.b64encode(data).decode("utf-8"),
                })
            except Exception:
                log.exception("could not read attachment")
        params = {
            "conv": str(message.channel.id),
            "sender": str(message.author.id),
            "sender_name": message.author.display_name,
            "text": text,
            "message_id": str(message.id),
        }
        if attachments:
            params["attachments"] = attachments
        self.srv.notify("message", params)
        self._start_typing(str(message.channel.id))
        if receipts_enabled():
            await mark_received(message)

    # ── presence (docs/SPEC_whose_move_discord.md, W1) ───────────────────
    def presence(self, params):
        """The body broadcast whose move it is; say it as the bot's status."""
        value = presence_for(params)
        if value is None:
            return
        try:
            with self._gate_lock:
                send = self.gate.offer(value)
                held = self.gate.pending
            if send is not None:
                self._apply_presence(send)
            elif held is not None:
                self._flush_later()
        except Exception:
            log.exception("presence update failed")

    async def _set_presence(self, value):
        if self.client is None:
            return
        status_name, text = value
        try:
            status = discord.Status[status_name]
        except KeyError:
            return
        await self.client.change_presence(
            status=status, activity=discord.CustomActivity(name=text))

    async def _reapply_presence(self):
        """Discord forgets presence on reconnect; say it again."""
        value = self.gate.last
        if value is None:
            return
        try:
            await self._set_presence(value)
        except Exception:
            log.exception("presence reapply failed")

    def _apply_presence(self, value):
        if self.loop is None or self.client is None:
            return
        try:
            asyncio.run_coroutine_threadsafe(self._set_presence(value), self.loop)
        except Exception:
            log.exception("presence apply failed")

    def _flush_later(self):
        """A held value is flushed by a timer once the interval has passed."""
        if self.loop is None or self.client is None:
            return
        if self._flush_timer is not None and not self._flush_timer.done():
            return
        try:
            self._flush_timer = asyncio.run_coroutine_threadsafe(
                self._flush_pending(self.gate.min_interval), self.loop)
        except Exception:
            log.exception("could not schedule presence flush")

    async def _flush_pending(self, delay):
        try:
            for _ in range(3):
                await asyncio.sleep(delay)
                with self._gate_lock:
                    value = self.gate.due()
                if value is not None:
                    await self._set_presence(value)
                    return
                if self.gate.pending is None:
                    return
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("presence flush failed")
        finally:
            self._flush_timer = None

    def _start_typing(self, conv):
        self._stop_typing(conv)
        if self.loop is None or self.client is None:
            return
        try:
            fut = asyncio.run_coroutine_threadsafe(self._typing(conv), self.loop)
        except Exception:
            return
        self._typing_tasks[conv] = fut

    def _stop_typing(self, conv):
        fut = self._typing_tasks.pop(conv, None)
        if fut is not None:
            try:
                fut.cancel()
            except Exception:
                pass

    async def _typing(self, conv):
        try:
            channel = await self._resolve_channel(conv)
            end = time.monotonic() + TYPING_MAX_SECONDS
            while time.monotonic() < end:
                async with channel.typing():
                    await asyncio.sleep(5)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("typing indicator failed")

    # ── slash commands ───────────────────────────────────────────────────
    def _typing_active(self, conv) -> bool:
        tasks = getattr(self, "_typing_tasks", None)
        if not tasks:
            return False
        fut = tasks.get(conv)
        return fut is not None and not fut.done()

    def _arm_activity_watcher(self, conv):
        loop = getattr(self, "loop", None)
        if loop is None or getattr(self, "client", None) is None:
            return
        watchers = getattr(self, "_activity_watchers", None)
        if watchers is None:
            watchers = {}
            self._activity_watchers = watchers
        fut = watchers.get(conv)
        if fut is not None and not fut.done():
            return
        try:
            fut = asyncio.run_coroutine_threadsafe(self._activity_watch(conv), loop)
        except Exception:
            return
        watchers[conv] = fut

    def _disarm_activity_watcher(self, conv):
        watchers = getattr(self, "_activity_watchers", None)
        if not watchers:
            return
        fut = watchers.pop(conv, None)
        if fut is not None and not fut.done():
            try:
                fut.cancel()
            except Exception:
                pass

    async def _activity_watch(self, conv):
        try:
            while True:
                leases = self._activity_leases.get(conv)
                if not leases:
                    return
                now = time.monotonic()
                for turn in [t for t, exp in leases.items() if exp <= now]:
                    leases.pop(turn, None)
                if not leases:
                    self._activity_leases.pop(conv, None)
                    self._stop_typing(conv)
                    return
                soonest = min(leases.values())
                await asyncio.sleep(min(max(soonest - now, 1.0), 5.0))
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("activity lease watcher failed")

    def _maybe_stop_typing(self, conv):
        leases = getattr(self, "_activity_leases", None)
        if leases:
            conv_leases = leases.get(conv)
            if conv_leases:
                now = time.monotonic()
                for turn in [t for t, exp in conv_leases.items() if exp <= now]:
                    conv_leases.pop(turn, None)
                if conv_leases:
                    return
                leases.pop(conv, None)
        self._stop_typing(conv)

    async def runner(self, interaction, name, args):
        try:
            await interaction.response.defer(thinking=True)
        except Exception:
            log.exception("could not defer interaction")
        conv = str(interaction.channel_id)
        self.pending.put(conv, interaction)
        self._stop_typing(conv)
        self.srv.notify("command", {
            "conv": conv,
            "sender": str(interaction.user.id),
            "name": name,
            "args": args,
        })

    # ── outbound ─────────────────────────────────────────────────────────
    def _submit(self, coro, timeout=12):
        if self.loop is None:
            raise RuntimeError("no loop")
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result(timeout=timeout)

    async def _resolve_channel(self, conv):
        client = self.client
        kind, ident = parse_conv(conv)
        if kind == "dm":
            user = client.get_user(ident)
            if user is None:
                user = await client.fetch_user(ident)
            return user.dm_channel or await user.create_dm()
        channel = client.get_channel(ident)
        if channel is None:
            channel = await client.fetch_channel(ident)
        return channel

    def deliver(self, params):
        if not self.connected:
            return {"ok": False}
        conv = str(params.get("conv") or "")
        text = params.get("text") or ""
        attachments = params.get("attachments")
        reply_to = params.get("reply_to")
        options = params.get("options")
        pill_group_id = params.get("pill_group_id")
        try:
            if options and pill_group_id:
                self._submit(self._deliver(conv, text, attachments,
                                           reply_to=reply_to, options=options,
                                           pill_group_id=pill_group_id))
            elif options:
                self._submit(self._deliver(conv, text, attachments,
                                           reply_to=reply_to, options=options))
            else:
                self._submit(self._deliver(conv, text, attachments,
                                           reply_to=reply_to))
            return {"ok": True}
        except Exception:
            log.exception("deliver failed")
            return {"ok": False}

    async def _deliver(self, conv, text, attachments=None, reply_to=None,
                       options=None, pill_group_id=None):
        DiscordWorker._maybe_stop_typing(self, conv)
        channel = await self._resolve_channel(conv)
        files, notes = files_from_attachments(
            attachments, MAX_ATTACHMENT_BYTES, with_descriptions=True)
        if notes:
            text = (text + "\n" if text else "") + "\n".join(notes)
        discord_files = []
        for name, data, description in files:
            if discord is not None:
                if description is not None:
                    discord_files.append(discord.File(
                        io.BytesIO(data), filename=name, description=description))
                else:
                    discord_files.append(discord.File(
                        io.BytesIO(data), filename=name))
            else:  # pragma: no cover - the extension ships without discord.py
                discord_files.append(_FallbackFile(io.BytesIO(data), name,
                                                  description))
        chunks: list[str] = []
        if len(text) > MAX_INLINE_CHARS:
            raw_bytes = text.encode("utf-8")
            # A reply longer than two messages is a file, not a flood of
            # messages — unless the channel already carries Discord's 10-file
            # cap or the reply is too big to attach, in which case it still
            # goes inline in full.
            if len(files) < 10 and len(raw_bytes) <= MAX_ATTACHMENT_BYTES:
                taken = {name for name, *_ in files}
                if "reply.md" not in taken:
                    attach_name = "reply.md"
                else:
                    attach_name = "full_reply.md"
                    extra = 2
                    while attach_name in taken:
                        attach_name = f"full_reply_{extra}.md"
                        extra += 1
                trailer = (f"\n\n\u2026 *(full reply attached as "
                           f"`{attach_name}` \u2014 {len(text):,} chars)*")
                # Two fence-safe preview messages: chunk 0 packs a full message,
                # chunk 1 leaves room for the note naming the attachment.
                chunk, pos, state, mid = _next_chunk(
                    text, 0, None, False, MAX_MESSAGE)
                chunks = [chunk[:MAX_MESSAGE]]
                room = MAX_MESSAGE - len(trailer)
                chunk, pos, state, mid = _next_chunk(
                    text, pos, state, mid, max(room, 1))
                chunks.append(chunk[:max(room, 1)] + trailer)
                if discord is not None:
                    discord_files.append(discord.File(
                        io.BytesIO(raw_bytes), filename=attach_name))
                else:  # pragma: no cover - the extension ships without discord.py
                    discord_files.append(_FallbackFile(
                        io.BytesIO(raw_bytes), attach_name))
        if not chunks:
            # Short replies, an 11th file over Discord's cap, or a reply too big
            # to attach: everything still goes inline, in full, in order.
            chunks = chunk_text(text)
        if not chunks:
            if options:
                # Pills-only reply (the reply consisted solely of a pill line, so
                # the cleaned prose is empty): the buttons must still land.
                # Discord rejects an empty content body, so send a minimal
                # zero-width fallback instead of dropping the view entirely.
                chunks = ["\u200b"]
            else:
                if discord_files:
                    await channel.send(files=discord_files)
                return
        # Stale pills don't linger: clear the previous pill message in this
        # conversation before sending the new one (best effort, never raises).
        pill_msgs = self.__dict__.setdefault("_pill_msgs", {})
        previous = pill_msgs.pop(conv, None)
        if previous is not None:
            try:
                await previous.edit(view=None)
            except Exception:
                log.warning("could not clear a stale pill message")
        interaction = self.pending.take(conv)
        reference = None
        rid = str(reply_to or "")
        if interaction is None and rid.isdigit() and 1 <= len(rid) <= 32:
            reference = discord.MessageReference(
                message_id=int(rid), channel_id=getattr(channel, "id", None),
                fail_if_not_exists=False)
        view = (pill_view(options, _pill_tap_handler(self, conv, pill_group_id),
                          pill_group_id=pill_group_id) if options else None)
        for i, chunk in enumerate(chunks):
            last = i == len(chunks) - 1
            files_arg = discord_files if last else None
            kwargs = {"files": files_arg} if files_arg else {}
            if last and view is not None:
                kwargs["view"] = view
            message = None
            if i == 0 and interaction is not None:
                message = await interaction.followup.send(chunk, **kwargs)
            elif i == 0 and reference is not None:
                try:
                    message = await channel.send(chunk, reference=reference,
                                                 mention_author=False, **kwargs)
                except Exception:
                    log.warning("reply reference refused; sending plainly")
                    message = await channel.send(chunk, **kwargs)
                if receipts_enabled():
                    client = getattr(self, "client", None)
                    await mark_answered(channel, rid, getattr(client, "user", None))
            else:
                message = await channel.send(chunk, **kwargs)
            if last and view is not None and message is not None:
                pill_msgs[conv] = message
                try:
                    self.__dict__.setdefault("_live_pill_ids", set()).add(message.id)
                except Exception:
                    log.warning("could not record a live pill message")
                if pill_group_id:
                    try:
                        # A synced group keeps its Discord message so a
                        # settle elsewhere (pill_closed) can retire the view.
                        self.__dict__.setdefault(
                            "_pill_groups", {})[str(pill_group_id)] = message
                    except Exception:
                        log.warning("could not record a pill group's message")

    def ask_approval(self, params):
        try:
            self._submit(self._ask_approval(params))
        except Exception:
            log.exception("ask_approval failed")

    async def _ask_approval(self, params):
        approval_id = params.get("id")
        conv = str(params.get("conv") or "")
        tier = params.get("tier") or ""
        command = params.get("command") or ""
        # WHICH turn or routine opened this gate ("steward (scheduled
        # housekeeping)"). Optional: a chat turn may carry no origin, and the
        # card must then show no origin line at all rather than a bare label.
        source = str(params.get("source") or "").strip()
        origin = ("**Origin:** " + source + "\n") if source else ""
        channel = await self._resolve_channel(conv)
        worker = self

        class ApprovalView(discord.ui.View):
            def __init__(self):
                super().__init__(timeout=None)

            @discord.ui.button(label="Approve", style=discord.ButtonStyle.success)
            async def approve(self, interaction: discord.Interaction,
                              button: discord.ui.Button):
                await worker._answer(approval_id, interaction, True)

            @discord.ui.button(label="Deny", style=discord.ButtonStyle.danger)
            async def deny(self, interaction: discord.Interaction,
                           button: discord.ui.Button):
                await worker._answer(approval_id, interaction, False)

        class DefconView(discord.ui.View):
            """THE COMBO-BREAKER (2026-10-13): a DEFCON 1 floor violation is
            never approved in one reflexive click. Step 1 arms; step 2, a
            differently-worded button, fires. Deny works at either step."""

            def __init__(self):
                super().__init__(timeout=None)

            @discord.ui.button(label="⚠️ Arm approval",
                               style=discord.ButtonStyle.danger)
            async def arm(self, interaction: discord.Interaction,
                          button: discord.ui.Button):
                try:
                    await interaction.response.edit_message(view=DefconConfirmView())
                except Exception:
                    log.exception("could not arm defcon approval")

            @discord.ui.button(label="Deny", style=discord.ButtonStyle.secondary)
            async def deny(self, interaction: discord.Interaction,
                           button: discord.ui.Button):
                await worker._answer(approval_id, interaction, False)

        class DefconConfirmView(discord.ui.View):
            def __init__(self):
                super().__init__(timeout=None)

            @discord.ui.button(label="⚠️ CONFIRM — RUN IT",
                               style=discord.ButtonStyle.danger)
            async def confirm(self, interaction: discord.Interaction,
                              button: discord.ui.Button):
                await worker._answer(approval_id, interaction, True)

            @discord.ui.button(label="Cancel (deny)",
                               style=discord.ButtonStyle.secondary)
            async def cancel(self, interaction: discord.Interaction,
                             button: discord.ui.Button):
                await worker._answer(approval_id, interaction, False)

        if tier == "defcon":
            content = ("⚠️ 🔺 **DEFCON 1** 🔺 ⚠️\n" + origin +
                       "**YOU COULD BE CAUSING SERIOUS HARM TO YOUR COMPUTER, "
                       "CHECK CAREFULLY.**\n"
                       "This targets the OS, user data, credentials, or the "
                       "mind's own doctrine:\n```\n" + command[:1700] + "\n```\n"
                       "Approval is two-step: arm first, then confirm.")
            message = await channel.send(content, view=DefconView())
        else:
            content = ("🛡️ Approval needed (" + tier + "):\n" + origin +
                       "```\n" + command[:1800] + "\n```")
            message = await channel.send(content, view=ApprovalView())
        self._approvals[approval_id] = message

    async def _answer(self, approval_id, interaction, approved):
        try:
            await interaction.response.defer()
        except Exception:
            log.exception("could not defer approval answer")
        self.srv.notify("approval_answer", {
            "id": approval_id,
            "sender": str(interaction.user.id),
            "approved": bool(approved),
        })

    def approval_closed(self, params):
        try:
            self._submit(self._approval_closed(params))
        except Exception:
            log.exception("approval_closed failed")

    async def _approval_closed(self, params):
        approval_id = params.get("id")
        message = self._approvals.pop(approval_id, None)
        if message is None:
            return
        try:
            await message.edit(
                content=(message.content or "") + "\n" + outcome_text(params.get("outcome")),
                view=None)
        except Exception:
            log.exception("could not close approval message")

    def pill_closed(self, params):
        try:
            self._submit(self._pill_closed(params))
        except Exception:
            log.exception("pill_closed failed")

    async def _pill_closed(self, params):
        """Retire a synced pill group's Discord view (settled ANY surface).

        The body owns the question; this only forgets the buttons. A settle
        with a concrete choice made elsewhere is noted on the message so the
        channel history stays honest about what was decided.
        """
        group_key = str(params.get("id") or "")
        groups = self.__dict__.get("_pill_groups", {})
        message = groups.pop(group_key, None) if group_key else None
        if message is None:
            return
        try:
            self.__dict__.get("_live_pill_ids", set()).discard(
                getattr(message, "id", None))
        except Exception:
            log.warning("could not forget a closed pill message")
        try:
            pill_msgs = self.__dict__.get("_pill_msgs", {})
            for conv_key, held in list(pill_msgs.items()):
                if held is message:
                    pill_msgs.pop(conv_key, None)
        except Exception:
            log.warning("could not clear a closed pill message")
        choice = params.get("choice")
        surface = params.get("surface")
        try:
            if params.get("outcome") == "chosen" and choice and surface \
                    and surface != "discord":
                # Escape inside the _..._ note: a bare chunk_text or *all* would
                # otherwise be eaten as a formatting delimiter by Discord.
                safe_choice = _escape_discord_inline(choice)
                safe_surface = _escape_discord_inline(surface)
                await message.edit(
                    content=(message.content or "") +
                    f"\n_\u2713 {safe_choice} \u00b7 via {safe_surface}_",
                    view=None)
            else:
                await message.edit(view=None)
        except Exception:
            log.exception("could not close a pill message")

    def ask_choice(self, params):
        try:
            self._submit(self._ask_choice(params))
        except Exception:
            log.exception("ask_choice failed")

    async def _ask_choice(self, params):
        conv = str(params.get("conv") or "")
        question = params.get("question") or "Choose:"
        options = select_options(params.get("options"))
        if not options:
            await self._deliver(conv, question)
            return
        channel = await self._resolve_channel(conv)
        worker = self

        class ChoiceView(discord.ui.View):
            def __init__(self):
                super().__init__(timeout=None)
                select = discord.ui.Select(placeholder="Choose…", options=options)
                select.callback = self._on_select
                self.add_item(select)

            async def _on_select(self, interaction: discord.Interaction):
                for child in self.children:
                    child.disabled = True
                try:
                    await interaction.response.edit_message(view=self)
                except Exception:
                    log.exception("could not edit choice message")
                value = ""
                try:
                    value = interaction.data.get("values", [""])[0]
                except Exception:
                    value = ""
                name, args = split_choice_value(value)
                worker.srv.notify("command", {
                    "conv": str(interaction.channel_id),
                    "sender": str(interaction.user.id),
                    "name": name,
                    "args": args,
                })

        interaction = self.pending.take(conv)
        if interaction is not None:
            await interaction.followup.send(question, view=ChoiceView())
        else:
            await channel.send(question, view=ChoiceView())

    def activity(self, params):
        conv = str(params.get("conv") or "")
        if not conv:
            return
        active = params.get("active")
        if active is None:
            self._start_typing(conv)
            return
        turn_id = str(params.get("turn_id") or "")
        leases = getattr(self, "_activity_leases", None)
        if leases is None:
            leases = {}
            self._activity_leases = leases
        if active:
            raw_sec = params.get("lease_seconds")
            try:
                lease_seconds = 30.0 if raw_sec is None else float(raw_sec)
            except (TypeError, ValueError):
                lease_seconds = 30.0
            if not math.isfinite(lease_seconds) or lease_seconds <= 0:
                lease_seconds = 30.0
            lease_seconds = min(max(lease_seconds, 1.0), 120.0)
            expiry = time.monotonic() + lease_seconds
            conv_leases = leases.setdefault(conv, {})
            conv_leases[turn_id] = expiry
            if not self._typing_active(conv):
                self._start_typing(conv)
            self._arm_activity_watcher(conv)
            return
        conv_leases = leases.get(conv)
        if not conv_leases:
            return
        conv_leases.pop(turn_id, None)
        if conv_leases:
            return
        leases.pop(conv, None)
        self._stop_typing(conv)
        self._disarm_activity_watcher(conv)

    def shutdown(self, params):
        try:
            if self.loop is not None and self.client is not None:
                asyncio.run_coroutine_threadsafe(
                    self.client.close(), self.loop).result(timeout=5)
        except Exception:
            log.exception("shutdown failed")


# One class, two names: the server binds ``DiscordWorker``, while approval
# surfaces that load this file standalone address it privately. Both names are
# bound to the same object so neither drifts into a stale copy.
_DiscordWorker = DiscordWorker
_DISCORD_INLINE_ESC_RE = re.compile(r"([\\_*~`|])")


def _escape_discord_inline(value) -> str:
    return _DISCORD_INLINE_ESC_RE.sub(r"\\\1", str(value or ""))


def main():
    srv = ChannelServer()
    token = srv.key("discord")
    worker = DiscordWorker(srv, token) if token else None

    def _no_token_status():
        time.sleep(0.1)
        try:
            srv.notify("status", {
                "connected": False,
                "error": "No Discord bot token yet. Add it in the app.",
            })
        except Exception:
            log.exception("could not notify status")

    @srv.on("hello")
    def hello(params):
        if worker is None:
            # Answer hello first; the honest status follows on its own thread
            # so the reply is never stuck behind it on the wire.
            threading.Thread(target=_no_token_status, daemon=True).start()
            return {"account": None}
        worker.mind_name = params.get("mind_name") or ""
        worker.commands = params.get("commands") or []
        worker.start()
        return {"account": None}

    @srv.on("deliver")
    def deliver(params):
        if worker is None:
            return {"ok": False}
        return worker.deliver(params)

    @srv.on("ask_approval")
    def ask_approval(params):
        if worker is not None:
            worker.ask_approval(params)

    @srv.on("approval_closed")
    def approval_closed(params):
        if worker is not None:
            worker.approval_closed(params)

    @srv.on("pill_closed")
    def pill_closed(params):
        if worker is not None:
            worker.pill_closed(params)

    @srv.on("ask_choice")
    def ask_choice(params):
        if worker is not None:
            worker.ask_choice(params)

    @srv.on("activity")
    def activity(params):
        if worker is not None:
            worker.activity(params)

    @srv.on("presence")
    def presence(params):
        if worker is not None:
            worker.presence(params)

    @srv.on("shutdown")
    def shutdown(params):
        if worker is not None:
            worker.shutdown(params)

    srv.run()
    try:
        sys.stdout.flush()
    except Exception:
        pass
    os._exit(0)


if __name__ == "__main__":
    main()
