"""Channels — the ways a mind is spoken to (SPEC_channels.md C1).

The hub owns delivery and approvals. The web chat journal ('tower') ALWAYS
receives unsolicited messages (the unbroken thread), whether or not an external
channel also does. External channels are duck-typed objects:

    .name                       -> str
    .connected()                -> bool
    async .deliver(text)        -> bool
    async .deliver_to(text, conversation) -> bool   (optional, scoped)
    async .ask_approval(cmd, tier) -> bool   (optional)

Nothing here imports Discord; the core keeps no Discord code.
"""

import asyncio
import logging
import os
import uuid
from contextlib import asynccontextmanager

from . import events as _events
from .response_status import present

log = logging.getLogger("aedelgard.channels")

# Private sentinel: distinguishes "legacy routing" (argument omitted) from an
# explicit ``target=None`` (caller wants local-only delivery).
_UNSET = object()

# The one thread every surface of the owner's conversation is filed under.
OWNER_CHANNEL = "tower"


def _takes_kw(fn, name) -> bool:
    """True when ``fn`` accepts ``name`` (or **kwargs). Duck-typed transports."""
    import inspect
    try:
        params = inspect.signature(fn).parameters.values()
    except (TypeError, ValueError):
        return False
    return any(p.name == name or p.kind is p.VAR_KEYWORD for p in params)


def _is_connected(ch) -> bool:
    """True iff ``ch.connected()`` is truthy; a raising channel is not."""
    try:
        return bool(ch.connected())
    except Exception:
        return False


@asynccontextmanager
async def hub_activity(hub):
    """Enter ``hub.activity()`` when callable; no-op for minimal test doubles."""
    fn = getattr(hub, "activity", None) if hub is not None else None
    if not callable(fn):
        yield
        return
    async with fn():
        yield


def _whose_move_opt_out() -> bool:
    """True when the operator disabled the chip (AEDELGARD_WHOSE_MOVE_CHIP)."""
    return os.environ.get("AEDELGARD_WHOSE_MOVE_CHIP", "").strip().lower() in (
        "0", "false", "off", "no")


def deliver_local(journal, message: str, event=None, sender: str = "body",
                  channel: str = "tower", model: str | None = None,
                  *, agent=None) -> bool:
    """THE UNBROKEN THREAD (v0.21.0): honest delivery on a Discord-less body.

    Scheduler/wake reports are filed into the journal under the 'tower'
    channel — the surface the chat UI renders history from — so 'delivered'
    is true by construction on every body, not only ones with a bot. The
    one-shot wake's clear-on-delivery guarantee now binds to a surface the
    user actually opens.

    ``channel`` names the journal surface (default 'tower'); a
    conversation-scoped delivery passes the exact conversation channel so the
    line lands in that thread instead of a duplicate tower append.

    The envelope is metadata, never inferred from the body: origin stays
    'scheduler' for compatibility, ``event`` is the normalized registry key
    (or None when unknown) and ``sender`` is the trusted label for the body.
    ``model`` names the speaking model when known and is recorded as
    ``meta['model']``; it is omitted entirely when absent or blank.

    ``agent`` (optional, keyword-only) is the live mind to keep in parity with
    the journal line: only AFTER the append succeeds is the same message
    mirrored into that agent's in-memory channel thread
    (``journal_replay.record_local_delivery``). A mirror failure is logged and
    never turns a successful journal write into ``False``.
    """
    if journal is None or not message:
        return False
    meta = {"origin": "scheduler",
            "event": _events.normalize(event),
            "sender": sender}
    if isinstance(model, str) and model.strip():
        meta["model"] = model.strip()
    try:
        journal.append(
            role="assistant", content=message, channel=channel, meta=meta)
    except Exception as e:
        log.warning(f"Local scheduler delivery failed: {e}")
        return False
    if agent is not None:
        try:
            from .journal_replay import record_local_delivery
            record_local_delivery(agent, channel, message)
        except Exception as e:
            log.warning(f"Live conversation mirror failed: {e}")
    return True


class ChannelHub:
    """Ordered registry of channels; owns delivery and approvals."""

    def __init__(self, journal_getter=None, agent_getter=None):
        self._journal_getter = journal_getter
        # Optional live mind, so every local filing also lands in the in-memory
        # channel thread (real-time parity with deliver_local()).
        self._agent_getter = agent_getter
        self._channels: list = []
        self._default: str | None = None
        self._loop = None
        # LIVE TURN SYNC (3-surface): the active owner turn, the turns already
        # mirrored at start (so the reply alone is delivered at end), and the
        # Discord activity leases held while a turn runs.
        self._active_owner_turn: dict | None = None
        self._pre_mirrored_turns: set[str] = set()
        self._owner_turn_leases: dict[str, object] = {}
        self._owner_turn_seq: int = 0
        # WHOSE MOVE, EVERYWHERE (SPEC_whose_move_everywhere.md): a callable ->
        # chip str appended to every outbound external text, or None for no chip.
        self.whose_move = None
        # ONE QUESTION, EVERY SURFACE: the shared pill registry tells us when a
        # group settles anywhere, so every connected surface can strike it out.
        try:
            from . import pill_sync
            pill_sync.on_settled(self._on_pill_settled)
        except Exception as e:
            log.warning(f"pill_sync subscription failed: {e}")

    def _whose_move_chip(self):
        """The chip to append to an external text, or None. Never raises."""
        fn = getattr(self, "whose_move", None)
        if fn is None or _whose_move_opt_out():
            return None
        try:
            return fn()
        except Exception as e:
            log.warning(f"Whose-move chip failed: {e}")
            return None

    # ── Registry ─────────────────────────────────────────────────

    def register(self, ch):
        """Register a channel. Same name replaces in place (keeps order);
        a new name appends."""
        name = getattr(ch, "name", None)
        for i, existing in enumerate(self._channels):
            if getattr(existing, "name", None) == name:
                self._channels[i] = ch
                return
        self._channels.append(ch)

    def unregister(self, name: str):
        self._channels = [c for c in self._channels
                          if getattr(c, "name", None) != name]
        if self._default == name:
            self._default = None

    def names(self) -> list[str]:
        return [getattr(c, "name", None) for c in self._channels]

    def set_default(self, name: str | None):
        self._default = name

    # ── Delivery ─────────────────────────────────────────────────

    def _journal(self):
        try:
            return self._journal_getter() if self._journal_getter else None
        except Exception:
            return None

    def _agent(self):
        """The live agent for conversation parity, or None. Never raises."""
        try:
            return self._agent_getter() if self._agent_getter else None
        except Exception:
            return None

    def _target(self):
        """Pick ONE target: the default if set, registered and connected,
        else the first connected channel in order.

        A connected channel WITHOUT ``reads_pending`` wins first: a surface that
        already draws every pending item (Edge) is a mirror, not the one
        destination, so it is only chosen when nothing else is connected.
        """
        connected = [c for c in self._channels if _is_connected(c)]
        preferred = [c for c in connected
                     if not getattr(c, "reads_pending", False)]
        for group in (preferred, connected):
            if self._default is not None:
                for c in group:
                    if getattr(c, "name", None) == self._default:
                        return c
            if group:
                return group[0]
        return None

    def _bound_target(self, name: str):
        """The ONE registered channel called ``name`` if it exists and is
        connected, else None. Never falls back to any other channel."""
        for c in self._channels:
            if getattr(c, "name", None) != name:
                continue
            try:
                return c if c.connected() else None
            except Exception:
                return None
        return None

    async def deliver(self, message, event=None, presented=True,
                      journal=True, model=None) -> list[str]:
        """File to the tower journal ALWAYS, then deliver to one channel.

        `journal=False` skips the tower-journal filing (the herald uses it on
        retries so the line reaches the journal exactly once).

        ``model`` names the speaking model (when known) and is forwarded so the
        journal record carries ``meta['model']``.

        Legacy list-return API: delegates ONCE to the receipt path and reports
        only the names of channels the external transport accepted."""
        receipt = await self.deliver_receipt(message, event=event,
                                             presented=presented, journal=journal,
                                             model=model)
        return list(receipt["external_delivered"])

    async def deliver_receipt(self, message, event=None, presented=True,
                              journal=True, target=_UNSET,
                              conversation=_UNSET, model=None) -> dict:
        """Honest per-call receipt for one outbound message.

        Returns a fresh dict (never shared 'last receipt' state)::

            {"local_recorded": bool,          # the journal append succeeded
             "external_delivered": [names],   # transports that accepted
             "external_target": name | None,  # the one destination chosen
             "external_status": "not_configured" | "delivered" | "failed"}

        Invariants: recorded locally != transport accepted. An append or
        transport failure is reflected honestly; cancellation propagates.
        ``target`` binds the transport (SPEC_activity_notifications.md N2b):

        * omitted (private sentinel) -> legacy routing via :meth:`_target`;
        * ``None``                    -> local-only, no external delivery;
        * a nonempty channel name     -> ONLY that registered, connected
          channel; missing or disconnected yields a failed receipt naming the
          bound target and never falls back to another channel.

        Any other ``target`` (non-string, empty string) raises ``ValueError``
        before side effects are performed.

        ``conversation`` binds the destination thread (SPEC N2c1). Omitted
        (private sentinel) preserves the legacy tower journal and routing.
        An explicit conversation must be a nonempty string AND requires an
        explicit ``target`` (``None`` for local-only or a channel name); both
        are validated before any side effect. A scoped delivery files the
        journal append under the exact conversation channel and, when bound to
        a transport, uses ONLY ``async channel.deliver_to(text, conversation)``
        — a missing capability or absent/disconnected transport yields a failed
        receipt bound to that transport, never the legacy ``deliver``
        default-room fallback. ``target=None`` stays local-only.

        ``journal=False`` always reports ``local_recorded=False``.

        ``model`` names the speaking model when known and is recorded as
        ``meta['model']`` on the local journal append (omitted when absent).
        """
        scoped = conversation is not _UNSET
        if scoped and (not isinstance(conversation, str) or not conversation):
            raise ValueError("conversation must be a nonempty string")
        if scoped and target is _UNSET:
            raise ValueError(
                "explicit conversation requires an explicit target")
        if target is not _UNSET and target is not None:
            if not isinstance(target, str) or not target:
                raise ValueError(
                    "target must be None or a nonempty channel name")

        text = _events.apply(event, message)
        local_recorded = False
        if journal:
            # Never raises; a broken journal reports local_recorded=False.
            local_recorded = deliver_local(
                self._journal(), text, event=event,
                channel=conversation if scoped else "tower", model=model,
                agent=self._agent())

        if target is _UNSET:
            chosen = self._target()
        elif target is None:
            chosen = None
        else:
            chosen = self._bound_target(target)

        if chosen is None:
            bound = target not in (_UNSET, None)
            return {"local_recorded": local_recorded,
                    "external_delivered": [],
                    "external_target": target if bound else None,
                    "external_status": "failed" if bound
                                       else "not_configured"}

        name = getattr(chosen, "name", None)
        outbound = present(text) if presented else text
        # The chip rides the external text only — the journal copy above stays
        # clean. A raising callable (or the opt-out) sends the text unchanged.
        chip = self._whose_move_chip()
        if chip:
            outbound = outbound + "\n\n" + str(chip)
        deliver_to = None
        if scoped:
            deliver_to = getattr(chosen, "deliver_to", None)
            if not callable(deliver_to):
                # Scoped transport is unavailable: never fall back to the
                # legacy default-room ``deliver``.
                return {"local_recorded": local_recorded,
                        "external_delivered": [],
                        "external_target": name,
                        "external_status": "failed"}
        # ONE shared pill group for this wake: every surface gets the same id, so
        # whichever surface the operator taps first retires the question
        # everywhere. Only unsolicited routing (legacy ``_UNSET``) mints one; a
        # bound or scoped delivery answers an existing id.
        pgid = ""
        shared = target is _UNSET and not scoped
        if shared:
            pgid = self._register_pills(text)
            self._remember_loop()
        try:
            if scoped:
                ok = await deliver_to(outbound, conversation)
            elif pgid and _takes_kw(chosen.deliver, "pill_group_id"):
                ok = await chosen.deliver(outbound, pill_group_id=pgid)
            else:
                ok = await chosen.deliver(outbound)
        except asyncio.CancelledError:
            # Cancellation is control flow, not a delivery outcome.
            raise
        except Exception as e:
            log.warning(f"Channel {name or '?'} delivery failed: {e}")
            ok = False
        delivered = [name] if ok else []
        if shared:
            # 3-SURFACE FAN-OUT: a surface that already draws every pending item
            # (reads_pending, e.g. Edge) gets the same wake instead of a second
            # question of its own. An idle surface is skipped cleanly.
            delivered.extend(await self._fan_out(outbound, chosen, pgid))
        return {"local_recorded": local_recorded,
                "external_delivered": delivered,
                "external_target": name,
                "external_status": "delivered" if ok else "failed"}

    # ── Shared pills & owner-turn mirroring ──────────────────────

    def _remember_loop(self):
        """Remember the running loop so a sync callback can reach it later."""
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return None
        if not loop.is_closed():
            self._loop = loop
            return loop
        return None

    def _running_loop(self):
        loop = self._remember_loop() or getattr(self, "_loop", None)
        return loop if (loop is not None and not loop.is_closed()) else None

    def _spawn(self, coro) -> bool:
        """Schedule ``coro`` on the hub's loop; False (and closed) when none."""
        loop = self._running_loop()
        if loop is None:
            try:
                coro.close()
            except Exception:
                pass
            return False
        try:
            asyncio.run_coroutine_threadsafe(coro, loop)
            return True
        except Exception as e:
            log.warning(f"Could not schedule owner-turn work: {e}")
            try:
                coro.close()
            except Exception:
                pass
            return False

    def _register_pills(self, text) -> str:
        """Open the shared pill group a wake's options ask for, or '' for none."""
        from . import pill_sync, pills as _pills
        try:
            if not _pills.enabled():
                return ""
            _, opts = _pills.split(text)
            if not opts:
                return ""
            return pill_sync.register_group(opts, channel=OWNER_CHANNEL)
        except Exception as e:
            log.warning(f"Shared pill group registration failed: {e}")
            return ""

    def _pending_channels(self) -> list:
        """Connected surfaces that draw the shared pending registry themselves."""
        return [c for c in self._channels
                if getattr(c, "reads_pending", False) and _is_connected(c)]

    async def _fan_out(self, outbound, chosen, pill_group_id="") -> list[str]:
        """Deliver the same text to every OTHER connected pending surface."""
        names = []
        for c in self._pending_channels():
            if c is chosen:
                continue
            deliver = getattr(c, "deliver", None)
            if not callable(deliver):
                continue
            try:
                if pill_group_id and _takes_kw(deliver, "pill_group_id"):
                    ok = await deliver(outbound, pill_group_id=pill_group_id)
                else:
                    ok = await deliver(outbound)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log.warning(f"Channel {getattr(c, 'name', None) or '?'} "
                            f"fan-out failed: {e}")
                ok = False
            if ok:
                names.append(getattr(c, "name", None))
        return names

    def _bump_pending_turns(self) -> None:
        """Mark one finished turn on every pending surface (no text sent).

        Every surface that draws the shared registry is bumped, connected or
        not: an Edge widget that has not polled yet must still reload history
        the instant a turn starts, not only after it happens to be online.
        """
        for c in self._channels:
            if not getattr(c, "reads_pending", False):
                continue
            turns = getattr(getattr(c, "state", None), "turns", None)
            begin = getattr(turns, "begin", None)
            end = getattr(turns, "end", None)
            if not callable(begin) or not callable(end):
                continue
            try:
                end(begin())
            except Exception as e:
                log.warning(f"Channel {getattr(c, 'name', None) or '?'} turn "
                            f"bump failed: {e}")

    def _owner_turn_text(self, user_text, reply_text, origin_surface) -> str:
        """The mirrored turn: what the operator said, then what the mind said.

        Any trailing ``[[options: ...]]`` tag stays intact here so the outbound
        channel host (``ChannelHost._send``) splits it into native buttons and
        attaches ``pill_group_id``.
        """
        outbound = present(
            reply_text, self._agent(), move=self._whose_move_chip()
        ) if reply_text else ""
        said = user_text or "[attachment]"
        return (f"\U0001f4ac **You ({origin_surface.capitalize()}):** {said}"
                + (f"\n\n{outbound}" if outbound else ""))

    async def _deliver_owner_turn_text(self, text, pill_group_id="") -> bool:
        """Mirror a finished owner turn onto the connected Discord surface."""
        from .channel_migration import DISCORD_EXT
        ch = self._bound_target(DISCORD_EXT)
        if ch is None:
            return False
        deliver = getattr(ch, "deliver", None)
        if not callable(deliver):
            return False
        try:
            if pill_group_id and _takes_kw(deliver, "pill_group_id"):
                return bool(await deliver(text, pill_group_id=pill_group_id))
            return bool(await deliver(text))
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.warning(f"Owner-turn mirror delivery failed: {e}")
            return False

    def _flip_owner_turn_off(self, origin_surface, turn_id) -> None:
        """Flip the active owner turn to running=False and bump its sequence."""
        cur = self._active_owner_turn
        if not (isinstance(cur, dict) and cur.get("running")):
            return
        if turn_id and cur.get("turn_id") != turn_id:
            return
        self._owner_turn_seq += 1
        self._active_owner_turn = {
            "running": False,
            "surface": cur.get("surface", "") or origin_surface,
            "turn_id": cur.get("turn_id", "") or str(turn_id or ""),
            "user_text": "",
            "seq": self._owner_turn_seq,
        }

    def active_owner_turn(self) -> dict | None:
        """A copy of the live owner-turn state, or None when none has run.

        After a turn ends the dict stays available with ``running`` False (and a
        bumped ``seq``) so a transition tracker sees the ``True -> False`` edge.
        """
        cur = self._active_owner_turn
        if cur is None:
            return None
        if isinstance(cur, dict):
            return dict(cur)
        return {"running": False, "surface": "", "turn_id": "",
                "user_text": ""}

    async def start_owner_turn(self, user_text, *, origin_surface,
                               turn_id="") -> str:
        """Mark an owner turn live at its START, before ``agent.respond``.

        Mirrors ONLY the user header to Discord at once, holds an activity lease
        on the bound Discord channel while the turn runs, and bumps every pending
        surface (so Edge reloads history immediately). Returns the turn id.
        """
        self._remember_loop()
        tid = str(turn_id or uuid.uuid4().hex)
        said = user_text or "[attachment]"
        self._owner_turn_seq += 1
        self._active_owner_turn = {"running": True, "surface": origin_surface,
                                   "turn_id": tid, "user_text": said,
                                   "seq": self._owner_turn_seq}
        if origin_surface != "edge":
            self._bump_pending_turns()
        if origin_surface in ("tower", "edge"):
            from .channel_migration import DISCORD_EXT
            ch = self._bound_target(DISCORD_EXT)
            header = (f"\U0001f4ac **You ({origin_surface.capitalize()}):** "
                      f"{said}")
            delivered = await self._deliver_owner_turn_text(header)
            if delivered:
                self._pre_mirrored_turns.add(tid)
            if ch is not None:
                activity = getattr(ch, "activity", None)
                if callable(activity):
                    try:
                        cm = activity()
                        await cm.__aenter__()
                        self._owner_turn_leases[tid] = cm
                    except asyncio.CancelledError:
                        raise
                    except Exception as e:
                        log.warning(f"Owner-turn activity lease failed: {e}")
        return tid

    async def end_owner_turn(self, turn_id="", *, origin_surface="") -> None:
        """Close any Discord activity lease and mark the turn finished."""
        key = str(turn_id or "")
        self._pre_mirrored_turns.discard(key)
        cm = self._owner_turn_leases.pop(key, None)
        if cm is not None:
            try:
                await cm.__aexit__(None, None, None)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log.warning(f"Owner-turn activity lease close failed: {e}")
        self._flip_owner_turn_off(origin_surface, turn_id)

    async def mirror_owner_turn(self, user_text, reply_text, *,
                                origin_surface, pill_group_id=None,
                                turn_id="") -> str:
        """Mirror one interactive owner turn onto the OTHER surfaces.

        Returns the shared pill group id the turn carries ('' for none). A turn
        that ran on Edge does not bump Edge's own turn list; a turn that ran on
        Tower or Edge is drawn on Discord so the DM thread shows the whole
        conversation. When ``turn_id`` names a turn whose user header was already
        mirrored at START, only the reply is delivered here; a standalone call
        keeps the combined header+reply single delivery.
        """
        self._remember_loop()
        pre_sent = bool(turn_id and str(turn_id) in self._pre_mirrored_turns)
        await self.end_owner_turn(turn_id, origin_surface=origin_surface)
        pgid = pill_group_id if pill_group_id is not None \
            else self._register_pills(reply_text)
        pgid = pgid or ""
        if origin_surface != "edge":
            self._bump_pending_turns()
        if origin_surface in ("tower", "edge"):
            if pre_sent:
                outbound = present(
                    reply_text, self._agent(), move=self._whose_move_chip()
                ) if reply_text else ""
                if outbound:
                    await self._deliver_owner_turn_text(outbound, pgid)
            else:
                text = self._owner_turn_text(user_text, reply_text,
                                             origin_surface)
                await self._deliver_owner_turn_text(text, pgid)
        return pgid

    def on_external_owner_turn_start(self, user_text="", *,
                                     origin_surface="discord",
                                     turn_id="") -> str:
        """Sync callback for an owner turn STARTED outside the hub. Never raises."""
        try:
            tid = str(turn_id or uuid.uuid4().hex)
            self._owner_turn_seq += 1
            self._active_owner_turn = {
                "running": True,
                "surface": origin_surface,
                "turn_id": tid,
                "user_text": user_text or "[attachment]",
                "seq": self._owner_turn_seq,
            }
            if origin_surface != "edge":
                self._bump_pending_turns()
            return tid
        except Exception as e:
            log.warning(f"Owner-turn start failed: {e}")
            return str(turn_id or "")

    def on_external_owner_turn(self, user_text="", reply_text="", *,
                               origin_surface="discord", pill_group_id=None,
                               turn_id=""):
        """Sync callback for an owner turn that ran OUTSIDE the hub.

        A Discord DM turn already reached the operator on its own surface, so it
        is mirrored to Discord only when it came from Tower or Edge; every
        surface that is not the origin gets a finished-turn mark. Never raises.
        """
        try:
            self._flip_owner_turn_off(origin_surface, turn_id)
            pgid = pill_group_id if pill_group_id is not None \
                else self._register_pills(reply_text)
            pgid = pgid or ""
            if origin_surface != "edge":
                self._bump_pending_turns()
            if origin_surface in ("tower", "edge"):
                text = self._owner_turn_text(user_text, reply_text,
                                             origin_surface)
                self._spawn(self._deliver_owner_turn_text(text, pgid))
            return pgid
        except Exception as e:
            log.warning(f"Owner-turn mirror failed: {e}")
            return ""

    # ── Pill settle notifications ────────────────────────────────

    def _on_pill_settled(self, event) -> None:
        """pill_sync listener: tell every connected surface a group closed."""
        if not isinstance(event, dict):
            return
        try:
            self._spawn(self._notify_pill_closed(dict(event)))
        except Exception as e:
            log.warning(f"pill_closed broadcast failed: {e}")

    async def _notify_pill_closed(self, payload) -> list[str]:
        """Notify every connected channel that a shared pill group settled."""
        notified = []
        for c in self._channels:
            if not _is_connected(c):
                continue
            name = getattr(c, "name", None)
            hook = getattr(c, "notify_pill_closed", None)
            notify = getattr(c, "notify", None)
            try:
                if callable(hook):
                    await hook(dict(payload))
                elif callable(notify):
                    await notify("pill_closed", dict(payload))
                else:
                    continue
                notified.append(name)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log.warning(f"Channel {name or '?'} pill_closed failed: {e}")
        return notified

    # ── Broadcast ────────────────────────────────────────────────

    async def broadcast(self, method, params) -> list[str]:
        """Notify every CONNECTED channel that has a ``notify``; never raise.

        One channel's failure never stops the others. Returns the names of the
        channels actually notified (SPEC_whose_move_discord.md).
        """
        notified = []
        for c in self._channels:
            try:
                if not c.connected():
                    continue
                notify = getattr(c, "notify", None)
                if not callable(notify):
                    continue
                await notify(method, params)
                notified.append(getattr(c, "name", None))
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log.warning(f"Channel {getattr(c, 'name', None) or '?'} "
                            f"broadcast failed: {e}")
        return notified

    def signature(self) -> tuple:
        """Sorted ``(name, restarts() or 0)`` of the connected channels.

        A reconnect or restart changes this, so a broadcast keyed on it re-sends.
        """
        rows = []
        for c in self._channels:
            try:
                if not c.connected():
                    continue
                try:
                    restarts = c.restarts()
                except Exception:
                    restarts = 0
                if not isinstance(restarts, int) or isinstance(restarts, bool):
                    restarts = 0
                rows.append((getattr(c, "name", None), restarts))
            except Exception:
                continue
        return tuple(sorted(rows, key=lambda row: str(row[0])))

    # ── Approvals ────────────────────────────────────────────────

    @asynccontextmanager
    async def activity(self):
        """Mark a work period as active on the channel that delivery would use."""
        target = self._target()
        cm = None
        if target is not None:
            factory = getattr(target, "activity", None)
            if callable(factory):
                try:
                    cm = factory()
                    await cm.__aenter__()
                except Exception as e:
                    log.warning(f"Channel {getattr(target, 'name', '?')} "
                                f"activity start failed: {e}")
                    cm = None
        try:
            yield
        finally:
            if cm is not None:
                try:
                    await cm.__aexit__(None, None, None)
                except Exception as e:
                    log.warning(f"Channel {getattr(target, 'name', '?')} "
                                f"activity stop failed: {e}")

    def asking_channels(self) -> list:
        """The channels ONE ASKING should ask (SPEC_convoy5 A1.3).

        Connected, able to ask (``ask_approval`` or the A1.4
        ``ask_approval_outcome``) and NOT a reader of the shared pending
        registry: a surface that already draws every pending gate as a card
        (``reads_pending``, e.g. Edge) would otherwise be asked twice.
        Registration order is preserved. A channel whose ``connected()`` raises
        counts as not connected.
        """
        out = []
        for c in self._channels:
            try:
                if not c.connected():
                    continue
            except Exception:
                continue
            if getattr(c, "reads_pending", False):
                continue
            if not (hasattr(c, "ask_approval") or
                    hasattr(c, "ask_approval_outcome")):
                continue
            out.append(c)
        return out

    def can_ask(self) -> bool:
        """True iff some registered channel has ask_approval and is connected.
        A channel whose connected() raises counts as not connected."""
        for c in self._channels:
            if not hasattr(c, "ask_approval"):
                continue
            try:
                if c.connected():
                    return True
            except Exception:
                continue
        return False

    async def request_approval(self, command: str, tier: str) -> bool:
        """Ask every connected, capable channel at once; the first to COMPLETE
        decides. No capable channel -> False."""
        capable = []
        for c in self._channels:
            try:
                if c.connected() and hasattr(c, "ask_approval"):
                    capable.append(c)
            except Exception:
                continue
        if not capable:
            return False

        tasks = [asyncio.ensure_future(c.ask_approval(command, tier))
                 for c in capable]
        try:
            done, pending = await asyncio.wait(tasks,
                                               return_when=asyncio.FIRST_COMPLETED)
            for t in pending:
                t.cancel()
            for t in done:
                try:
                    return bool(t.result())
                except Exception as e:
                    log.warning(f"Approval channel failed: {e}")
                    return False
            return False
        except Exception as e:
            log.warning(f"Approval request failed: {e}")
            for t in tasks:
                t.cancel()
            return False
