"""Job Watcher — turns background-job completion markers into deliveries.

A background job announces that it finished by writing a JSON marker file
(``<job-name>.done``) into the marker folder. This watcher polls that folder,
asks the agent for a short caller-facing summary, and hands the result to the
channel hub as a ``job`` event.

Architecture:
  - Marker dir: neutral default under the system temp dir
    (:data:`MARKER_DIR`), overridable per instance or via
    ``AEDELGARD_JOB_MARKER_DIR``
  - Each job writes ``<job-name>.done`` with JSON status on completion
  - Watcher polls every :data:`POLL_INTERVAL` seconds
  - On detection: read marker (sorted, one at a time), notify, archive the
    marker to ``.processed`` — unreadable markers are set aside as ``.bad``

Nothing here knows about a particular transport: delivery is the hub's job
(``ChannelHub`` files the tower journal entry and talks to whatever channel is
connected), so the watcher carries no chat-platform plumbing at all.
"""

import asyncio
import json
import logging
import os
import tempfile
from pathlib import Path

from .channels import ChannelHub

try:  # the sentinel lives with the provider seam; never fail boot over it
    from .providers import _EMPTY_REPLY_PLACEHOLDER
except Exception:  # pragma: no cover - defensive
    _EMPTY_REPLY_PLACEHOLDER = "(the model returned no content)"

log = logging.getLogger("aedelgard.job_watcher")

# Neutral marker folder: no product-, project-, or person-specific name.
MARKER_DIR = Path(tempfile.gettempdir()) / "aedelgard-jobs"
# The environment override lives beside the default so a body can point the
# watcher at a persistent (survives reboot) folder.
MARKER_DIR_ENV = "AEDELGARD_JOB_MARKER_DIR"
POLL_INTERVAL = 15  # seconds
MARKER_SUFFIX = ".done"
PROCESSED_SUFFIX = ".processed"
BAD_SUFFIX = ".bad"
# The journal/event identity the watcher speaks under (harness/events.py).
JOB_EVENT = "job"
JOB_CHANNEL_ID = "job"


def resolve_marker_dir(marker_dir=None) -> Path:
    """Explicit argument -> ``AEDELGARD_JOB_MARKER_DIR`` -> :data:`MARKER_DIR`.

    A blank or malformed explicit/env value never wins: the watcher must always
    have a usable folder rather than a crash on boot.
    """
    if marker_dir is not None:
        try:
            path = Path(marker_dir)
        except TypeError:
            path = None
        if path is not None and str(path).strip():
            return path
    raw = os.environ.get(MARKER_DIR_ENV, "")
    if isinstance(raw, str) and raw.strip():
        try:
            return Path(raw.strip())
        except (TypeError, ValueError):  # pragma: no cover - defensive
            pass
    return MARKER_DIR


class JobWatcher:
    """Watches for job completion markers and notifies through the hub."""

    def __init__(self, agent, discord_bot=None, hub=None, marker_dir=None):
        self.agent = agent
        # Kept for call-site compatibility only: the hub owns every transport.
        self.discord_bot = discord_bot
        self.hub = hub or ChannelHub(
            journal_getter=lambda: getattr(self.agent, "journal", None))
        self.marker_dir = resolve_marker_dir(marker_dir)
        self._task: asyncio.Task | None = None

    # ── Lifecycle ────────────────────────────────────────────────

    def start(self):
        """Start the watcher loop. Call from an async context.

        Idempotent: a second call while the loop is alive is a no-op, so boot
        paths that re-arm the watcher cannot spawn duplicate watchers.
        """
        running = getattr(self, "_task", None)
        if running is not None and not running.done():
            log.debug("Job watcher already running — start() ignored.")
            return running
        try:
            Path(self.marker_dir).mkdir(parents=True, exist_ok=True)
        except Exception as e:
            log.warning(f"Job watcher could not create {self.marker_dir}: {e}")
        self._task = asyncio.ensure_future(self._watch_loop())
        log.info(f"Job watcher started — monitoring {self.marker_dir}")
        return self._task

    async def _watch_loop(self):
        """Main polling loop."""
        try:
            while True:
                await asyncio.sleep(POLL_INTERVAL)
                await self._check_markers()
        except asyncio.CancelledError:
            log.info("Job watcher cancelled.")
        except Exception as e:
            log.exception(f"Job watcher error: {e}")

    # ── Marker intake ────────────────────────────────────────────

    async def _check_markers(self):
        """Scan for ``.done`` markers, sorted, and process them one at a time."""
        marker_dir = Path(self.marker_dir)
        if not marker_dir.exists():
            return

        try:
            candidates = sorted(marker_dir.glob(f"*{MARKER_SUFFIX}"))
        except Exception as e:
            log.warning(f"Job watcher could not list {marker_dir}: {e}")
            return

        for marker_path in candidates:
            await self._process_marker(marker_path)

    async def _process_marker(self, marker_path: Path):
        """Read one marker, notify, then archive it. Never raises."""
        try:
            raw = marker_path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return  # already handled by another sweep
        except Exception as e:
            log.warning(f"Job watcher could not read {marker_path.name}: {e}")
            return

        try:
            data = json.loads(raw)
        except (json.JSONDecodeError, ValueError) as e:
            log.warning(f"Invalid JSON in marker {marker_path.name}: {e}")
            self._archive(marker_path, BAD_SUFFIX)
            return
        if not isinstance(data, dict):
            # A marker is an object; anything else is unreadable, not a job.
            log.warning(f"Marker {marker_path.name} is not a JSON object.")
            self._archive(marker_path, BAD_SUFFIX)
            return

        job = data.get("job") or marker_path.stem
        try:
            log.info(f"Job completion detected: {marker_path.name} — "
                     f"{data.get('status', 'UNKNOWN')}")
            # Ask the agent for the caller-facing line and deliver it.
            await self._notify(data)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.exception(f"Error processing marker {marker_path.name}: {e}")
            # Leave the marker in place: a transient failure retries next tick.
            return

        self._archive(marker_path, PROCESSED_SUFFIX)
        log.info(f"Marker processed: {job} ({marker_path.name})")

    def _archive(self, marker_path: Path, suffix: str):
        """Move a handled marker aside (``.processed`` / ``.bad``). Never raises."""
        target = marker_path.with_suffix(suffix)
        try:
            marker_path.rename(target)
        except FileNotFoundError:
            pass
        except Exception as e:
            log.warning(f"Job watcher could not archive {marker_path.name}: {e}")
            return
        log.info(f"Marker archived: {target.name}")

    # ── Message shaping ─────────────────────────────────────────

    def _format_notification(self, data: dict) -> str:
        """Neutral, factual summary of a finished job (transport-agnostic).

        Deliberately generic: the watcher may carry any kind of background job,
        so it reports only what the marker actually states.
        """
        if not isinstance(data, dict):
            return "A background job reported a result that could not be read."
        job = data.get("job") or data.get("id") or "unnamed job"
        status = data.get("status") or "UNKNOWN"
        lines = [f"Job **{job}** finished — status: {status}."]
        for key, label in (
            ("elapsed_human", "Duration"),
            ("elapsed_seconds", "Duration (s)"),
            ("exit_code", "Exit code"),
            ("completed_at", "Completed"),
            ("log_file", "Log"),
        ):
            value = data.get(key)
            if value is None or value == "" or value == "?":
                continue
            lines.append(f"{label}: {value}")
        return "\n".join(lines)

    def _build_prompt(self, data: dict) -> str:
        """The prompt handed to the agent for a finished job.

        A caller-supplied ``prompt`` is used VERBATIM — the job decides how it
        wants to be reported. Otherwise a neutral generic brief is used.
        """
        prompt = data.get("prompt") if isinstance(data, dict) else None
        if isinstance(prompt, str) and prompt.strip():
            return prompt
        job = (data.get("job") or data.get("id") or "unnamed job") \
            if isinstance(data, dict) else "unnamed job"
        status = (data.get("status") or "UNKNOWN") if isinstance(data, dict) else "UNKNOWN"
        details = json.dumps(data, indent=2, sort_keys=True, default=str) \
            if isinstance(data, dict) else str(data)
        return (
            "[SYSTEM:JOB_COMPLETE] A background job has finished.\n\n"
            f"Job: {job}\n"
            f"Status: {status}\n"
            f"Details:\n```json\n{details}\n```\n\n"
            "Tell the user, in a sentence or two, what finished and what it "
            "means for them next. State only what the details above support; "
            "if it failed, name the likely cause and the next step."
        )

    # ── Delivery ────────────────────────────────────────────────

    @staticmethod
    def _is_blank_reply(reply) -> bool:
        """True when a reply is unusable (empty, whitespace, or the placeholder)."""
        if not isinstance(reply, str):
            return True
        text = reply.strip()
        return not text or text == _EMPTY_REPLY_PLACEHOLDER

    async def _notify(self, data: dict):
        """Ask the agent for a summary and deliver it as a job event.

        A blank / placeholder reply is SUPPRESSED — a job that "reports only if
        broken" must stay silent when nothing is wrong, and an empty line in the
        thread would be noise, not news.
        """
        prompt = self._build_prompt(data)
        job = (data.get("job") or data.get("id") or "unnamed job") \
            if isinstance(data, dict) else "unnamed job"

        try:
            reply = await self.agent.respond(
                prompt, channel_id=JOB_CHANNEL_ID, origin="system")
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.exception(f"Failed to generate agent response for job {job}: {e}")
            # The job DID end: fall back to the neutral factual summary.
            fallback = self._format_notification(data)
            if not self._is_blank_reply(fallback):
                await self._deliver(fallback)
            return

        if self._is_blank_reply(reply):
            log.info(f"Job notification suppressed for {job}: the reply was empty.")
            return
        await self._deliver(reply)

    async def _deliver(self, message: str):
        """Deliver a job notification through the hub as a 'job' event."""
        await self.hub.deliver(message, event=JOB_EVENT, presented=True)
