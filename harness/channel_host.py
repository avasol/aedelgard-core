"""CHANNEL HOST — the body as a channel client (SPEC_channels.md §4, C2).

A channel runs as its own process, started by the body exactly like an MCP
server: an empty environment plus only its granted key, speaking
newline-delimited JSON-RPC 2.0 over stdio. This module spawns that child,
routes inbound traffic through the owner check, and survives the channel
crashing (restart with backoff; the body never goes down with it).

Stdlib only.
"""
from __future__ import annotations

import asyncio
import inspect
import json
import logging
import os
import re
import subprocess
import threading
import uuid
from contextlib import asynccontextmanager

from . import ui_approval
from . import ask_grid, pills
from . import livery_deliver
from .channel_owners import InboundRouter
from .channel_migration import DISCORD_EXT, OWNER_CHANNEL, owner_journal_key

log = logging.getLogger("aedelgard.channels")

ACTIVITY_LEASE_SECONDS = 30.0
ACTIVITY_RENEW_SECONDS = 10.0

# A channel's stderr log is rotated to <name>.1 once it grows past this size
# (SPEC_convoy3.md S1).
STDERR_LOG_MAX_BYTES = 1024 * 1024

# CommonMark fenced code block opener: up to 3 spaces, 3+ backticks or tildes.
_FENCE_OPEN_RE = re.compile(r"^( {0,3})(`{3,}|~{3,})(.*)$")

# Zero-width space: invisible to the reader, but it breaks a backtick run that
# Discord would otherwise pair with a neighbour into a fenced block.
_ZWSP = "\u200b"


def _backtick_run(line: str, start: int) -> int:
    """Length of the maximal backtick run beginning at ``start``."""
    end = start
    while end < len(line) and line[end] == "`":
        end += 1
    return end - start


def _find_backtick_closer(line: str, start: int, n: int) -> int | None:
    """Index of the next maximal run of exactly ``n`` backticks at/after start."""
    i = start
    while i < len(line):
        if line[i] != "`":
            i += 1
            continue
        run = _backtick_run(line, i)
        if run == n:
            return i
        i += run
    return None


def _break_backtick_run(run: str) -> str:
    """Spread a long backtick run with zero-width spaces so no fence survives.

    Only runs of 3+ backticks are dangerous in prose (a lone `` ` `` or ```` `` ````
    renders literally), so shorter runs are returned byte-for-byte.
    """
    if len(run) < 3:
        return run
    return "`" + _ZWSP.join("`" * (len(run) - 1))


def _normalize_inline_backticks(line: str) -> str:
    """Rewrite multi-backtick inline code spans so no ``` leaks into Discord prose.

    Discord's client matches ` ``` ` before inline code spans, so a CommonMark
    span like ```` ```` ```text … ``` ```` ```` explodes into a multi-line fenced
    block. Each matched span of 2+ backticks becomes a 2-backtick span whose body
    carries at most one consecutive backtick, i.e. ```` `` ... `` ````.
    """
    out: list[str] = []
    i = 0
    while i < len(line):
        if line[i] != "`":
            out.append(line[i])
            i += 1
            continue
        n = _backtick_run(line, i)
        closer = _find_backtick_closer(line, i + n, n)
        if closer is None:
            out.append(_break_backtick_run(line[i:i + n]))
            i += n
            continue
        if n == 1:
            out.append(line[i:closer + 1])
            i = closer + 1
            continue
        inner = line[i + n:closer]
        if (len(inner) >= 2 and inner[0] == " " and inner[-1] == " "
                and inner.strip(" ") != ""):
            body = inner[1:-1]
        else:
            body = inner
        safe_body = body
        while "``" in safe_body:
            safe_body = safe_body.replace("``", "`" + _ZWSP + "`")
        padded = (safe_body.startswith(("`", " ")) or safe_body.endswith(("`", " ")))
        if padded:
            out.append("`` " + safe_body + " ``")
        else:
            out.append("``" + safe_body + "``")
        i = closer + n
    return "".join(out)


def normalize_discord_markdown(text: str) -> str:
    """Make ``text`` survive Discord's markdown parser without changing its words.

    CommonMark fenced code blocks pass through 100% untouched (no zero-width
    spaces at all). Prose lines are rewritten span by span so that no run of 3+
    backticks survives to open an accidental fence, while the visible characters
    the reader sees are unchanged.
    """
    if not isinstance(text, str) or "`" not in text:
        return text
    out: list[str] = []
    fence = None  # (char, count) of the currently open fence
    for line in text.split("\n"):
        if fence is not None:
            ch, n = fence
            if re.fullmatch(r" {0,3}" + re.escape(ch) + "{%d,}\\s*" % n, line):
                fence = None
            out.append(line)
            continue
        match = _FENCE_OPEN_RE.match(line)
        if match:
            marker = match.group(2)
            if not (marker[0] == "`" and "`" in match.group(3)):
                fence = (marker[0], len(marker))
                out.append(line)
                continue
        out.append(_normalize_inline_backticks(line))
    return "\n".join(out)


def _router_accepts(keyword: str) -> bool:
    """True when ``InboundRouter`` can take ``keyword`` (or ``**kwargs``)."""
    try:
        params = inspect.signature(InboundRouter).parameters
    except (TypeError, ValueError):
        return False
    if keyword in params:
        return True
    return any(p.kind is p.VAR_KEYWORD for p in params.values())


class ProcessChannel:
    """A live channel child process, duck-typing the hub channel interface."""

    def __init__(self, name, cmd, env, cwd, owners, respond, command=None,
                 mind_name="", commands=None, inbox=None, approval_timeout=None,
                 backoff=(5, 30, 120, 600), media=None, whose_move=None,
              stderr_log=None, on_owner_turn=None, on_owner_turn_start=None):
        self.name = name
        self.stderr_log = stderr_log
        self.cmd = list(cmd)
        self.env = env
        self.cwd = cwd
        self.owners = owners
        self.mind_name = mind_name
        self.commands = commands or []
        self.approval_timeout = approval_timeout
        self.backoff = tuple(backoff) or (5,)

        self._proc = None
        self._reader = None
        self._loop = None
        self._next_id = 0
        self._pending: dict = {}
        self._approvals: dict = {}
        self._settled_surface = None
        self._conv_locks: dict = {}
        self._write_lock = threading.Lock()
        self._closing = False
        self._hello_ok = False
        self._status_connected = None
        self._account = None
        self._last_error = None
        self._failures = 0
        self._restarts = 0
        self._restart_task = None
        self._stderr_handle = None

        router_kwargs = {}
        # Worker 1's patch may not be merged yet, so only forward the hook when
        # this InboundRouter can actually take it.
        if on_owner_turn_start is not None and _router_accepts("on_owner_turn_start"):
            router_kwargs["on_owner_turn_start"] = on_owner_turn_start
        self._router = InboundRouter(
            name, owners, self._wrap_respond(respond), send=self._send, command=command,
            mind_name=mind_name, inbox=inbox, ask_choice=self._ask_choice,
            media=media, whose_move=whose_move, on_owner_turn=on_owner_turn,
            **router_kwargs)

    def _conv_from_journal_key(self, key):
        """The live conversation id a journal key stands for, or None.

        A unified owner DM turn is journalled under ``OWNER_CHANNEL``
        (``'tower'``), which is a thread name, not a conversation any channel
        process can address (the Discord worker's ``parse_conv`` raises
        ``ValueError: bad conversation id: 'tower'``). Inside
        ``channel_models.owner_surface_scope`` the real surface conv is on the
        scope, so the activity lease names that conversation instead. When no
        scope is active we return ``None`` and let ``activity()`` fall back to
        ``owners.conv_for(name)`` — never ``'tower'``.
        """
        if not isinstance(key, str) or not key:
            return None
        if key == OWNER_CHANNEL:
            from . import channel_models
            scoped = channel_models.active_surface_conv()
            if not isinstance(scoped, str) or not scoped or scoped == OWNER_CHANNEL:
                return None
            prefix = f"{self.name}:"
            if self.name != DISCORD_EXT and scoped.startswith(prefix):
                return scoped[len(prefix):]
            return scoped
        if self.name == DISCORD_EXT:
            return key
        prefix = f"{self.name}:"
        if key.startswith(prefix):
            return key[len(prefix):]
        return key

    def _wrap_respond(self, respond):
        if respond is None:
            return None

        async def _respond(content, key, *args, **kwargs):
            conv = self._conv_from_journal_key(key)
            async with self.activity(conv=conv):
                return await respond(content, key, *args, **kwargs)

        return _respond

    @asynccontextmanager
    async def activity(self, conv=None):
        if not isinstance(conv, str) or not conv:
            try:
                conv = self.owners.conv_for(self.name)
            except Exception:
                conv = None
        if not isinstance(conv, str) or not conv:
            yield
            return

        turn_id = uuid.uuid4().hex

        async def _send_activity(active):
            try:
                params = {"conv": conv, "active": active, "turn_id": turn_id}
                if active:
                    params["lease_seconds"] = ACTIVITY_LEASE_SECONDS
                await self.notify("activity", params)
            except Exception as e:
                log.warning(f"Channel {self.name} activity signal failed: {e}")

        async def _renew():
            while True:
                await asyncio.sleep(ACTIVITY_RENEW_SECONDS)
                await _send_activity(True)

        await _send_activity(True)
        renew_task = asyncio.ensure_future(_renew())
        try:
            yield
        finally:
            renew_task.cancel()
            try:
                await renew_task
            except asyncio.CancelledError:
                pass
            except Exception:
                pass
            await _send_activity(False)

    # ── lifecycle ────────────────────────────────────────────────────────
    async def start(self):
        self._loop = asyncio.get_running_loop()
        self._spawn()
        result = await self.request("hello", {
            "protocol": 1,
            "mind_name": self.mind_name,
            "commands": self.commands,
        })
        self._account = result.get("account")
        self._hello_ok = True

    def _close_stderr_log(self):
        handle = self._stderr_handle
        self._stderr_handle = None
        if handle is not None:
            try:
                handle.close()
            except Exception:
                pass

    def _open_stderr_log(self):
        path = self.stderr_log
        if path is None:
            return None
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            try:
                if path.stat().st_size > STDERR_LOG_MAX_BYTES:
                    os.replace(path, path.with_name(path.name + ".1"))
            except FileNotFoundError:
                pass
            return open(path, "ab")
        except Exception as exc:
            log.warning("Channel %s: cannot open stderr log %s: %s",
                        self.name, path, exc)
            return None

    def _spawn(self):
        self._close_stderr_log()
        self._stderr_handle = self._open_stderr_log()
        kwargs = {}
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self._proc = subprocess.Popen(
            self.cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=(self._stderr_handle if self._stderr_handle is not None
                    else subprocess.DEVNULL),
            env=self.env,
            cwd=str(self.cwd),
            bufsize=0,
            **kwargs,
        )
        self._reader = threading.Thread(target=self._read_loop,
                                        args=(self._proc,), daemon=True)
        self._reader.start()

    def _read_loop(self, proc):
        stream = proc.stdout
        try:
            for raw in iter(stream.readline, b""):
                line = raw.decode("utf-8", "replace").strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                if self._loop is not None:
                    self._loop.call_soon_threadsafe(self._dispatch, msg)
        except Exception:
            pass
        finally:
            if self._loop is not None:
                self._loop.call_soon_threadsafe(self._on_eof, proc)

    def _on_eof(self, proc):
        if self._closing or proc is not self._proc:
            return
        self._hello_ok = False
        self._status_connected = False
        for fut in list(self._pending.values()):
            if not fut.done():
                fut.set_exception(RuntimeError("channel exited"))
        self._pending.clear()
        self._failures += 1
        delay = self.backoff[min(self._failures - 1, len(self.backoff) - 1)]
        log.warning(f"Channel {self.name} exited; restarting in {delay}s")
        # Single-flight (Link Law): a pending restart already holds the token,
        # so a second concurrent one must never be created.
        self._schedule_restart(delay)

    def _healthy(self) -> bool:
        """True when a live child already holds the token and finished hello."""
        proc = self._proc
        return proc is not None and proc.poll() is None and self._hello_ok

    def _schedule_restart(self, delay):
        """Schedule at most one pending ``_restart`` task (single-flight)."""
        task = self._restart_task
        if task is not None and not task.done():
            return task
        if self._closing or self._loop is None:
            return None
        task = self._loop.create_task(self._restart(delay))
        self._restart_task = task
        return task

    def _discard_proc(self):
        """Drop ``self._proc`` and make sure the child cannot outlive it."""
        proc = self._proc
        self._proc = None
        self._hello_ok = False
        if proc is None or proc.poll() is not None:
            return
        try:
            proc.terminate()
        except Exception:
            pass
        try:
            if self._loop is not None:
                self._loop.call_later(2, self._kill_if_alive, proc)
        except Exception:
            pass

    async def _restart(self, delay):
        try:
            await asyncio.sleep(delay)
        except asyncio.CancelledError:
            return
        if self._closing:
            return
        # Link Law: never spawn a second process while a healthy live one
        # already holds the token; a half-started child is reaped first.
        if self._healthy():
            return
        if self._proc is not None:
            self._discard_proc()
        try:
            self._spawn()
            result = await self.request("hello", {
                "protocol": 1,
                "mind_name": self.mind_name,
                "commands": self.commands,
            })
            self._account = result.get("account")
            self._hello_ok = True
            self._failures = 0
            self._restarts += 1
        except Exception as exc:
            log.warning(f"Channel {self.name} restart failed: {exc}")
            # The spawn may have succeeded while hello failed: never leave a
            # second process holding the token (SPEC_channels.md §7).
            self._discard_proc()
            self._failures += 1
            d = self.backoff[min(self._failures - 1, len(self.backoff) - 1)]
            # Step aside so the retry replaces this task instead of being
            # suppressed by the single-flight check.
            self._restart_task = None
            self._schedule_restart(d)

    @staticmethod
    def _kill_if_alive(proc):
        try:
            if proc.poll() is None:
                proc.kill()
        except Exception:
            pass

    async def close(self):
        self._closing = True
        if self._restart_task is not None:
            self._restart_task.cancel()
            self._restart_task = None
        proc = self._proc
        if proc is not None and proc.poll() is None:
            try:
                await self.notify("shutdown", {})
            except Exception:
                pass
            loop = asyncio.get_running_loop()
            try:
                await asyncio.wait_for(
                    loop.run_in_executor(None, proc.wait), 2)
            except Exception:
                try:
                    proc.terminate()
                except Exception:
                    pass
                try:
                    await asyncio.wait_for(
                        loop.run_in_executor(None, proc.wait), 2)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
        self._proc = None
        self._hello_ok = False
        self._status_connected = False
        self._close_stderr_log()

    # ── state ────────────────────────────────────────────────────────────
    def connected(self) -> bool:
        proc = self._proc
        if proc is None or proc.poll() is not None:
            return False
        if not self._hello_ok:
            return False
        if self._status_connected is False:
            return False
        return True

    def account(self):
        return self._account

    def restarts(self) -> int:
        return self._restarts

    # ── wire ─────────────────────────────────────────────────────────────
    def _write(self, msg):
        proc = self._proc
        if proc is None or proc.stdin is None:
            raise RuntimeError("channel is not running")
        data = (json.dumps(msg) + "\n").encode("utf-8")
        with self._write_lock:
            proc.stdin.write(data)
            proc.stdin.flush()

    async def notify(self, method, params):
        self._write({"jsonrpc": "2.0", "method": method, "params": params})

    async def request(self, method, params, timeout=15):
        proc = self._proc
        if proc is None or proc.poll() is not None:
            raise RuntimeError("channel is not running")
        loop = asyncio.get_running_loop()
        self._next_id += 1
        msg_id = self._next_id
        fut = loop.create_future()
        self._pending[msg_id] = fut
        try:
            self._write({"jsonrpc": "2.0", "id": msg_id, "method": method,
                         "params": params})
        except Exception as exc:
            self._pending.pop(msg_id, None)
            raise RuntimeError(str(exc))
        try:
            return await asyncio.wait_for(fut, timeout)
        except asyncio.TimeoutError:
            raise RuntimeError(f"channel request {method!r} timed out")
        finally:
            self._pending.pop(msg_id, None)

    def _dispatch(self, msg):
        if not isinstance(msg, dict):
            return
        if "id" in msg and "method" not in msg:
            fut = self._pending.get(msg.get("id"))
            if fut is not None and not fut.done():
                if "error" in msg:
                    err = msg.get("error") or {}
                    fut.set_exception(
                        RuntimeError(err.get("message") or "channel error"))
                else:
                    fut.set_result(msg.get("result") or {})
            return
        method = msg.get("method")
        params = msg.get("params") or {}
        if method == "message":
            self._loop.create_task(self._handle_message(params))
        elif method == "command":
            self._loop.create_task(self._handle_command(params))
        elif method == "approval_answer":
            self._loop.create_task(self._handle_approval_answer(params))
        elif method == "status":
            self._handle_status(params)

    async def _handle_message(self, params):
        conv = params.get("conv") if isinstance(params, dict) else None
        if not isinstance(conv, str):
            conv = None
        # The unified owner DM serialises on 'tower': a DM and a Tower turn are
        # one conversation and must never interleave.
        conv = owner_journal_key(self.name, conv, self.owners)
        lock = self._conv_locks.get(conv)
        if lock is None:
            lock = asyncio.Lock()
            self._conv_locks[conv] = lock
        async with lock:
            await self._router.on_message(params)

    async def _handle_command(self, params):
        await self._router.on_command(params)

    async def _handle_approval_answer(self, params):
        result = self._router.accept_approval_answer(params)
        if result is None:
            return
        approval_id, approved = result
        rec = self._approvals.get(approval_id)
        if rec is not None and not rec["fut"].done():
            rec["fut"].set_result(approved)

    def _handle_status(self, params):
        if not isinstance(params, dict):
            return
        if "connected" in params:
            self._status_connected = bool(params.get("connected"))
        if params.get("account") is not None:
            self._account = params.get("account")
        if params.get("error"):
            self._last_error = params.get("error")

    # ── outbound ─────────────────────────────────────────────────────────
    async def _send(self, conv, text, attachments=None, reply_to=None,
                    pill_group_id=None):
        try:
            options = []
            text = ask_grid.as_plain(text)
            if pills.enabled():
                text, options = pills.split(text)
            name = getattr(self, "name", None)
            # Discord matches ``` before inline spans, so a CommonMark multi-
            # backtick span turns into a multiline fenced block there.
            if name == DISCORD_EXT:
                text = normalize_discord_markdown(text)
            delivery = None
            if name:
                try:
                    delivery = await asyncio.to_thread(
                        livery_deliver.card_delivery, text, surface=name,
                        existing=len(attachments or []))
                except Exception:
                    delivery = None
            if isinstance(delivery, dict):
                text = delivery.get("text", text)
                attachments = list(attachments or []) + list(
                    delivery.get("attachments") or [])
            params = {"conv": conv, "text": text}
            if attachments:
                params["attachments"] = attachments
            if reply_to:
                params["reply_to"] = reply_to
            if options:
                params["options"] = options
            # Only ever present when there IS a shared group: an exact-dict
            # transport test must see today's params for today's messages.
            if pill_group_id:
                params["pill_group_id"] = pill_group_id
            result = await self.request("deliver", params)
            return bool(result.get("ok"))
        except Exception:
            return False

    async def deliver(self, text, pill_group_id=None):
        conv = self.owners.conv_for(self.name)
        if conv is None:
            return False
        return await self._send(conv, text, pill_group_id=pill_group_id)

    async def notify_pill_closed(self, payload):
        """Tell the surface a shared pill group settled somewhere (any surface).

        The card it drew must be struck out, whichever surface the operator
        tapped, so a second tap never answers the same question twice.
        """
        try:
            await self.notify("pill_closed", payload)
        except Exception as exc:
            log.warning(f"Channel {self.name} pill_closed notify failed: {exc}")

    async def _safe_notify_closed(self, approval_id, outcome, surface=None):
        params = {"id": approval_id, "outcome": outcome}
        if surface:
            params["surface"] = surface
        try:
            await self.notify("approval_closed", params)
        except Exception:
            pass

    def set_settled_surface(self, surface: str | None) -> None:
        """Record which surface won the race (SPEC_omnichannel_approvals S3)."""
        self._settled_surface = surface

    async def _ask_choice(self, conv, question, options):
        try:
            await self.notify("ask_choice", {
                "conv": conv, "question": question, "options": options,
            })
        except Exception:
            pass

    async def ask_approval_outcome(self, command, tier, source: str | None = None):
        """Ask the owner over this channel; report WHICH outcome happened.

        (SPEC_convoy5 A1.4.) Returns ``"cannot_ask"`` at once — without ever
        notifying the child — when there is no bound conversation or the
        channel is not connected. Otherwise it sends ``ask_approval`` as
        before and returns ``"allowed"``, ``"denied"`` or ``"timed_out"``.
        Cancellation still closes the card as ``answered_elsewhere`` and
        re-raises, so a surface that lost the race leaves an honest record.

        ``source`` names WHICH turn or routine opened the gate ("heartbeat
        (scheduled check)", "steward (scheduled housekeeping)"). It rides the
        ``ask_approval`` notification so the card can say where it came from,
        and is omitted entirely when absent — a card never shows a dangling
        label for an unknown origin.
        """
        self._settled_surface = None
        conv = self.owners.conv_for(self.name)
        if conv is None or not self.connected():
            return "cannot_ask"
        loop = asyncio.get_running_loop()
        approval_id = uuid.uuid4().hex
        fut = loop.create_future()
        self._approvals[approval_id] = {"fut": fut}
        if self.approval_timeout is not None:
            timeout = self.approval_timeout
        else:
            timeout = ui_approval.timeout_minutes() * 60
        try:
            payload = {
                "id": approval_id, "conv": conv,
                "command": command, "tier": tier,
            }
            if source:
                payload["source"] = source
            await self.notify("ask_approval", payload)
            try:
                approved = await asyncio.wait_for(fut, timeout)
            except asyncio.TimeoutError:
                await self._safe_notify_closed(approval_id, "timed_out")
                return "timed_out"
            await self._safe_notify_closed(
                approval_id, "allowed" if approved else "denied")
            return "allowed" if approved else "denied"
        except asyncio.CancelledError:
            await self._safe_notify_closed(
                approval_id, "answered_elsewhere",
                surface=getattr(self, "_settled_surface", None))
            raise
        finally:
            self._approvals.pop(approval_id, None)

    async def ask_approval(self, command, tier):
        """Boolean wrapper over :meth:`ask_approval_outcome` (fail-closed)."""
        return (await self.ask_approval_outcome(command, tier)) == "allowed"


# The pills spec (docs/SPEC_pills.md P3) names the channel host `ChannelHost`;
# it is the same live-process channel client.
ChannelHost = ProcessChannel
