"""Discord gateway — relays messages between Discord and the MindAgent."""

from harness.response_status import present

import os
import base64
import logging
import asyncio
import time as _time
from pathlib import Path
from typing import Optional
import discord
from discord.ext import commands
from harness import commands as core_commands
from harness.agent import MindAgent
from harness.compaction import compact_conversation
from harness.error_humanizer import humanize_anthropic_error
from discord_bot import owner_gate

log = logging.getLogger("aedelgard.discord")


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, str(default)))
    except (TypeError, ValueError):
        return default


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, str(default)))
    except (TypeError, ValueError):
        return default


AUTHORIZED_USER_ID = _env_int("DISCORD_AUTHORIZED_USER_ID", 0)
CHANNEL_ID = _env_int("DISCORD_CHANNEL_ID", 0)

# THE PATIENT GATE: a red-tier approval waits as long as the process lives
# by default. Waiting burns zero API tokens (the cascade is suspended at an
# await); an aggressive auto-deny costs a full re-ask cascade whenever the
# operator's attention is elsewhere. Set APPROVAL_TIMEOUT_MINUTES to bound
# the wait; 0 = no timeout.
APPROVAL_TIMEOUT_MINUTES = _env_float("APPROVAL_TIMEOUT_MINUTES", 0.0)

# Discord messages cap at 2000 chars
MAX_DISCORD_LENGTH = 1900

# Image handling
SUPPORTED_IMAGE_TYPES = {"image/jpeg", "image/png", "image/gif", "image/webp"}
MAX_IMAGE_BYTES = 5 * 1024 * 1024  # 5 MB — Claude's per-image limit


# ─── Status report — pricing + formatter ────────────────────────────
#
# Prices in USD per million tokens, current Anthropic public pricing.
# Keep keys matched to the AGENT_MODEL values actually in use.
MODEL_PRICING_USD_PER_MTOK = {
    # Opus family
    "claude-opus-4-7": {"input": 15.00, "cache_read": 1.50, "cache_write": 18.75, "output": 75.00},
    "claude-opus-4-6": {"input": 15.00, "cache_read": 1.50, "cache_write": 18.75, "output": 75.00},
    "claude-opus-4-5": {"input": 15.00, "cache_read": 1.50, "cache_write": 18.75, "output": 75.00},
    # Sonnet family
    "claude-sonnet-4-6": {"input": 3.00, "cache_read": 0.30, "cache_write": 3.75, "output": 15.00},
    "claude-sonnet-4-5": {"input": 3.00, "cache_read": 0.30, "cache_write": 3.75, "output": 15.00},
    "claude-sonnet-4":   {"input": 3.00, "cache_read": 0.30, "cache_write": 3.75, "output": 15.00},
    # Haiku family
    "claude-haiku-4-5":  {"input": 0.80, "cache_read": 0.08, "cache_write": 1.00, "output": 4.00},
}


def _price_call(usage: dict, model: str) -> tuple[float, float, float]:
    """Return (actual_cost_usd, hypothetical_no_cache_cost_usd, savings_pct)
    for a single API call's usage dict {input, cache_read, cache_write, output}.

    Falls back to Sonnet pricing if the model is unknown — still gives a
    usable estimate rather than failing. Returns (0, 0, 0) on malformed usage.
    """
    prices = MODEL_PRICING_USD_PER_MTOK.get(model)
    if prices is None:
        # Try prefix matches (e.g. claude-sonnet-4-6-20250929)
        for k, v in MODEL_PRICING_USD_PER_MTOK.items():
            if model.startswith(k):
                prices = v
                break
    if prices is None:
        prices = MODEL_PRICING_USD_PER_MTOK["claude-sonnet-4-6"]

    try:
        inp = usage.get("input", 0) or 0
        cr = usage.get("cache_read", 0) or 0
        cw = usage.get("cache_write", 0) or 0
        out = usage.get("output", 0) or 0
    except AttributeError:
        return (0.0, 0.0, 0.0)

    actual = (
        inp * prices["input"]
        + cr * prices["cache_read"]
        + cw * prices["cache_write"]
        + out * prices["output"]
    ) / 1_000_000
    no_cache = ((inp + cr + cw) * prices["input"] + out * prices["output"]) / 1_000_000
    savings_pct = (1 - actual / no_cache) * 100 if no_cache > 0 else 0.0
    return (actual, no_cache, savings_pct)


def _progress_bar(pct: float, width: int = 20) -> str:
    """20-char Unicode block progress bar with tier emoji."""
    pct = max(0.0, min(100.0, pct))
    filled = int(round(width * pct / 100))
    bar = "█" * filled + "░" * (width - filled)
    if pct >= 90:
        tier = "🔴"
    elif pct >= 75:
        tier = "🟡"
    else:
        tier = "🟢"
    return f"{tier} `[{bar}]` **{pct:.0f}%**"


def _format_status_report(agent, scheduler) -> str:
    """Build the `/status` + `!status` report.

    Sections:
      - Model + per-model cache minimum + context window
      - Context utilization bar (from last call's total input)
      - Cache efficiency + cost + savings
      - Active channels (top 5 by message count)
      - Output-ceiling streak state (if non-zero)
      - Post-recovery advisory (if any channel has a pending tag)
      - Scheduler (if wired)
    """
    lines: list[str] = []
    lines.append("🕯️ **Aedelgard Harness Status**")
    lines.append(f"**Model:** `{agent.model}` · context window **{agent.context_window:,}** tok · max_output **{agent.max_tokens:,}** tok")
    lines.append("")

    # ── Context window (from last call) ──
    if agent.last_usage:
        u = agent.last_usage
        total_in = (u.get("input", 0) or 0) + (u.get("cache_read", 0) or 0) + (u.get("cache_write", 0) or 0)
        pct = 100 * total_in / agent.context_window if agent.context_window > 0 else 0
        lines.append("**Context (last call)**")
        lines.append(_progress_bar(pct))
        lines.append(f"`{total_in:>7,}` / `{agent.context_window:,}` tokens")
        lines.append("")

        # ── Cache efficiency + cost ──
        cacheable_in = total_in
        cache_read = u.get("cache_read", 0) or 0
        hit_pct = 100 * cache_read / cacheable_in if cacheable_in > 0 else 0
        actual, no_cache, savings_pct = _price_call(u, agent.model)
        lines.append("**Caching (last call)**")
        lines.append(
            f"in=`{u.get('input', 0)}`  cache_read=`{cache_read:,}`  "
            f"cache_write=`{u.get('cache_write', 0):,}`  out=`{u.get('output', 0)}`"
        )
        lines.append(
            f"Hit ratio: **{hit_pct:.1f}%** · "
            f"Cost: **${actual:.4f}**  (vs **${no_cache:.4f}** uncached = **{savings_pct:.0f}% saved**)"
        )
        lines.append("")
    else:
        lines.append("**Context:** *(no API calls yet this session)*")
        lines.append("")

    # ── Channels ──
    channels = agent.conversations
    total_msgs = sum(len(m) for m in channels.values())
    lines.append(f"**Channels** ({len(channels)} active · {total_msgs} msgs total)")
    if channels:
        sorted_ch = sorted(channels.items(), key=lambda kv: -len(kv[1]))
        for cid, msgs in sorted_ch[:5]:
            label = cid if len(cid) <= 20 else cid[:6] + "…" + cid[-4:]
            lines.append(f"• `{label}` — {len(msgs)} msgs")
        if len(sorted_ch) > 5:
            remaining = sum(len(m) for _, m in sorted_ch[5:])
            lines.append(f"• *+{len(sorted_ch) - 5} more channels, {remaining} msgs*")
    else:
        lines.append("*(none)*")
    lines.append("")

    # ── Output-ceiling streak ──
    streaks = getattr(agent, "_output_ceiling_streak", {}) or {}
    active_streaks = {cid: n for cid, n in streaks.items() if n > 0}
    if active_streaks:
        parts = [f"`{cid[:20]}`: {n}/2" for cid, n in active_streaks.items()]
        lines.append(f"**Output ceiling:** 🟡 near-ceiling streak — {', '.join(parts)}")
    else:
        lines.append("**Output ceiling:** ✅ healthy")

    # ── Post-recovery advisory ──
    recovery_tags = getattr(agent, "_post_recovery_archive_tag", {}) or {}
    if recovery_tags:
        tags_str = ", ".join(f"`{t}`" for t in recovery_tags.values())
        lines.append(f"**Post-recovery advisory:** ⚠️ active — archive tags: {tags_str}")
    lines.append("")

    # ── Scheduler ──
    if scheduler:
        s = scheduler.get_status()
        hb_emoji = "🟢 ON" if s["heartbeat_enabled"] else "🔴 OFF"
        custom = " · custom prompt" if s.get("heartbeat_prompt") else ""
        lines.append("**Scheduler**")
        lines.append(f"Heartbeat: {hb_emoji} (every {s['heartbeat_interval']}m{custom})")
        lines.append(f"Morning: {s['morning_time']} · Goodnight: {s['goodnight_time']}")
        lines.append(f"Now: {s['server_time_cet']} · {'Workday' if s['is_workday'] else 'Weekend'}")

    return "\n".join(lines)


def sniff_image_media_type(data: bytes) -> str | None:
    """Detect image media type from magic bytes. Discord's content_type is
    unreliable on iOS (reports PNG screenshots as image/jpeg), and Anthropic's
    API rejects mismatches with a 400."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"GIF87a") or data.startswith(b"GIF89a"):
        return "image/gif"
    if data.startswith(b"RIFF") and len(data) >= 12 and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def chunk_message(text: str) -> list[str]:
    """Split a long message into Discord-safe chunks."""
    if len(text) <= MAX_DISCORD_LENGTH:
        return [text]

    chunks = []
    while text:
        if len(text) <= MAX_DISCORD_LENGTH:
            chunks.append(text)
            break
        # Try to split at a newline
        split_at = text.rfind("\n", 0, MAX_DISCORD_LENGTH)
        if split_at == -1:
            split_at = MAX_DISCORD_LENGTH
        chunks.append(text[:split_at])
        text = text[split_at:].lstrip("\n")
    return chunks


# ─── THE COMMON TONGUE (SPEC_common_tongue.md, CT2): registry rendering ──

MAX_COMMAND_ARGS = 4000


async def run_registry_command(name, args, channel_id) -> dict:
    """Run a core command for a conversation, off the event loop.

    Refuses overlong arguments before building a ctx, and is honest when the
    body has no control panel running for this conversation.
    """
    args = args or ""
    if len(args) > MAX_COMMAND_ARGS:
        return {
            "kind": "text",
            "text": "That is too long for a command (4,000 characters at most).",
        }
    ctx = core_commands.context_for(str(channel_id))
    if ctx is None:
        return {
            "kind": "text",
            "text": "Commands are not available on this body right now "
            "(its control panel is not running).",
        }
    return await asyncio.to_thread(core_commands.run, name, args, ctx)


def split_choice_value(value) -> tuple[str, str]:
    """Split a select value into (command name, argument string)."""
    text = (value or "").strip()
    if not text:
        return ("", "")
    parts = text.split(None, 1)
    name = parts[0]
    rest = parts[1].strip() if len(parts) > 1 else ""
    return (name, rest)


def choice_select_options(options) -> list[discord.SelectOption]:
    """Map registry choice rows to Discord select options (max 25)."""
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


def command_hash_path(memory_dir, app_id) -> Path:
    """Path to the per-application slash command sync hash file."""
    return Path(memory_dir) / f"discord_command_hash_{app_id}.txt"


async def sync_if_changed(tree, hash_path) -> bool:
    """Sync the command tree only when the registry hash changed.

    A failed sync leaves the stored hash untouched so the next start retries.
    """
    current = core_commands.registry_hash(core_commands.registry())
    path = Path(hash_path)
    stored = path.read_text(encoding="utf-8").strip() if path.exists() else None
    if not core_commands.needs_sync(stored, current):
        return False
    try:
        await tree.sync()
    except Exception as e:
        log.warning(f"Slash command sync failed: {e}")
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(current, encoding="utf-8")
    return True


def register_registry_commands(tree, runner) -> list[str]:
    """Render the core command registry as Discord app commands.

    Returns the registered names in registry order.
    """
    names: list[str] = []
    for c in core_commands.registry():
        if c.arg == "none":
            def make_none(command_name):
                async def cb(interaction: discord.Interaction):
                    await runner(interaction, command_name, "")
                return cb

            callback = make_none(c.name)
        else:
            def make_text(command_name):
                async def cb(interaction: discord.Interaction, text: Optional[str] = None):
                    await runner(interaction, command_name, text or "")
                return cb

            callback = make_text(c.name)
        tree.add_command(
            discord.app_commands.Command(
                name=c.name, description=c.description, callback=callback
            )
        )
        names.append(c.name)
    return names


class DiscordChannel:
    """The Discord adapter as a hub channel (SPEC_channels.md C1).

    Duck-typed against harness.channels.ChannelHub: `.name`, `.connected()`,
    `async deliver(text)`, optional `async ask_approval(command, tier)`.
    """

    name = "discord"

    def __init__(self, get_dm, ask=None):
        self._get_dm = get_dm
        self._ask = ask
        self._ready = False

    def connected(self) -> bool:
        return self._ready

    def mark_ready(self):
        self._ready = True

    async def deliver(self, text) -> bool:
        target = await self._get_dm()
        if target is None:
            return False
        for chunk in chunk_message(text):
            await target.send(chunk)
        return True

    async def ask_approval(self, command: str, tier: str) -> bool:
        if not self._ask:
            return False
        return await self._ask(command, tier)


def create_bot(agent: MindAgent, scheduler=None, job_watcher=None) -> commands.Bot:
    """Create and configure the Discord bot."""
    intents = discord.Intents.default()
    intents.message_content = True
    bot = commands.Bot(command_prefix="!", intents=intents)

    root = Path(agent.memory.memory_dir).resolve().parent

    def _is_owner(uid) -> bool:
        return owner_gate.is_owner(root, uid, AUTHORIZED_USER_ID)

    # In-flight approval bubbles keyed by command text. Duplicate requests
    # for the same command (e.g. from max_tokens retries) attach to the
    # existing bubble rather than spawning another.
    pending_approvals: dict[str, "ApprovalView"] = {}

    async def get_dm_channel() -> discord.abc.Messageable | None:
        """Open a direct-message channel with the authorized user.

        Used for unsolicited messages: startup greeting, heartbeat,
        morning/goodnight routines, approval prompts. These should always
        be private — the guild channel (DISCORD_CHANNEL_ID) is for
        conversational replies to the user's posts, not for push messages.

        DM channels aren't in the bot's cache at startup, so we always
        resolve via fetch_user() + create_dm(). discord.py caches the
        result on the user object after the first call.
        """
        uid = owner_gate.owner_id(root, AUTHORIZED_USER_ID)
        if not uid:
            return None
        try:
            user = await bot.fetch_user(uid)
            dm = await user.create_dm()
            return dm
        except Exception as e:
            log.warning(f"Could not open DM with user {uid}: {e}")
            return None

    class ApprovalView(discord.ui.View):
        """Button-based approval prompt. Replaces reaction-based approval to
        avoid the "1/1" counter artifact from the bot's own seed reactions,
        and to give a proper disabled state once resolved."""

        def __init__(self, command: str, future: asyncio.Future):
            _t = APPROVAL_TIMEOUT_MINUTES * 60 if APPROVAL_TIMEOUT_MINUTES > 0 else None
            super().__init__(timeout=_t)
            self.command = command
            self.future = future
            self.message: discord.Message | None = None
            self.dedup_count = 0
            self.asked_at = _time.time()

        async def _resolve(self, interaction: discord.Interaction, approved: bool):
            if not self.future.done():
                self.future.set_result(approved)
            for child in self.children:
                child.disabled = True
            prefix = "✅ Approved" if approved else "❌ Denied"
            suffix = f" (merged {self.dedup_count + 1} requests)" if self.dedup_count else ""
            waited = _time.time() - self.asked_at
            if waited >= 120:
                suffix += f" · after {int(waited // 60)} min"
            await interaction.response.edit_message(
                content=f"{prefix}{suffix}: `{self.command}`",
                view=self,
            )
            self.stop()

        @discord.ui.button(label="Approve", style=discord.ButtonStyle.success, emoji="✅")
        async def approve(self, interaction: discord.Interaction, button: discord.ui.Button):
            if not _is_owner(interaction.user.id):
                await interaction.response.send_message("I do not know you, stranger. 🛡️", ephemeral=True)
                return
            if self.future.done():
                await interaction.response.send_message("Already resolved.", ephemeral=True)
                return
            await self._resolve(interaction, True)

        @discord.ui.button(label="Deny", style=discord.ButtonStyle.danger, emoji="❌")
        async def deny(self, interaction: discord.Interaction, button: discord.ui.Button):
            if not _is_owner(interaction.user.id):
                await interaction.response.send_message("I do not know you, stranger. 🛡️", ephemeral=True)
                return
            if self.future.done():
                await interaction.response.send_message("Already resolved.", ephemeral=True)
                return
            await self._resolve(interaction, False)

        async def on_timeout(self):
            if not self.future.done():
                self.future.set_result(False)
            for child in self.children:
                child.disabled = True
            if self.message:
                try:
                    await self.message.edit(
                        content=f"⏰ Approval window closed — denied after "
                        f"{APPROVAL_TIMEOUT_MINUTES:g} min: `{self.command}`",
                        view=self,
                    )
                except Exception as e:
                    log.debug(f"Could not edit timed-out approval message: {e}")

    async def approval_callback(command: str, tier: str) -> bool:
        """Ask for approval via Discord buttons. Returns True if approved.

        Duplicate requests for the same command while a bubble is already
        in flight attach to the existing Future — the user sees one bubble,
        clicks once, and every caller gets the same answer.
        """
        existing = pending_approvals.get(command)
        if existing is not None and not existing.future.done():
            existing.dedup_count += 1
            log.info(f"Dedup approval ({existing.dedup_count + 1}× for same command): {command[:80]}")
            return await existing.future

        channel = await get_dm_channel()
        if not channel:
            return False

        future: asyncio.Future = asyncio.get_running_loop().create_future()
        view = ApprovalView(command, future)

        patience = (
            f"expires after {APPROVAL_TIMEOUT_MINUTES:g} min"
            if APPROVAL_TIMEOUT_MINUTES > 0
            else "I will wait"
        )
        msg = await channel.send(
            f"🔴 **Approval required**\n```\n{command}\n```\n"
            f"Asked <t:{int(view.asked_at)}:R> · {patience}.",
            view=view,
        )
        view.message = msg
        pending_approvals[command] = view

        try:
            return await future
        finally:
            pending_approvals.pop(command, None)

    # Wire the approval callback into the agent through the hub
    from harness.channels import ChannelHub

    discord_channel = DiscordChannel(get_dm_channel, ask=approval_callback)
    hub = getattr(agent, "channels", None)
    if hub is None:
        hub = ChannelHub(journal_getter=lambda: getattr(agent, "journal", None))
        agent.channels = hub
    hub.register(discord_channel)
    agent.approval_callback = hub.request_approval

    async def context_warning_callback(channel_id: str, message: str):
        """Deliver a context-utilization nudge to the relevant Discord channel.

        channel_id comes from the agent: a numeric string for real Discord
        channels, or a synthetic label ("heartbeat", "morning", "goodnight",
        "default") for scheduler-driven conversations. Numeric goes to that
        channel; everything else falls back to the authorized-user DM so the
        nudge still lands somewhere useful.
        """
        channel = None
        if channel_id.isdigit():
            channel = bot.get_channel(int(channel_id))
        if channel is None:
            channel = await get_dm_channel()
        if channel is None:
            log.warning(f"Could not resolve channel for context warning (channel_id={channel_id})")
            return
        try:
            await channel.send(message)
            log.info(f"Context warning delivered to channel {channel.id}")
        except Exception as e:
            log.warning(f"Could not send context warning: {e}")

    agent.context_warning_callback = context_warning_callback

    # Expose get_dm_channel on the bot so the scheduler can use it
    bot.get_dm_channel = get_dm_channel

    async def safe_send(message: discord.Message, text: str):
        """Send a reply with fallback to channel.send if reply fails."""
        chunks = chunk_message(present(text))
        for chunk in chunks:
            try:
                await message.reply(chunk)
                log.info(f"✅ Reply sent ({len(chunk)} chars) to channel {message.channel.id}")
            except discord.HTTPException as e:
                log.warning(f"⚠️ message.reply() failed: {e} — falling back to channel.send()")
                try:
                    channel = bot.get_channel(message.channel.id)
                    if channel:
                        await channel.send(chunk)
                        log.info(f"✅ Fallback channel.send() succeeded ({len(chunk)} chars)")
                    else:
                        log.error(f"❌ Could not get channel {message.channel.id} for fallback")
                except Exception as e2:
                    log.error(f"❌ Fallback channel.send() also failed: {e2}")
            except Exception as e:
                log.error(f"❌ Unexpected error sending reply: {e}")

    @bot.event
    async def on_ready():
        log.info(f"Connected to Discord as {bot.user} (id: {bot.user.id})")
        discord_channel.mark_ready()

        # Start the scheduler once the event loop is running
        if scheduler:
            scheduler.start()
            log.info("Scheduler started from Discord on_ready.")

        # Start the job watcher once the event loop is running
        if job_watcher:
            job_watcher.start()
            log.info("Job watcher started from Discord on_ready.")

        # Register slash commands with Discord (only when the registry changed)
        try:
            changed = await sync_if_changed(
                bot.tree,
                command_hash_path(
                    agent.memory.memory_dir, bot.application_id or bot.user.id
                ),
            )
            if changed:
                log.info("Slash commands synced (registry changed).")
            else:
                log.info("Slash commands already current — no sync needed.")
        except Exception as e:
            log.warning(f"Slash command sync failed: {e}")

        # Send startup greeting (DM-safe)
        channel = await get_dm_channel()
        if channel:
            await channel.send("🧝‍♀️ Mae govannen. The harness is awake.")
            log.info(f"Startup greeting sent to channel {channel.id}")
        else:
            log.warning("Could not send startup greeting — no channel resolved.")

    @bot.event
    async def on_message(message: discord.Message):
        # Ignore own messages
        if message.author.id == bot.user.id:
            return

        # Security: only respond to authorized user
        if not _is_owner(message.author.id):
            is_dm = isinstance(message.channel, discord.DMChannel)
            if is_dm:
                if owner_gate.handle_stranger(
                        root, message.author.id, message.content,
                        conv=f"dm:{message.author.id}",
                        name=getattr(message.author, "display_name", None)):
                    who = getattr(agent, "mind_name", "") or "your mind"
                    await message.reply(f"Paired with {who}.")
            elif bot.user.mentioned_in(message):
                await message.reply("I do not know you, stranger. 🛡️")
            return

        # Only respond if mentioned or in DM or in the configured channel
        is_dm = isinstance(message.channel, discord.DMChannel)
        is_mentioned = bot.user.mentioned_in(message)
        is_target_channel = message.channel.id == CHANNEL_ID

        if not (is_dm or is_mentioned or is_target_channel):
            return

        # Strip the bot mention from the message
        content = message.content
        if bot.user:
            content = content.replace(f"<@{bot.user.id}>", "").strip()

        if not content:
            return

        # REST command: text-only, no attachments
        content_lower = content.lower().strip()
        if not message.attachments and content_lower in ("rest", "rest.", "rest!"):
            if scheduler:
                scheduler.rest()
            async with message.channel.typing():
                try:
                    channel_id = str(message.channel.id)
                    response = await agent.respond(
                        "[SYSTEM:REST_COMMAND] REST command received. "
                        "Your heartbeat has been disabled. Acknowledge gracefully "
                        "and keep it brief.",
                        channel_id=channel_id,
                    )
                    await safe_send(message, response or "🌙 *(resting — no words needed)*")
                except Exception as e:
                    log.exception("Error processing REST command")
                    await safe_send(message, humanize_anthropic_error(e) or f"⚠️ Something went wrong: `{e}`")
            return

        # Build content blocks: text + any image attachments
        content_blocks = []
        if content:
            content_blocks.append({"type": "text", "text": content})

        skipped = []
        for attachment in message.attachments:
            ct = (attachment.content_type or "").split(";")[0].strip().lower()
            if ct in SUPPORTED_IMAGE_TYPES:
                if attachment.size > MAX_IMAGE_BYTES:
                    skipped.append(
                        f"`{attachment.filename}` "
                        f"({attachment.size // (1024 * 1024)}MB — 5MB limit)"
                    )
                    continue
                try:
                    image_bytes = await attachment.read()
                    sniffed = sniff_image_media_type(image_bytes)
                    if sniffed is None:
                        skipped.append(f"`{attachment.filename}` (unrecognized image format)")
                        continue
                    if sniffed != ct:
                        log.info(f"📎 Media type corrected: {ct} → {sniffed} ({attachment.filename})")
                    b64 = base64.b64encode(image_bytes).decode("utf-8")
                    content_blocks.append({
                        "type": "image",
                        "source": {"type": "base64", "media_type": sniffed, "data": b64},
                    })
                    log.info(f"📎 Image attached: {attachment.filename} ({attachment.size} bytes, {sniffed})")
                except Exception as e:
                    log.warning(f"Failed to read attachment {attachment.filename}: {e}")
                    skipped.append(f"`{attachment.filename}` (download error)")
            elif ct in ("image/heic", "image/heif"):
                skipped.append(
                    f"`{attachment.filename}` (HEIC/HEIF — convert to JPEG or PNG first)"
                )

        if skipped:
            await safe_send(message, f"⚠️ Skipped attachment(s): {', '.join(skipped)}")

        if not content_blocks:
            return

        # Flatten to string for text-only messages (preserves existing behaviour)
        user_input = (
            content_blocks[0]["text"]
            if len(content_blocks) == 1 and content_blocks[0]["type"] == "text"
            else content_blocks
        )

        # Show typing indicator while processing
        log.info(f"📥 Processing message from {message.author} in {message.channel.id}: {content[:80]}")
        async with message.channel.typing():
            try:
                channel_id = str(message.channel.id)
                response = await agent.respond(user_input, channel_id=channel_id)
                log.info(f"📤 Agent response ready ({len(response)} chars), sending to Discord...")
                if not response.strip():
                    log.info("Agent returned empty response — substituting placeholder")
                    response = "🌙 *(nothing to add — acknowledged.)*"
                await safe_send(message, response)

            except Exception as e:
                log.exception("Error processing message")
                await safe_send(message, humanize_anthropic_error(e) or f"⚠️ Something went wrong: `{e}`")

    @bot.command(name="clear")
    async def clear_cmd(ctx: commands.Context):
        """Clear conversation history for this channel (archives to palace first)."""
        if not _is_owner(ctx.author.id):
            return
        archived = await agent.pop_and_archive_history(str(ctx.channel.id))
        suffix = f" ({archived} msgs filed to palace)" if archived else ""
        await ctx.reply(f"🧹 Conversation history cleared.{suffix}")

    @bot.command(name="status")
    async def status_cmd(ctx: commands.Context):
        """Show agent status."""
        if not _is_owner(ctx.author.id):
            return
        await ctx.reply(_format_status_report(agent, scheduler))

    @bot.command(name="new")
    async def new_cmd(ctx: commands.Context):
        """Start a fresh conversation (archives to palace, then clears)."""
        if not _is_owner(ctx.author.id):
            return
        archived = await agent.pop_and_archive_history(str(ctx.channel.id))
        suffix = f" ({archived} msgs filed to palace)" if archived else ""
        await ctx.reply(f"✨ Fresh start. Blank slate.{suffix}")

    @bot.command(name="compact")
    async def compact_cmd(ctx: commands.Context):
        """Compress conversation history by summarizing old tool results."""
        if not _is_owner(ctx.author.id):
            return

        channel_id = str(ctx.channel.id)
        messages = agent._get_messages(channel_id)

        async with ctx.channel.typing():
            try:
                result = await compact_conversation(messages, agent.provider,
                                                    memory_dir=agent.memory.memory_dir)
                imgs = result.get("images_removed", 0)
                if result["summaries_created"] == 0 and imgs == 0:
                    await ctx.reply(f"📚 {len(messages)} messages — nothing to compact.")
                    return
                agent.conversations[channel_id] = result["compacted_messages"]

                ratio_pct = int((1 - result["compression_ratio"]) * 100)
                img_line = f"\nImages: {imgs} stripped" if imgs else ""
                await ctx.reply(
                    f"🗜️ **Compacted**\n"
                    f"Messages: {len(messages)} → {len(result['compacted_messages'])}\n"
                    f"Tokens: {result['tokens_before']} → {result['tokens_after']} (~{ratio_pct}% reduction)\n"
                    f"Summaries: {result['summaries_created']} tool results compressed"
                    f"{img_line}"
                )
                log.info(
                    f"Compaction complete: {len(messages)} msgs, "
                    f"{result['summaries_created']} summaries, "
                    f"{ratio_pct}% token reduction"
                )
            except Exception as e:
                log.exception("Error during compaction")
                await ctx.reply(humanize_anthropic_error(e) or f"⚠️ Compaction failed: `{e}`")

    # ── Slash Commands (THE COMMON TONGUE) ───────────────────────

    async def send_result(interaction: discord.Interaction, result: dict):
        """Send a registry result: text chunks, or a select menu for a choice."""
        options = choice_select_options(result.get("options") or [])
        if result.get("kind") == "choice" and options:
            view = ChoiceView(options)
            await interaction.followup.send(
                content=result.get("question") or "Choose:", view=view
            )
            return
        text = str(result.get("text") or "") or "Done."
        for chunk in chunk_message(text):
            await interaction.followup.send(chunk)

    async def slash_runner(interaction: discord.Interaction, name: str, args: str):
        if not _is_owner(interaction.user.id):
            await interaction.response.send_message(
                "I do not know you, stranger. 🛡️", ephemeral=True
            )
            return
        await interaction.response.defer()
        result = await run_registry_command(name, args, interaction.channel_id)
        await send_result(interaction, result)

    class ChoiceView(discord.ui.View):
        """A select menu rendering a registry choice."""

        def __init__(self, options: list[discord.SelectOption]):
            super().__init__(timeout=300)
            select = discord.ui.Select(placeholder="Choose…", options=options)
            select.callback = self._on_select
            self.add_item(select)

        async def _on_select(self, interaction: discord.Interaction):
            if not _is_owner(interaction.user.id):
                await interaction.response.send_message(
                    "I do not know you, stranger. 🛡️", ephemeral=True
                )
                return
            for child in self.children:
                child.disabled = True
            await interaction.response.edit_message(view=self)
            name, args = split_choice_value(interaction.data.get("values", [""])[0])
            result = await run_registry_command(name, args, interaction.channel_id)
            await send_result(interaction, result)

    register_registry_commands(bot.tree, slash_runner)

    return bot
