"""Bounded, durable review outcomes; delivery is not task completion.

Outcomes are agent attestations, not independent proof of their evidence.
The record preserves unresolved work for inspection instead of losing it.
"""
import hashlib
import json
import logging
import os
import re
from pathlib import Path

log = logging.getLogger(__name__)

# Failures where the brain was never reached, or answered only "not now": the
# call produced nothing, so a drone review attempt is refunded, not burned.
# Matched by class name so neither provider SDK has to be importable here.
_UNREACHABLE_NAMES = frozenset({
    "ConnectError", "ConnectTimeout", "ReadTimeout", "WriteTimeout", "PoolTimeout",
    "TimeoutException", "RemoteProtocolError", "APIConnectionError",
    "APITimeoutError", "InternalServerError", "OverloadedError", "RateLimitError",
})


def brain_unreachable(exc) -> bool:
    """True when ``exc`` means the brain could not be reached or would not
    answer: a transport failure, HTTP 429, or any 5xx (529 overload included).
    A 4xx the brain DID answer with, or any other exception, is False, so a
    genuinely broken review still burns its attempts (the crash-loop guard)."""
    if any(t.__name__ in _UNREACHABLE_NAMES for t in type(exc).__mro__):
        return True
    code = getattr(exc, "status_code", None)
    return isinstance(code, int) and (code == 429 or 500 <= code <= 599)

CONTRACT = '''
Resume the originating user assignment, not merely the worker notification.
Recover its scope from the journal if needed. Review the artifact and continue
all already-authorized checks/actions. Do not expand authority or deploy without
existing user authorization. Do not stop at a progress report when the next check
can run now. If blocked, name the actual missing permission/input/resource.
End with exactly one JSON trailer (not a code fence):
<task_outcome>{"state":"completed","evidence":"verified artifact and checks"}</task_outcome>
or state blocked with a nonempty reason, or state delegated with a concrete job_id.
Completed means the originating assignment is fulfilled, not just tests passing.
When your report ends by asking the user for a decision or a word, add an optional
"awaiting_user" string naming what is needed, e.g.
<task_outcome>{"state":"completed","evidence":"verified artifact and checks","awaiting_user":"the word Release"}</task_outcome>
This is an attestation, never a substitute for checking the artifact.
'''
TRAILER = re.compile(r'<task_outcome>(.*?)</task_outcome>\s*$', re.S)


def parse_outcome(text):
    match = TRAILER.search(text or '')
    if not match:
        return None, text or ''
    clean = text[:match.start()].rstrip()
    try:
        value = json.loads(match.group(1))
        key = {'completed': 'evidence', 'blocked': 'reason', 'delegated': 'job_id'}.get(value.get('state'))
        if key and isinstance(value.get(key), str) and value[key].strip():
            return value, clean
    except (ValueError, AttributeError, TypeError):
        pass
    return None, clean


async def review(prompt, respond, root, on_outcome=None, refund=None):
    """At most three attempts, across retries/restarts; record before each call.

    ``on_outcome`` (optional) is told the parsed outcome right after it is saved
    and before ``review`` returns, so a caller can settle the job phase before any
    delivery happens. It is also told ``{"state": "needs_attention"}`` once when
    the retries are exhausted. A raising ``on_outcome`` never escapes and never
    changes the returned text.

    ``refund`` (optional) is a predicate called with an exception raised by
    ``respond``. When it returns truthy the attempt is not counted — the call
    produced nothing — so the state stays ``pending`` for a later retry instead
    of being mislabelled after three failed attempts. The error is still saved as
    ``last_error``. A predicate that itself raises is treated as no refund, and
    any other failure burns the attempt as before (a crash-loop guard).
    """
    directory = Path(root) / 'reviews'
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / (hashlib.sha256(prompt.encode()).hexdigest() + '.json')
    state = {'state': 'pending', 'attempts': 0, 'prompt': prompt, 'response': ''}
    if path.exists():
        state = json.loads(path.read_text(encoding='utf-8'))

    def save():
        tmp = path.with_suffix('.tmp')
        tmp.write_text(json.dumps(state, ensure_ascii=False), encoding='utf-8')
        os.replace(tmp, path)

    def report(outcome):
        if on_outcome is None:
            return
        try:
            on_outcome(outcome)
        except Exception:
            log.debug("review on_outcome failed", exc_info=True)

    if state['state'] != 'pending':
        saved = state.get('outcome')
        if saved is not None:
            report(saved)
        return state['response']
    while state['attempts'] < 3:
        state['attempts'] += 1
        save()
        continuation = '' if state['attempts'] == 1 else (
            '\nYour previous reply was not delivered. The user has not seen it.\n'
            'Continue the unresolved assignment: write the full report again, '
            'including the JSON trailer.\n'
            'Previous response:\n' + state['response'])
        try:
            response = await respond(prompt + CONTRACT + continuation)
        except Exception as e:
            state['last_error'] = str(e)[:500]
            refunded = False
            if callable(refund):
                try:
                    refunded = bool(refund(e))
                except Exception:
                    refunded = False
            if refunded:
                state['attempts'] -= 1
            save()
            raise
        if response is None:
            return None
        outcome, clean = parse_outcome(response)
        state['response'] = clean
        if outcome:
            state.update(state=outcome['state'], outcome=outcome)
            if not clean:
                state['response'] = 'Task ' + outcome['state'] + ': ' + next(v for k, v in outcome.items() if k != 'state')
            save()
            report(outcome)
            return state['response']
        save()
    state['state'] = 'needs_attention'
    state['outcome'] = {'state': 'needs_attention'}
    state['response'] = 'Assignment needs attention: no valid completion, blocker, or delegated-job outcome after three review attempts. Work is preserved, not marked completed.\n\n' + state['response']
    save()
    report({'state': 'needs_attention'})
    return state['response']
