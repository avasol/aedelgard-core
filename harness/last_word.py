"""THE LAST WORD — record the moment the body is stopped by a signal.

On SIGTERM/SIGINT the body writes one daily-log line (unless a one-shot wake is
already armed, in which case the wake carries the context) and closes the palace
collection cleanly. It never arms a wake or touches scheduler state.
"""
import logging
import os
import signal
from datetime import datetime

log = logging.getLogger("aedelgard.last_word")


def _close_chroma():
    """Close the palace drawers collection if one is open. Never raises."""
    try:
        import harness.palace as palace

        col = palace._drawers_collection()
        if col is not None and hasattr(col, "close"):
            col.close()
    except Exception as e:
        log.warning(f"last word: could not close palace collection ({e})")


def compose_last_word(signame, now):
    """Generic wording for the final daily-log line. No product/operator names."""
    return (
        f"LAST WORD ({signame}): the body was stopped without an armed wake at "
        f"{now:%H:%M:%S}. Verbatim context survives in "
        f"memory/journal/{now:%Y-%m-%d}.jsonl; recent intent is in this daily "
        f"log above."
    )


def on_termination(signame, agent, scheduler, now):
    """Record the last word and close the palace. Returns True if a line was written."""
    try:
        if getattr(scheduler, "pending_wake", None):
            log.info(f"last word: {signame} with an armed wake — nothing to persist")
            return False
        agent.memory.append_daily_log(compose_last_word(signame, now))
        return True
    except Exception as e:
        log.warning(f"last word: could not persist final line ({e})")
        return False
    finally:
        try:
            from harness import ext_runtime
            ext_runtime.current().fire_sync("on_termination", timeout=2.0)
        except Exception as e:
            log.warning(f"last word: extension on_termination hook failed ({e})")
        _close_chroma()


def install(agent, scheduler):
    """Install SIGINT/SIGTERM handlers that record the last word, then die."""
    fired = {}

    def _handler(signum, frame):
        if not fired.get(signum):
            fired[signum] = True
            try:
                on_termination(signal.Signals(signum).name, agent, scheduler, datetime.now())
            except Exception as e:
                log.warning(f"last word: handler failed ({e})")
        if signum == signal.SIGINT:
            raise KeyboardInterrupt
        signal.signal(signum, signal.SIG_DFL)
        os.kill(os.getpid(), signum)

    for name in ("SIGINT", "SIGTERM"):
        sig = getattr(signal, name, None)
        if sig is None:
            continue
        try:
            signal.signal(sig, _handler)
        except ValueError:
            # Not on the main thread — signals can only be installed there.
            log.warning(f"last word: cannot install {name} handler off the main thread")
    log.info("last word: installed SIGINT/SIGTERM handlers")
