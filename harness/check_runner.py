"""Run a scar check's ``{python} ...`` line inside the frozen body.

A packaged body (AppImage, .app, .exe) has no Python interpreter beside it:
``sys.executable`` is the body itself, and handed ``-I check.py`` it boots a
second body, which exits 0. So ``scar_predicates`` runs a ``{python}`` check
through the Shell's ``--run-mcp <mind_root> <this file>`` script mode instead.
That mode passes no arguments, so the check's own argv (everything after
``{python}``) arrives as JSON in ``AEDELGARD_CHECK_ARGV``.

Before it runs anything, this file deletes the path in ``AEDELGARD_CHECK_PROOF``.
If that file is still there afterwards, this file never ran, and the caller
must not read the exit code as a pass.

Understood: interpreter flags (ignored), ``-c CODE [args]``, ``-m MODULE
[args]`` and ``SCRIPT [args]``. Anything else exits 2.
"""

from __future__ import annotations

import json
import os
import runpy
import sys

ARGV_ENV = "AEDELGARD_CHECK_ARGV"
PROOF_ENV = "AEDELGARD_CHECK_PROOF"
_FLAGS_WITH_VALUE = {"-W", "-X"}


def _reopen_std_streams() -> None:
    """A windowed exe starts with None streams even when given pipes."""
    for fd, name, mode in ((0, "stdin", "r"), (1, "stdout", "w"), (2, "stderr", "w")):
        if getattr(sys, name) is None:
            try:
                setattr(sys, name, os.fdopen(fd, mode, closefd=False))
            except OSError:
                pass


def main() -> int:
    proof = os.environ.pop(PROOF_ENV, "")
    if proof:
        try:
            os.unlink(proof)
        except OSError:
            return 2  # cannot prove the check ran, so do not run it
    _reopen_std_streams()
    try:
        argv = json.loads(os.environ.pop(ARGV_ENV, ""))
    except ValueError:
        argv = None
    if not isinstance(argv, list) or not all(isinstance(a, str) for a in argv):
        print("check_runner: no check argv", file=sys.stderr)
        return 2

    i = 0
    while i < len(argv) and argv[i].startswith("-") and argv[i] not in ("-c", "-m", "-"):
        i += 2 if argv[i] in _FLAGS_WITH_VALUE else 1
    if i >= len(argv) or argv[i] == "-" or (argv[i] in ("-c", "-m") and i + 1 >= len(argv)):
        print("check_runner: unsupported check line", file=sys.stderr)
        return 2

    head = argv[i]
    if head == "-c":
        sys.argv = ["-c", *argv[i + 2:]]
        exec(compile(argv[i + 1], "<string>", "exec"), {"__name__": "__main__"})
    elif head == "-m":
        sys.argv = [argv[i + 1], *argv[i + 2:]]
        runpy.run_module(argv[i + 1], run_name="__main__", alter_sys=True)
    else:
        sys.argv = [head, *argv[i + 1:]]
        runpy.run_path(head, run_name="__main__")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
