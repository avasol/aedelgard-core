"""EXTENSIONS P2 — the runtime that loads approved code extensions.

See SPEC_extensions.md §5.2, §5.6, §5.7, §6, §11.2, §12.5. This module imports
and runs ``extension.py`` for every enabled code extension, exposing the ``ctx``
API to ``register(ctx)``. Registration is all-or-nothing: a broken extension is
contained (recorded in ``errors``) and never takes the body down.

Stdlib only.
"""
import asyncio
import base64
import importlib.util
import inspect
import json
import logging
import os
import sys
import threading
import time
from pathlib import Path

from harness import capabilities
from harness import extensions
from harness import mcp_host
from harness.channel_host import ProcessChannel

log = logging.getLogger("aedelgard.ext_runtime")

CAPABILITY_ENV = capabilities.LEGACY_ENV

DEFAULT_HOOK_TIMEOUTS = {
    "on_turn_end": 2.0,
    "on_boot": 10.0,
    "on_goodnight": 10.0,
    "on_termination": 2.0,
}

_TIERS = ("green", "yellow", "red")


def _core_tool_names():
    from harness import tools
    names = {t.get("name") for t in tools.TOOL_DEFINITIONS if isinstance(t, dict)}
    names |= {t.get("name") for t in tools._ABILITY_TOOL_DEFINITIONS
              if isinstance(t, dict)}
    return names


class _Context:
    """The ``ctx`` handed to ``register(ctx)``. Stages contributions."""

    def __init__(self, runtime, name, body, ext_dir, manifest, daily_log):
        self.name = name
        self.body = body
        self.data_dir = Path(ext_dir) / "data"
        self.local_dir = Path(ext_dir) / "local"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.local_dir.mkdir(parents=True, exist_ok=True)
        self.log = logging.getLogger(f"aedelgard.ext.{name}")
        self._runtime = runtime
        self._manifest = manifest if isinstance(manifest, dict) else {}
        self._daily_log = daily_log
        self.staged_tools = []
        self.staged_hooks = []

    # ── contributions ────────────────────────────────────────────────
    def _contributes(self, key):
        contributes = self._manifest.get("contributes")
        if not isinstance(contributes, dict):
            return []
        value = contributes.get(key)
        return value if isinstance(value, list) else []

    def tool(self, name, definition, handler, tier="green"):
        declared = self._contributes("tools")
        if name not in declared:
            raise extensions.ExtensionError(
                f"tool {name!r} is not declared in contributes.tools")
        if name in _core_tool_names():
            raise extensions.ExtensionError(
                f"tool {name!r} collides with a core tool")
        if name in self._runtime._tools or any(
                t["name"] == name for t in self.staged_tools):
            raise extensions.ExtensionError(
                f"tool {name!r} is already registered")
        if tier not in _TIERS:
            raise extensions.ExtensionError(
                f"tool {name!r} has an invalid tier {tier!r}")
        if not isinstance(definition, dict) \
                or not isinstance(definition.get("description"), str) \
                or not isinstance(definition.get("input_schema"), dict):
            raise extensions.ExtensionError(
                f"tool {name!r} needs a definition with a 'description' string "
                "and an 'input_schema' object")
        self.staged_tools.append({
            "name": name,
            "description": definition["description"],
            "input_schema": definition["input_schema"],
            "tier": tier,
            "handler": handler,
        })

    def hook(self, event, fn):
        if event not in self._contributes("hooks"):
            raise extensions.ExtensionError(
                f"hook {event!r} is not declared in contributes.hooks")
        self.staged_hooks.append((event, fn))

    # ── capabilities ─────────────────────────────────────────────────
    def secret(self, slot):
        declared = self._manifest.get("keyring_slots")
        if not isinstance(declared, list):
            return None
        slots = {s.get("slot") for s in declared if isinstance(s, dict)}
        if slot not in slots:
            return None
        return capabilities.secret(slot)

    def daily_log(self, text):
        entry = f"[ext:{self.name}] {text}"
        if self._daily_log is not None:
            self._daily_log(entry)
            return
        from harness.memory import MemoryManager
        root = Path(self._runtime.data_root)
        MemoryManager(str(root / "config"), str(root / "memory")).append_daily_log(entry)

    def palace_search(self, query, k=5):
        try:
            from harness import palace
            return palace.search(query, k=k)
        except Exception:
            return ""

    async def palace_add(self, content, topic=None, room=None,
                         origin="observation", confidence=1.0):
        declared = self._manifest.get("permissions")
        if not isinstance(declared, list) or "palace_write" not in declared:
            raise extensions.ExtensionError(
                "palace_write permission is not declared")
        from harness import palace
        result = await palace.add_drawer(
            content=content, topic=topic, room=room, origin=origin,
            confidence=confidence)
        self.daily_log(f"filed a memory (room={room}, topic={topic})")
        return result


class Runtime:
    """A loaded set of code extensions for one body."""

    def __init__(self, data_root=None, body=None, daily_log=None,
                 hook_timeouts=None, tool_timeout=300.0):
        self.data_root = data_root
        self.body = body if isinstance(body, dict) else {}
        self.tool_timeout = tool_timeout
        self._tool_timeout = tool_timeout
        self._daily_log = daily_log
        self._hook_timeouts = dict(DEFAULT_HOOK_TIMEOUTS)
        if isinstance(hook_timeouts, dict):
            self._hook_timeouts.update(hook_timeouts)
        self._tools = {}
        self._tool_order = []
        self._hooks = {}
        self._strikes = {}
        self._mcp = {}
        self._mcp_args = {}
        self.channel_specs = {}
        self.elsewhere = {}
        self._channels = {}
        self.errors = {}
        self.loaded = []
        self.dormant = {}
        self._asleep = {}
        self._closed = False

    # ── loading ──────────────────────────────────────────────────────
    @classmethod
    def load(cls, data_root, body=None, daily_log=None, hook_timeouts=None,
             tool_timeout=300.0):
        if body is None:
            from harness import body_identity
            body = body_identity.body_info(data_root)
        runtime = cls(data_root=data_root, body=body, daily_log=daily_log,
                      hook_timeouts=hook_timeouts, tool_timeout=tool_timeout)
        for record in extensions.enabled_code(data_root, body):
            runtime._load_one(record)
        return runtime

    def _load_one(self, record):
        name = record.get("name")
        path = Path(record.get("path", ""))
        approved_hash = record.get("hash", "")
        manifest = record.get("manifest")
        declared = manifest.get("keyring_slots") if isinstance(manifest, dict) else None
        absent = capabilities.missing({"keyring_slots": declared},
                                      capabilities.present())
        if absent:
            self.dormant[name] = absent
            title = name
            if isinstance(manifest, dict) and manifest.get("title"):
                title = manifest.get("title")
            labels = []
            slots = declared if isinstance(declared, list) else []
            by_slot = {}
            for entry in slots:
                if isinstance(entry, dict) and isinstance(entry.get("slot"), str):
                    by_slot[entry["slot"]] = entry
            for slot in absent:
                entry = by_slot.get(slot)
                label = entry.get("label") if isinstance(entry, dict) else None
                labels.append(label if isinstance(label, str) and label else slot)
            tools = []
            contributes = manifest.get("contributes") if isinstance(manifest, dict) else None
            if isinstance(contributes, dict):
                declared_tools = contributes.get("tools")
                if isinstance(declared_tools, list):
                    tools.extend(t for t in declared_tools if isinstance(t, str))
                mcp = contributes.get("mcp")
                if isinstance(mcp, dict) and isinstance(mcp.get("tools"), dict):
                    tools.extend(k for k in mcp["tools"] if isinstance(k, str))
            self._asleep[name] = {
                "title": title,
                "labels": labels,
                "tools": tools,
            }
            return
        try:
            current_hash = extensions.extension_hash(path)
        except Exception as exc:
            self.errors[name] = f"{type(exc).__name__}: {exc}"
            log.warning("extension %s: could not hash: %s", name, exc)
            return
        if current_hash != approved_hash:
            self.errors[name] = (
                "ExtensionError: code changed between check and load")
            log.warning("extension %s: code changed between check and load", name)
            return

        if record.get("kind") == "mcp":
            self._load_mcp(record, path, manifest)
            return

        if record.get("kind") == "channel":
            self._load_channel(record, path, manifest)
            return

        ctx = _Context(self, name, self.body, path, manifest, self._daily_log)
        mod_name = f"aedelgard_ext_{name}_{approved_hash[:12]}"
        try:
            spec = importlib.util.spec_from_file_location(
                mod_name, str(path / "extension.py"))
            if spec is None or spec.loader is None:
                raise ImportError(f"cannot load {path / 'extension.py'}")
            module = importlib.util.module_from_spec(spec)
            sys.modules[mod_name] = module
            try:
                spec.loader.exec_module(module)
            finally:
                sys.modules.pop(mod_name, None)
            register = getattr(module, "register", None)
            if not callable(register):
                raise extensions.ExtensionError(
                    "extension has no register(ctx) function")
            register(ctx)
        except Exception as exc:
            self.errors[name] = f"{type(exc).__name__}: {exc}"
            log.warning("extension %s failed to load: %s", name, exc)
            return

        # commit — all-or-nothing
        for tool in ctx.staged_tools:
            self._tools[tool["name"]] = {
                "name": tool["name"],
                "description": tool["description"],
                "input_schema": tool["input_schema"],
                "tier": tool["tier"],
                "owner": name,
                "handler": tool["handler"],
            }
            self._tool_order.append(tool["name"])
        for event, fn in ctx.staged_hooks:
            self._hooks.setdefault(event, []).append((name, fn))
        self.loaded.append(name)

    # ── mcp extensions ───────────────────────────────────────────────
    _MIME_SUFFIX = {
        "audio/mpeg": "mp3",
        "audio/wav": "wav",
        "audio/ogg": "ogg",
        "image/png": "png",
        "image/jpeg": "jpg",
        "image/webp": "webp",
    }

    def _mcp_start(self, name, cmd, env, cwd):
        client = mcp_host.McpClient(cmd, env=env, cwd=cwd, timeout=10)
        client.start()
        return client

    def _load_mcp(self, record, path, manifest):
        name = record.get("name")
        if not mcp_host.supported():
            self.errors[name] = ("This extension runs as a separate program, "
                                 "which needs a newer Aedelgard app. Update the "
                                 "app to use it.")
            return
        contributes = manifest.get("contributes") if isinstance(manifest, dict) else None
        if not isinstance(contributes, dict):
            contributes = {}
        mcp = contributes.get("mcp")
        if not isinstance(mcp, dict):
            self.errors[name] = "ExtensionError: contributes.mcp is missing"
            return
        declared = mcp.get("tools")
        if not isinstance(declared, dict):
            declared = {}
        server_rel = mcp.get("server")
        server_path = path / server_rel if isinstance(server_rel, str) else None
        data_dir = path / "data"
        try:
            data_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            self.errors[name] = f"{type(exc).__name__}: {exc}"
            return
        slots = manifest.get("keyring_slots") if isinstance(manifest, dict) else None
        granted = {}
        if isinstance(slots, list):
            for entry in slots:
                if isinstance(entry, dict):
                    slot = entry.get("slot")
                    if isinstance(slot, str):
                        granted[slot] = capabilities.secret(slot)
        env = mcp_host.child_env(name, data_dir, granted)
        cmd = mcp_host.server_command(server_path)
        client = None
        try:
            client = self._mcp_start(name, cmd, env, data_dir)
            listed = client.list_tools()
        except Exception as exc:
            if client is not None:
                try:
                    client.close()
                except Exception:
                    pass
            self.errors[name] = f"{type(exc).__name__}: {exc}"
            log.warning("mcp extension %s failed to start: %s", name, exc)
            return

        self._mcp[name] = client
        self._mcp_args[name] = (cmd, env, data_dir)
        for tool in listed:
            if not isinstance(tool, dict):
                continue
            tool_name = tool.get("name")
            if tool_name not in declared:
                continue
            spec = declared.get(tool_name)
            if not isinstance(spec, dict):
                spec = {}
            tier = spec.get("tier") or "yellow"
            timeout = spec.get("timeout")
            if not isinstance(timeout, (int, float)) or isinstance(timeout, bool):
                timeout = 60
            input_schema = tool.get("inputSchema")
            if not isinstance(input_schema, dict):
                input_schema = {"type": "object", "properties": {}}
            full = f"{name}__{tool_name}"
            self._tools[full] = {
                "name": full,
                "description": tool.get("description") or "",
                "input_schema": input_schema,
                "tier": tier,
                "owner": name,
                "handler": self._mcp_handler(name, tool_name, timeout),
            }
            self._tool_order.append(full)
        self.loaded.append(name)

    # ── channel extensions ───────────────────────────────────────────
    def _load_channel(self, record, path, manifest):
        name = record.get("name")
        if not mcp_host.supported():
            self.errors[name] = ("This extension runs as a separate program, "
                                 "which needs a newer Aedelgard app. Update the "
                                 "app to use it.")
            return
        contributes = manifest.get("contributes") if isinstance(manifest, dict) else None
        if not isinstance(contributes, dict):
            contributes = {}
        channel = contributes.get("channel")
        if not isinstance(channel, dict):
            self.errors[name] = "ExtensionError: contributes.channel is missing"
            return
        server_rel = channel.get("server")
        server_path = path / server_rel if isinstance(server_rel, str) else None
        data_dir = path / "data"
        try:
            data_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            self.errors[name] = f"{type(exc).__name__}: {exc}"
            return

        home = extensions.channel_home(self.data_root, name)
        if home is None:
            extensions.claim_channel_home(
                self.data_root, name,
                body=self.body if isinstance(self.body, dict) else None)
            home = extensions.channel_home(self.data_root, name)
        if home != self.body.get("body_id"):
            self.elsewhere[name] = home
            return

        slots = manifest.get("keyring_slots") if isinstance(manifest, dict) else None
        granted = {}
        if isinstance(slots, list):
            for entry in slots:
                if isinstance(entry, dict):
                    slot = entry.get("slot")
                    if isinstance(slot, str):
                        granted[slot] = capabilities.secret(slot, kind='channel')
        env = mcp_host.child_env(name, data_dir, granted)
        cmd = mcp_host.server_command(server_path)
        inbox = path / "local" / "inbox"
        self.channel_specs[name] = {
            "cmd": cmd,
            "env": env,
            "cwd": data_dir,
            "inbox": inbox,
        }
        self.loaded.append(name)

    def channels(self):
        """A copy of the live channel processes, keyed by extension name."""
        return dict(self._channels)

    async def start_channels(self, hub, agent):
        from harness.channel_owners import Owners
        from harness import whose_move

        if self._closed:
            return

        for fut in list(_closing):
            try:
                await asyncio.wrap_future(fut)
            except Exception:
                pass
        _closing.clear()

        if self._closed:
            return

        owners = Owners(self.data_root)

        from harness import commands as commands

        async def handler(name, conv, channel_id, args=""):
            ctx = commands.context_for(channel_id)
            if ctx is None:
                return {"kind": "text",
                        "text": "Commands are not available on this body right "
                                "now (its control panel is not running)."}
            return await asyncio.to_thread(commands.run, name, args, ctx)

        for name, spec in list(self.channel_specs.items()):
            if name in self._channels:
                continue
            ch = ProcessChannel(
                name, spec["cmd"], spec["env"], spec["cwd"], owners,
                respond=agent.respond, command=handler,
                mind_name=getattr(agent, "mind_name", "") or "",
                commands=commands.describe(commands.registry()),
                inbox=spec["inbox"],
                whose_move=whose_move.chip,
                media=lambda key: list(
                    (getattr(agent, "last_media", {}) or {}).get(key, [])),
                stderr_log=Path(self.data_root) / "logs" / "channels" / f"{name}.log",
                # ONE CONVERSATION, EVERY SURFACE: the unified owner DM turn is
                # mirrored onto Tower, Discord and Edge by the hub.
                on_owner_turn=getattr(hub, "on_external_owner_turn", None),
                on_owner_turn_start=getattr(hub, "on_external_owner_turn_start", None))
            try:
                await ch.start()
            except Exception as exc:
                self.errors[name] = f"{type(exc).__name__}: {exc}"
                log.warning("channel %s failed to start: %s", name, exc)
                # A half-started child may already be holding the channel's bot
                # token: close it so the subprocess is never leaked.
                try:
                    await ch.close()
                except Exception as close_exc:
                    log.warning("channel %s could not be closed after a failed "
                                "start: %s", name, close_exc)
                continue
            if self._closed:
                try:
                    await ch.close()
                except Exception:
                    pass
                break
            if hub is not None:
                hub.register(ch)
            self._channels[name] = ch

        place = owners.default_place()
        if hub is not None and place and place.get("ext") in self._channels:
            hub.set_default(place["ext"])

    async def stop_channels(self, hub):
        for name, ch in list(self._channels.items()):
            if hub is not None:
                try:
                    hub.unregister(name)
                except Exception:
                    pass
            try:
                await ch.close()
            except Exception:
                pass
        self._channels = {}

    def _mcp_handler(self, ext, tool, timeout):
        def handler(args):
            client = self._mcp.get(ext)
            if client is None:
                raise RuntimeError("mcp server is not running")
            try:
                result = client.call(tool, args, timeout=timeout)
            except mcp_host.McpError:
                self._mcp_restart(ext)
                raise
            return self._mcp_result(ext, result)
        return handler

    def _mcp_restart(self, ext):
        args = getattr(self, "_mcp_args", {}).get(ext)
        if args is None:
            return
        cmd, env, cwd = args
        old = self._mcp.get(ext)
        if old is not None:
            try:
                old.close()
            except Exception:
                pass
        try:
            self._mcp[ext] = self._mcp_start(ext, cmd, env, cwd)
        except Exception as exc:
            self._mcp.pop(ext, None)
            self.errors[ext] = f"{type(exc).__name__}: {exc}"
            log.warning("mcp extension %s could not restart: %s", ext, exc)

    def _mcp_result(self, ext, result):
        content = result.get("content") or []
        texts = []
        extras = []
        ext_dir = extensions.extensions_dir(self.data_root) / ext
        outbox = ext_dir / "local" / "outbox"
        for i, block in enumerate(content):
            if not isinstance(block, dict):
                continue
            kind = block.get("type")
            if kind == "text":
                texts.append(block.get("text") or "")
            elif kind in ("image", "audio"):
                data = block.get("data")
                if not isinstance(data, str):
                    continue
                suffix = self._MIME_SUFFIX.get(block.get("mimeType"), "bin")
                filename = f"{int(time.time() * 1000)}-{i}.{suffix}"
                try:
                    raw = base64.b64decode(data)
                except Exception as exc:
                    log.warning("mcp extension %s could not decode %s: %s",
                                ext, kind, exc)
                    continue
                try:
                    outbox.mkdir(parents=True, exist_ok=True)
                    (outbox / filename).write_bytes(raw)
                except Exception as exc:
                    log.warning("mcp extension %s could not save %s: %s",
                                ext, kind, exc)
                    continue
                note = f"[{kind} saved: outbox/{filename}]"
                try:
                    from harness import media
                    rec = media.register_bytes(
                        Path(self.data_root) / "memory", raw, kind,
                        block.get("mimeType") or "application/octet-stream",
                        filename, source="ext:" + ext)
                    note += " " + media.marker(rec["id"])
                except Exception as exc:
                    log.warning("mcp extension %s could not register media: %s",
                                ext, exc)
                extras.append(note)
        text = "\n".join(texts)
        if result.get("isError"):
            raise RuntimeError(text)
        if extras:
            text = "\n".join([text, *extras]) if text else "\n".join(extras)
        return text

    def mcp_clients(self):
        """A copy of the live MCP clients, keyed by extension name."""
        return dict(self._mcp)

    def close(self):
        """Stop every MCP child process and every channel process."""
        self._closed = True
        for client in list(self._mcp.values()):
            try:
                client.close()
            except Exception:
                pass
        self._mcp = {}
        self._close_channels()

    def _close_channels(self):
        hub = _attached[1] if _attached else None
        for name, ch in list(self._channels.items()):
            if hub is not None:
                try:
                    hub.unregister(name)
                except Exception:
                    pass
            loop = getattr(ch, "_loop", None)
            if loop is None:
                continue
            try:
                if _on_loop_thread(loop):
                    task = loop.create_task(ch.close())
                    _closing.append(task)
                else:
                    fut = asyncio.run_coroutine_threadsafe(ch.close(), loop)
                    _closing.append(fut)
            except Exception:
                pass
        self._channels = {}

    # ── tool queries ─────────────────────────────────────────────────
    def tool_definitions(self):
        out = []
        for name in self._tool_order:
            entry = self._tools.get(name)
            if entry is None:
                continue
            out.append({
                "name": entry["name"],
                "description": entry["description"],
                "input_schema": entry["input_schema"],
            })
        return out

    def has_tool(self, name):
        return name in self._tools

    def tier(self, name):
        entry = self._tools.get(name)
        return entry["tier"] if entry else None

    def owner(self, name):
        entry = self._tools.get(name)
        return entry["owner"] if entry else None

    def asleep_message(self, tool_name):
        """Honest answer for a tool of a dormant extension, else None."""
        if not isinstance(tool_name, str):
            return None
        for ext, info in self._asleep.items():
            if tool_name.startswith(ext + "__") or tool_name in info.get("tools", []):
                labels = info.get("labels") or []
                joined = " and ".join(labels)
                return (f"[ASLEEP] {info.get('title', ext)} is installed but asleep "
                        f"on this body: it needs {joined} on the keyring. Tell the "
                        f"owner they can add it on the Keys page; do not retry this "
                        f"tool now.")
        return None

    async def call(self, name, inputs):
        entry = self._tools.get(name)
        if entry is None:
            msg = self.asleep_message(name)
            if msg is not None:
                return msg
            return f"[extension ? tool {name} failed] ExtensionError: no such tool"
        ext = entry["owner"]
        handler = entry["handler"]
        try:
            if inspect.iscoroutinefunction(handler):
                result = await asyncio.wait_for(handler(inputs), self.tool_timeout)
            else:
                loop = asyncio.get_event_loop()
                result = await asyncio.wait_for(
                    loop.run_in_executor(None, handler, inputs), self.tool_timeout)
        except asyncio.TimeoutError:
            return (f"[extension {ext} tool {name} timed out after "
                    f"{self.tool_timeout}s]")
        except Exception as exc:
            return (f"[extension {ext} tool {name} failed] "
                    f"{type(exc).__name__}: {exc}")
        if isinstance(result, str):
            return result
        try:
            return json.dumps(result)
        except (TypeError, ValueError):
            return str(result)

    # ── hooks ────────────────────────────────────────────────────────
    def _hook_timeout(self, event):
        return self._hook_timeouts.get(event, 2.0)

    async def fire(self, event, *args):
        for ext, fn in list(self._hooks.get(event, [])):
            key = (ext, event)
            try:
                if inspect.iscoroutinefunction(fn):
                    await asyncio.wait_for(fn(*args), self._hook_timeout(event))
                else:
                    loop = asyncio.get_event_loop()
                    await asyncio.wait_for(
                        loop.run_in_executor(None, lambda f=fn: f(*args)),
                        self._hook_timeout(event))
            except asyncio.TimeoutError:
                self._strikes[key] = self._strikes.get(key, 0) + 1
                log.warning("extension %s hook %s timed out (%d in a row)",
                            ext, event, self._strikes[key])
                if self._strikes[key] >= 3:
                    self._disable(ext, event)
            except Exception as exc:
                log.warning("extension %s hook %s failed: %s", ext, event, exc)
            else:
                self._strikes[key] = 0

    def _disable(self, ext, event):
        try:
            extensions.disable(self.data_root, ext, body=self.body,
                               reason=f"{event} timed out 3 times in a row")
        except Exception as exc:
            log.warning("could not disable extension %s: %s", ext, exc)
        for name in [n for n, e in self._tools.items() if e["owner"] == ext]:
            del self._tools[name]
            if name in self._tool_order:
                self._tool_order.remove(name)
        for ev in list(self._hooks):
            self._hooks[ev] = [(e, f) for (e, f) in self._hooks[ev] if e != ext]
            if not self._hooks[ev]:
                del self._hooks[ev]

    def fire_sync(self, event, *args, timeout=2.0):
        import time
        deadline = time.monotonic() + timeout
        for ext, fn in list(self._hooks.get(event, [])):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            try:
                t = threading.Thread(target=self._run_hook_sync, args=(fn, args),
                                     daemon=True)
                t.start()
                t.join(remaining)
            except Exception as exc:
                log.warning("extension %s hook %s failed: %s", ext, event, exc)

    @staticmethod
    def _run_hook_sync(fn, args):
        try:
            result = fn(*args)
            if inspect.isawaitable(result):
                asyncio.run(result)
        except Exception:
            pass


# ── module-level singleton ───────────────────────────────────────────
# ``ExtensionRuntime`` is the descriptive name for the runtime that loads and
# governs approved code extensions; it is the same class as ``Runtime``.
ExtensionRuntime = Runtime

_lock = threading.Lock()
_reload_lock = threading.Lock()   # serializes module-level reload() calls
_current = None
_generation = 0
_closing: list = []          # pending channel-close futures/tasks
_attached = None             # (loop, hub, agent) or None


def _on_loop_thread(loop) -> bool:
    """Whether the caller is running on ``loop``'s own thread."""
    try:
        return asyncio.get_running_loop() is loop
    except RuntimeError:
        return False


def generation():
    """A counter that moves on every reload()."""
    return _generation


def current():
    """The last loaded Runtime, or an empty one."""
    if _current is None:
        return Runtime()
    return _current


def attach(loop, hub, agent):
    """Remember the loop/hub/agent the runtime should start channels on.

    ``attach(None, None, None)`` clears it. When a runtime already exists and a
    loop is given, its channels are started on that loop.
    """
    global _attached
    _attached = (loop, hub, agent) if loop is not None else None
    if loop is not None and _current is not None:
        try:
            asyncio.run_coroutine_threadsafe(
                _current.start_channels(hub, agent), loop)
        except Exception as exc:
            log.warning("could not start channels on attach: %s", exc)


def reload(data_root, body=None, **kw):
    """Load a fresh Runtime, store it as the current one and return it.

    Serialized: two concurrent reloads would otherwise both read the same
    ``previous`` runtime, load two runtimes, orphan one of them and start two
    channel sets holding the same bot token.
    """
    global _current, _generation
    with _reload_lock:
        previous = _current
        runtime = Runtime.load(data_root, body=body, **kw)
        with _lock:
            _current = runtime
            _generation += 1
        if previous is not None:
            try:
                previous.close()
            except Exception:
                pass
        if _attached is not None:
            loop, hub, agent = _attached
            try:
                asyncio.run_coroutine_threadsafe(runtime.start_channels(hub, agent),
                                                 loop)
            except Exception as exc:
                log.warning("could not start channels after reload: %s", exc)
    return runtime
