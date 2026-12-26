"""Mine guard — serialization, lock-aware retry, failure queue and
self-diagnosis for every `mempalace mine` the harness launches.

WHY THIS EXISTS
    mempalace takes an exclusive palace flock (LOCK_NB) for the whole of a
    mine and, if another miner holds it, exits at once with rc=1 and
    "palace <path> is held by PID <n> (...)". It does not wait.

    The harness launches miners from several independent code paths —
    conversation trims, daily-log archival, /new archival, agent-filed
    drawers, the boot gleaner — and two of them landing in the same minute
    made `palace_add_drawer` report "mine failed" three times in two days.
    Every one of those was a collision with a miner the SAME process had
    started seconds earlier. The content was safe on disk; nothing retried
    it; and the failure string named no cause, so the symptom was
    misdiagnosed (as a tokenisation fault) before the log was read.

WHAT IT DOES
    1. Serialises the harness's own miners behind one asyncio.Lock, so the
       process never races itself.
    2. On a lock collision with an EXTERNAL holder (a CLI run, a stuck
       orphan), waits for that PID to exit — bounded — and retries.
    3. Classifies every failure (lock / timeout / error) with the holder's
       PID and command line, so the caller can say WHY, not just "failed".
    4. Appends every unrecovered failure to a durable queue
       (<archive_root>/unmined_queue.jsonl) and re-mines the queue from a
       background sweep, so a failed filing is deferred, never lost.

    Pure asyncio + stdlib. The actual mine is injected as a coroutine
    (`run_once`) so the same guard serves a subprocess CLI, an in-process
    `mempalace.cli.main()` and tests with a fake miner.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import tempfile
import time
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Awaitable, Callable, Optional

log = logging.getLogger("palace.mine_guard")


def _env_int(name: str, default: int) -> int:
    """Boot-safe int from the environment: a malformed value falls back to
    ``default`` rather than stopping the body from importing or booting."""
    try:
        return int(os.environ.get(name, str(default)))
    except (TypeError, ValueError):
        return default


def _env_float(name: str, default: float) -> float:
    """Boot-safe float from the environment (see ``_env_int``)."""
    try:
        return float(os.environ.get(name, str(default)))
    except (TypeError, ValueError):
        return default


# Bounded wait for an external lock holder before we give up and queue.
MINE_LOCK_WAIT_SEC = _env_int("PALACE_MINE_LOCK_WAIT_SEC", 150)
# How often we re-check whether the holder is still alive.
MINE_LOCK_POLL_SEC = _env_float("PALACE_MINE_LOCK_POLL_SEC", 3.0)
# Attempts per guarded mine (each lock collision costs one attempt).
MINE_MAX_ATTEMPTS = 3
# Background sweep cadence and per-sweep batch.
SWEEP_INTERVAL_SEC = _env_int("PALACE_UNMINED_SWEEP_SEC", 600)
SWEEP_BATCH = 10
# A queued failure is retried with exponential backoff (interval × 2^failures,
# capped) and QUARANTINED after this many failures: a mine that has failed six
# times the same way is deterministic, and retrying it every sweep only burns
# the palace lock (observed 2026-09-07: one 180s-timeout batch retried 16×,
# ~30% lock occupancy, every retry doomed).
QUEUE_MAX_FAILURES = _env_int("PALACE_UNMINED_MAX_FAILURES", 6)
QUEUE_BACKOFF_CAP_SEC = _env_int("PALACE_UNMINED_BACKOFF_CAP_SEC", 21600)
# Pre-flight budget for one mine. A batch beyond these is never a legitimate
# drawer filing or daily-log archive — it is a bulk-ingest by mistake (the
# 2026-09-03 wound: 88k noise drawers; 2026-09-07: a whole memory/ tree =
# 944 files / 610k drawers). Refused with kind="oversize"; not queued.
MAX_BATCH_FILES = _env_int("PALACE_MINE_MAX_FILES", 300)
MAX_BATCH_BYTES = _env_int("PALACE_MINE_MAX_BYTES", 25 * 1024 * 1024)

_HOLDER_RE = re.compile(r"is held by PID (\d+)(?: \(([^)]*)\))?")

# One gate per process: our own miners never contend with each other.
_MINE_GATE: Optional[asyncio.Lock] = None


def _gate() -> asyncio.Lock:
    global _MINE_GATE
    if _MINE_GATE is None:
        _MINE_GATE = asyncio.Lock()
    return _MINE_GATE


# RunOnce performs exactly one mine attempt and returns (rc, stdout, stderr).
# It may raise asyncio.TimeoutError; the guard classifies that as "timeout".
RunOnce = Callable[[], Awaitable[tuple[int, str, str]]]


@dataclass
class MineDiagnosis:
    kind: str                      # "ok" | "lock" | "timeout" | "error"
    rc: Optional[int] = None
    holder_pid: Optional[int] = None
    holder_cmd: Optional[str] = None
    holder_alive: Optional[bool] = None
    detail: str = ""
    attempts: int = 1
    waited_sec: float = 0.0

    def human(self) -> str:
        if self.kind == "ok":
            return "ok"
        if self.kind == "lock":
            tail = (f"; waited {self.waited_sec:.0f}s over {self.attempts} attempt(s)")
            if self.holder_pid and self.holder_pid == os.getpid():
                # Our own gate: never name this body as a foreign "holder" — a
                # stale lock file can name us, and "PID <self> still running"
                # reads like a stranger is mining the palace.
                return f"palace lock held by this body (PID {self.holder_pid}){tail}"
            who = f"PID {self.holder_pid}" if self.holder_pid else "another process"
            cmd = f" (`{_short(self.holder_cmd)}`)" if self.holder_cmd else ""
            state = "" if self.holder_alive is None else (" still running" if self.holder_alive else " — exited")
            return f"palace lock held by {who}{cmd}{state}{tail}"
        if self.kind == "timeout":
            return f"miner exceeded its timeout ({self.detail})"
        if self.kind == "oversize":
            return f"batch refused before mining — {self.detail}"
        return f"miner rc={self.rc}: {_short(self.detail, 220)}"


def _short(s: Optional[str], n: int = 90) -> str:
    s = (s or "").strip().replace("\n", " ")
    return s if len(s) <= n else s[: n - 1] + "…"


# ── Diagnosis ────────────────────────────────────────────────────────────────

def classify_failure(rc: int, out: str, err: str) -> MineDiagnosis:
    """Turn a miner's exit into a named cause. Pure; no I/O beyond /proc."""
    if rc == 0:
        return MineDiagnosis(kind="ok", rc=0)
    text = f"{err}\n{out}"
    m = _HOLDER_RE.search(text)
    if m:
        pid = int(m.group(1))
        cmd = m.group(2) or holder_cmdline(pid)
        return MineDiagnosis(kind="lock", rc=rc, holder_pid=pid, holder_cmd=cmd,
                             holder_alive=pid_alive(pid), detail=_short(text, 300))
    return MineDiagnosis(kind="error", rc=rc, detail=(err or out).strip()[:600])


def pid_alive(pid: int) -> bool:
    """Liveness probe. NEVER os.kill(pid, 0) on Windows — there it is
    TerminateProcess, not a probe; the body runs on Windows."""
    if pid <= 0:
        return False
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes
            k32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            STILL_ACTIVE = 259
            h = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if not h:
                return False
            try:
                code = wintypes.DWORD()
                if not k32.GetExitCodeProcess(h, ctypes.byref(code)):
                    return False
                return code.value == STILL_ACTIVE
            finally:
                k32.CloseHandle(h)
        except Exception:
            return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except Exception:
        return False


def holder_cmdline(pid: int) -> Optional[str]:
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
        return raw.replace(b"\x00", b" ").decode(errors="replace").strip() or None
    except Exception:
        return None


# ── Pre-flight ───────────────────────────────────────────────────────────────

def measure_batch(batch_dir: Path) -> tuple[int, int]:
    """(files, bytes) under *batch_dir*, recursively. Cheap: stat only."""
    files = 0
    size = 0
    for p in Path(batch_dir).rglob("*"):
        if p.is_file():
            files += 1
            try:
                size += p.stat().st_size
            except OSError:
                pass
    return files, size


def sanitize_batch_files(batch_dir: Path) -> int:
    """Scrub any base64 runs >= 300 chars from text files in batch_dir before mining.
    Returns count of scrubbed files."""
    b64_run = re.compile(r"[A-Za-z0-9+/=]{300,}")
    scrubbed = 0
    for p in Path(batch_dir).rglob("*"):
        if p.is_file() and p.suffix in (".md", ".json", ".txt", ".jsonl"):
            try:
                txt = p.read_text(encoding="utf-8")
                if b64_run.search(txt):
                    new_txt = b64_run.sub("[binary omitted]", txt)
                    p.write_text(new_txt, encoding="utf-8")
                    scrubbed += 1
            except Exception:
                pass
    return scrubbed


def preflight(batch_dir: Path, *, max_files: int = MAX_BATCH_FILES,
              max_bytes: int = MAX_BATCH_BYTES) -> Optional[MineDiagnosis]:
    """Refuse a batch that no legitimate filing could produce. Returns a
    diagnosis (kind="oversize") to refuse with, or None to proceed."""
    files, size = measure_batch(batch_dir)
    if files > max_files or size > max_bytes:
        return MineDiagnosis(
            kind="oversize", rc=None,
            detail=(f"{files} files / {size / 1_048_576:.1f} MiB exceeds the mine budget "
                    f"({max_files} files / {max_bytes / 1_048_576:.0f} MiB). "
                    f"This is a bulk ingest, not a filing: stage what you mean to mine."),
        )
    scrubbed = sanitize_batch_files(batch_dir)
    if scrubbed:
        log.info(f"Pre-flight sanitized binary payloads in {scrubbed} file(s) in {batch_dir.name}")
    return None


# ── Lock probe (I-066): never load a locked palace's HNSW to learn it is locked ──
#
# THE WOUND: `add_drawer`'s fast draw and `diary_write` embed in-process, which
# opens this palace's collection and loads the whole HNSW segment from disk
# (~150k drawers). With a miner already holding the palace that load is pure
# waste — and the collision is only discovered afterwards, from inside a worker
# thread. Probing the mine lock FIRST turns a lock collision into a queue entry
# that costs microseconds instead of an HNSW load.

# Where the library parks per-palace mine locks:
# `mine_palace_<sha256(normcase(realpath(palace)))[:16]>.lock`. The probe checks
# every plausible directory, so a body whose library version keeps its locks
# somewhere else still gets the fast path. `PALACE_MINE_LOCK_DIR` overrides.
DEFAULT_LOCK_DIRS = (
    Path(tempfile.gettempdir()) / "mempalace-locks",
    Path(tempfile.gettempdir()) / "mempalace",
    Path.home() / ".mempalace" / "locks",
)

_LOCK_HOLDER_RE = re.compile(r"PID\s+(\d+)(?:\s*\(([^)]*)\))?")
# mempalace on Windows writes "\x00<pid> <exe path>" (the leading NUL is the
# lock writer's flourish); some versions write the bare PID alone.
_LOCK_HOLDER_BARE_RE = re.compile(r"^(\d+)(?:[ \t]+(\S[^\r\n]*))?[ \t]*$", re.MULTILINE)
# What a lock file may pad its payload with before the holder line starts.
_LOCK_PAD = "\x00 \t\r\n"


def _palace_key(palace_path: str) -> str:
    """The library's lock-file key: sha256 over the normcased realpath."""
    resolved = os.path.realpath(os.path.expanduser(str(palace_path)))
    return hashlib.sha256(os.path.normcase(resolved).encode()).hexdigest()[:16]


def _lock_dirs(lock_dir=None) -> list[Path]:
    if lock_dir is not None:
        return [Path(lock_dir)]
    env_dir = os.environ.get("PALACE_MINE_LOCK_DIR")
    if env_dir:
        return [Path(env_dir)]
    return list(DEFAULT_LOCK_DIRS)


def mine_lock_candidates(palace_path: Optional[str] = None, *, lock_dir=None) -> list[Path]:
    """Every lock file a live miner could hold for *palace_path*, likeliest first."""
    palace = Path(palace_path or os.environ.get("MEMPALACE_PATH")
                  or str(Path.home() / ".mempalace" / "palace"))
    name = f"mine_palace_{_palace_key(str(palace))}.lock"
    dirs = _lock_dirs(lock_dir)
    if lock_dir is None and not os.environ.get("PALACE_MINE_LOCK_DIR"):
        dirs += [palace, palace.parent]  # a hash-named lock beside the palace itself
    return [d / name for d in dirs]


def _lock_holder_diag(lock: Path) -> MineDiagnosis:
    """A held lock file names its holder; read the PID and command back out.

    Two shapes exist in the wild: mempalace's ``"\\x00<pid> <exe>"`` (leading
    NUL bytes, no "PID" keyword) and the harness's ``"PID <n> (<cmd>)"``. A
    file whose payload names no PID tells us NOTHING about liveness: report
    ``holder_alive=None`` (unknown) rather than claiming a live holder."""
    try:
        raw = lock.read_text(encoding="utf-8", errors="replace")
    except (OSError, ValueError):
        raw = ""
    text = raw.lstrip(_LOCK_PAD)
    pid: Optional[int] = None
    cmd: Optional[str] = None
    m = _LOCK_HOLDER_RE.search(text)
    if m:
        pid = int(m.group(1))
        cmd = (m.group(2) or "").strip() or None
    else:
        m = _LOCK_HOLDER_BARE_RE.search(text)
        if m:
            pid = int(m.group(1))
            cmd = (m.group(2) or "").strip() or None
    if pid is not None and cmd is None:
        cmd = holder_cmdline(pid)
    return MineDiagnosis(kind="lock", holder_pid=pid, holder_cmd=cmd,
                         holder_alive=pid_alive(pid) if pid is not None else None,
                         detail=_short(text, 300) or f"mine lock held: {lock.name}")


def _probe_lock_file(lock: Path) -> Optional[MineDiagnosis]:
    """Non-blocking exclusive lock probe on *lock*: refusal means a miner holds it."""
    if not lock.exists():
        return None
    try:
        import fcntl
    except ImportError:
        return _probe_lock_file_windows(lock)
    try:
        fh = open(lock, "rb")
    except OSError:
        return None
    try:
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return _lock_holder_diag(lock)
        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
    except OSError:
        return None
    finally:
        fh.close()
    return None


def _live_foreign_holder(lock: Path) -> Optional[MineDiagnosis]:
    """The lock file's content as evidence — but only for a LIVE, FOREIGN holder.

    Used where the OS lock cannot be probed (no msvcrt, or the file is not
    writable so no byte range could be locked): a stale PID, an exited holder,
    this body's own leftover file, or an unparseable file all mean idle."""
    diag = _lock_holder_diag(lock)
    if (diag.holder_pid is None or diag.holder_alive is not True
            or diag.holder_pid == os.getpid()):
        return None
    return diag


def _probe_lock_file_windows(lock: Path) -> Optional[MineDiagnosis]:
    """Windows has no flock: take a real byte-range lock with msvcrt instead.

    The lock file's *content* is only a hint — a crashed miner leaves the file
    (and its PID) behind. The OS lock is the truth, so probe it: if we can take
    a non-blocking 1-byte lock nobody holds the mine, whatever the file says.
    Only when the OS lock is held do we believe the file's holder PID.

    msvcrt.locking needs a writable handle: on a read-only handle it always
    raises (EACCES), which would look like a held lock forever. So when the file
    cannot be opened ``r+b`` we never probe it with a ``rb`` handle — we fall
    through to the file's PID, reporting busy only for a live foreign holder."""
    try:
        import msvcrt  # type: ignore[import-not-found]
    except ImportError:
        msvcrt = None  # type: ignore[assignment]
    if msvcrt is not None:
        try:
            fh = open(lock, "r+b")
        except OSError:
            # Unwritable (read-only file, sharing violation): no OS probe is
            # possible without a false EACCES, so trust the PID — live/foreign
            # only — rather than calling msvcrt.locking on a read-only handle.
            return _live_foreign_holder(lock)
        try:
            try:
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                # The OS lock is held: believe the file's holder PID here.
                return _lock_holder_diag(lock)
            except Exception:
                return None
            try:
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
            return None
        finally:
            fh.close()
    # No msvcrt at all: a lock file naming a LIVE FOREIGN holder is the signal.
    return _live_foreign_holder(lock)


def probe_mine_lock(palace_path: Optional[str] = None, *,
                    lock_dir=None) -> Optional[MineDiagnosis]:
    """Is a mine in progress? `None` means idle — the caller may load the palace.

    Cheap, synchronous and non-blocking (stat + one flock attempt): it must be
    safe to call on the hot filing path, from inside a running event loop, and
    from a function that has no loop at all. Two holders count: this process's
    own mine gate, and any external miner holding the library's palace lock.
    """
    gate = _MINE_GATE
    if gate is not None and gate.locked():
        return MineDiagnosis(kind="lock", holder_pid=os.getpid(), holder_alive=True,
                             detail="this process is already mining (mine gate held)")
    for lock in mine_lock_candidates(palace_path, lock_dir=lock_dir):
        diag = _probe_lock_file(lock)
        if diag is not None:
            return diag
    return None


# ── Deferral (I-066): queue the filing instead of mining it now ──────────────

def deferred_drawer_message(diag: Optional[MineDiagnosis], batch_dir, depth: int,
                            *, label: str = "[palace add]") -> str:
    """The one wording for a filing that was queued rather than mined."""
    cause = diag.human() if diag is not None else "unknown"
    return (f"{label} mine deferred — {cause}. Content is safe at {batch_dir} "
            f"and queued for automatic retry (queue depth {depth}); it is not yet searchable.")


def defer_drawer_batch(batch_dir, diag: MineDiagnosis, *, archive_root, wing: str = "",
                       agent: str = "agent-add", mode: Optional[str] = None,
                       extract: Optional[str] = None, label: str = "[palace add]") -> str:
    """Queue an ALREADY-WRITTEN batch for the sweeping miner; return the report.

    The content is on disk before this runs, so a lock collision costs a queue
    entry, never a filing — and never a duplicate HNSW load. Returns the same
    cause-bearing wording the inline blocks used to build by hand."""
    depth = enqueue_failure(Path(archive_root), Path(batch_dir), diag,
                            agent=agent, wing=wing, mode=mode, extract=extract)
    # INFO, not WARNING: a deferral is the designed path (the content is on
    # disk and the sweeper files it), not a problem. Only an entry that misses
    # its sweep retry (OVERDUE) or is quarantined reaches Recent problems.
    log.info("%s mine deferred (%s) — queued %s (depth=%d)",
             label, diag.human(), Path(batch_dir).name, depth)
    return deferred_drawer_message(diag, batch_dir, depth, label=label)


def _slug(text: str, limit: int = 40) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")[:limit] or "entry"


def defer_diary_entry(entry: str, topic: str, agent_name: str, diag: MineDiagnosis, *,
                      archive_root, agent: str = "agent-diary") -> str:
    """Archive a diary entry to disk and queue it for the sweeping miner.

    `tool_diary_write()` embeds in-process — i.e. it loads the palace's HNSW
    segment — which is exactly what a running miner already holds the lock for.
    Writing the entry as a batch now keeps the reflection and loses nothing:
    the sweeper mines it through the same guarded path once the lock is free.
    """
    ts = time.strftime("%Y-%m-%dT%H-%M-%S")
    slug = _slug(topic or "general")
    batch_dir = Path(archive_root) / f"agent_diary_{ts}_{slug}"
    body = "\n".join([
        f"# Diary entry — {agent_name}", "",
        f"- filed: {ts}", f"- wing: {agent_name}", f"- topic: {topic}",
        "- deferred: palace mine lock held", "", "---", "", (entry or "").strip(), "",
    ])
    try:
        batch_dir.mkdir(parents=True, exist_ok=True)
        (batch_dir / f"{ts}_{slug}.md").write_text(body, encoding="utf-8")
    except OSError as e:
        return f"[diary write] {type(e).__name__}: {e}"
    # Write-time truth: stamp the corridor open NOW — the sweeper may mine
    # this batch under a later heading (the same manifest add_drawer writes).
    try:
        from .palace import _write_corridor_manifest as _stamp_corridor
        _stamp_corridor(batch_dir)
    except Exception:
        pass
    return defer_drawer_batch(batch_dir, diag, archive_root=archive_root, wing=agent_name,
                              agent=agent, label="[diary write]")


# ── Guarded mine ─────────────────────────────────────────────────────────────

async def guarded_mine(run_once: RunOnce, *, label: str = "mine",
                       max_attempts: int = MINE_MAX_ATTEMPTS,
                       lock_wait_sec: float = MINE_LOCK_WAIT_SEC,
                       poll_sec: float = MINE_LOCK_POLL_SEC) -> MineDiagnosis:
    """Run one mine under the process gate, retrying across external lock
    holders. Never raises. Returns the final diagnosis (kind=="ok" on success)."""
    started = time.monotonic()
    diag = MineDiagnosis(kind="error", detail="not run")
    async with _gate():
        for attempt in range(1, max_attempts + 1):
            try:
                rc, out, err = await run_once()
                diag = classify_failure(rc, out, err)
            except asyncio.TimeoutError as e:
                diag = MineDiagnosis(kind="timeout", detail=str(e) or "asyncio.TimeoutError")
            except Exception as e:  # a broken invocation is an error, not a crash
                diag = MineDiagnosis(kind="error", detail=f"{type(e).__name__}: {e}")
            diag.attempts = attempt
            diag.waited_sec = time.monotonic() - started
            if diag.kind == "ok":
                return diag
            if diag.kind != "lock" or attempt == max_attempts:
                break
            # External holder: wait for it to exit, bounded, then try again.
            remaining = lock_wait_sec - (time.monotonic() - started)
            if remaining <= 0:
                break
            log.info(f"{label}: palace lock held by PID {diag.holder_pid} "
                     f"({_short(diag.holder_cmd)}); waiting up to {remaining:.0f}s")
            await _wait_for_pid_exit(diag.holder_pid, remaining, poll_sec)
    # A lock collision is queued and retried (see defer_drawer_batch); only a
    # timeout or an error is a problem worth Recent problems on first sight.
    (log.info if diag.kind == "lock" else log.warning)(
        f"{label}: mine did not complete — {diag.human()}")
    return diag


def with_settle(run_once: RunOnce, settle: Callable[[], Awaitable[None]]):
    """Wrap *run_once* so *settle* runs right after a clean exit, i.e. while
    ``guarded_mine`` still holds the gate. Returns ``(once, ensure_settled)``.

    WHY (2026-11-23): the post-mine corridor stamp and HNSW flush write to the
    palace in-process and take mempalace's non-blocking palace lock. Run after
    the gate opened, they lost that lock to the body's own next miner
    ("corridor stamp failed ... is held by PID n") and the stamp was never
    retried. ``ensure_settled`` covers a guard that reported ok without
    running ``once``; after a real guarded mine it is a no-op."""
    done: list[bool] = []

    async def once() -> tuple[int, str, str]:
        res = await run_once()
        if res[0] == 0:
            done.append(True)
            await settle()
        return res

    async def ensure_settled() -> None:
        if not done:
            done.append(True)
            await settle()

    return once, ensure_settled


async def _wait_for_pid_exit(pid: Optional[int], budget_sec: float, poll_sec: float) -> None:
    deadline = time.monotonic() + budget_sec
    while time.monotonic() < deadline:
        if pid is None or not pid_alive(pid):
            # Give the OS a beat to release the flock after exit.
            await asyncio.sleep(min(0.5, poll_sec))
            return
        await asyncio.sleep(min(poll_sec, max(0.0, deadline - time.monotonic())))


# ── Durable failure queue ────────────────────────────────────────────────────

def queue_path(archive_root: Path) -> Path:
    return Path(archive_root) / "unmined_queue.jsonl"


def enqueue_failure(archive_root: Path, batch_dir: Path, diag: MineDiagnosis,
                    *, agent: str, wing: str, mode: Optional[str], extract: Optional[str],
                    quarantined: bool = False) -> int:
    """Append an unrecovered failure. Returns the queue depth after the append.
    Idempotent per batch_dir: a re-failure updates the existing entry."""
    qp = queue_path(archive_root)
    existing = load_queue(archive_root)
    entries = [e for e in existing if e.get("batch_dir") != str(batch_dir)]
    failures = 1 + next((e.get("failures", 0) for e in existing
                         if e.get("batch_dir") == str(batch_dir)), 0)
    # A caller may force quarantine for a batch that must never be auto-retried
    # (a pre-flight REFUSAL: retrying it would be refused identically).
    quarantined = quarantined or failures >= QUEUE_MAX_FAILURES
    # First failure: due at the very next sweep (a lock collision usually
    # clears in seconds). From the second on: 10m, 20m, 40m, ... capped.
    backoff = 0 if failures == 1 else min(SWEEP_INTERVAL_SEC * (2 ** (failures - 2)), QUEUE_BACKOFF_CAP_SEC)
    entries.append({
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "batch_dir": str(batch_dir),
        "agent": agent, "wing": wing, "mode": mode, "extract": extract,
        "diag": asdict(diag),
        "failures": failures,
        "next_retry": time.time() + backoff,
        "quarantined": quarantined,
    })
    _write_queue(qp, entries)
    if quarantined:
        log.error(f"unmined QUARANTINE: {Path(batch_dir).name} failed {failures}× "
                  f"({diag.human()}) — no further automatic retries; content is on disk. "
                  f"Inspect: python -m harness.palace_mine_guard <archive_root>")
    elif failures >= 2:
        # Its sweep retry failed too: still on disk, not yet searchable.
        log.warning(f"unmined OVERDUE: {Path(batch_dir).name} failed {failures}× "
                    f"({diag.human()}) — still queued, next retry in {backoff / 60:.0f}m")
    return len(entries)


def release_quarantine(archive_root: Path, batch_dir: Path) -> bool:
    """Manual: reset a quarantined entry so the sweeper tries it again."""
    entries = load_queue(archive_root)
    hit = False
    for e in entries:
        if e.get("batch_dir") == str(batch_dir):
            e["failures"] = 0
            e["quarantined"] = False
            e["next_retry"] = 0
            hit = True
    if hit:
        _write_queue(queue_path(archive_root), entries)
    return hit


def load_queue(archive_root: Path) -> list[dict]:
    qp = queue_path(archive_root)
    if not qp.exists():
        return []
    out: list[dict] = []
    for line in qp.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out


def dequeue(archive_root: Path, batch_dir: Path) -> None:
    qp = queue_path(archive_root)
    entries = [e for e in load_queue(archive_root) if e.get("batch_dir") != str(batch_dir)]
    _write_queue(qp, entries)


def _write_queue(qp: Path, entries: list[dict]) -> None:
    qp.parent.mkdir(parents=True, exist_ok=True)
    tmp = qp.with_suffix(".jsonl.tmp")
    tmp.write_text("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in entries), encoding="utf-8")
    os.replace(tmp, qp)


# ── Sweeper ──────────────────────────────────────────────────────────────────

# MineFn re-mines a queued entry: (batch_dir, agent, wing, mode, extract) -> ok.
MineFn = Callable[[Path, str, str, Optional[str], Optional[str]], Awaitable[bool]]


async def sweep_unmined(archive_root: Path, mine: MineFn, *, batch: int = SWEEP_BATCH) -> dict:
    """Re-mine queued failures (oldest first). Entries whose directory vanished
    are dropped. Returns a summary dict; never raises."""
    entries = load_queue(archive_root)
    summary = {"queued": len(entries), "recovered": 0, "dropped": 0,
               "still_failing": 0, "quarantined": 0, "waiting": 0}
    now = time.time()
    tried = 0
    for e in entries:
        if tried >= batch:
            break
        bd = Path(e.get("batch_dir", ""))
        if not bd.exists():
            dequeue(archive_root, bd)
            summary["dropped"] += 1
            # Loud: the folder was deleted before it was filed, so this drawer
            # never reached the palace. Silent until 2026-12-22.
            log.warning(f"unmined DROPPED: {bd.name} — its folder no longer exists, "
                        f"so it was never filed (queued {e.get('ts')}, agent {e.get('agent')})")
            continue
        if e.get("quarantined"):
            summary["quarantined"] += 1
            continue
        if float(e.get("next_retry", 0) or 0) > now:
            summary["waiting"] += 1
            continue
        tried += 1
        try:
            ok = await mine(bd, e.get("agent") or "agent-add", e.get("wing") or "",
                            e.get("mode"), e.get("extract"))
        except Exception as ex:
            log.warning(f"sweep: re-mine raised for {bd}: {ex}")
            ok = False
        if ok:
            dequeue(archive_root, bd)
            summary["recovered"] += 1
            log.info(f"sweep: recovered unmined batch {bd.name}")
        else:
            summary["still_failing"] += 1
    return summary


def start_sweeper(archive_root: Path, mine: MineFn, *, interval_sec: int = SWEEP_INTERVAL_SEC) -> asyncio.Task:
    """Spawn the background sweep loop. Silent: logs only, no model calls."""
    async def _loop():
        try:
            await asyncio.sleep(60)  # let boot settle before the first sweep
            while True:
                try:
                    if load_queue(archive_root):
                        s = await sweep_unmined(archive_root, mine)
                        log.info(f"unmined sweep: {s}")
                except Exception as e:
                    log.warning(f"unmined sweep error: {e}")
                await asyncio.sleep(interval_sec)
        except asyncio.CancelledError:
            pass
    return asyncio.ensure_future(_loop())


# ── Doctor (manual diagnosis: `python -m harness.palace_mine_guard <archive_root> [palace_path]`) ──

def doctor(archive_root: Path, palace_path: Optional[str] = None) -> str:
    lines = ["palace mine doctor"]
    if palace_path:
        lock = Path(palace_path) / ".mempalace.lock"
        holder = None
        for cand in (lock, Path(palace_path) / "palace.lock"):
            if cand.exists():
                try:
                    holder = cand.read_text(encoding="utf-8", errors="replace").strip()[:200]
                except Exception:
                    holder = "(unreadable)"
                lines.append(f"lock file: {cand} → {holder or '(empty)'}")
                break
        else:
            lines.append("lock file: none present")
    # Live miners, from /proc.
    live = []
    for p in Path("/proc").glob("[0-9]*"):
        try:
            cmd = (p / "cmdline").read_bytes().replace(b"\x00", b" ").decode(errors="replace")
        except Exception:
            continue
        if "mempalace" in cmd and " mine " in cmd:
            live.append(f"  PID {p.name}: {_short(cmd, 140)}")
    lines.append(f"live miners: {len(live)}")
    lines.extend(live)
    q = load_queue(Path(archive_root))
    lines.append(f"unmined queue: {len(q)} entr{'y' if len(q) == 1 else 'ies'} at {queue_path(Path(archive_root))}")
    for e in q[:20]:
        d = e.get("diag", {})
        if e.get("quarantined"):
            state = "QUARANTINED (manual: release_quarantine)"
        else:
            wait = float(e.get("next_retry", 0) or 0) - time.time()
            state = f"retry in {wait / 60:.0f}m" if wait > 0 else "due"
        lines.append(f"  {e.get('ts')}  {Path(e.get('batch_dir', '')).name}  "
                     f"kind={d.get('kind')} failures={e.get('failures', 1)}  {state}")
        if d.get("detail") and d.get("kind") in ("timeout", "error", "oversize"):
            lines.append(f"      → {_short(d.get('detail'), 160)}")
    return "\n".join(lines)


if __name__ == "__main__":  # pragma: no cover
    import sys
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(".")
    print(doctor(root, sys.argv[2] if len(sys.argv) > 2 else None))
