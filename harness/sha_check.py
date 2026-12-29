"""A commit id that names nothing must not enter a lasting record (scar S007).

A scar predicate's check: it reads the gated command on stdin and exits 1 when
the command carries a full 40-character commit id that exists neither in the
repository it runs in nor in those given as arguments. A row for it in
config/scar_predicates.json::

    {"scar_id": "S007", "name": "commit ids are real",
     "command_regex": "\\bgit\\s+(commit|tag)\\b|\\bgh\\s+pr\\s+(create|merge|edit|comment)\\b",
     "pass_command": true,
     "check_cmd": ["{python}", "-I", "{harness}/sha_check.py", "/path/to/cited/repo"]}

It sees only the command's own text: not a message file, not an editor, and not
a short id. A repository it cannot read proves nothing, so then it passes.
Standard library only; no network.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys

_FULL_ID = re.compile(r"(?<!\w)[0-9a-f]{40}(?!\w)", re.IGNORECASE)
_NULL_ID = "0" * 40  # git's own way to write "no commit"


def missing_ids(ids: list[str], repo: str) -> set[str] | None:
    """The ids `repo` does not hold, or None when it cannot be asked."""
    try:
        done = subprocess.run(
            ["git", "-C", repo, "cat-file", "--batch-check"],
            input="\n".join(ids) + "\n", capture_output=True, text=True, timeout=5,
            env={**os.environ, "GIT_NO_LAZY_FETCH": "1"})
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode != 0:
        return None
    return {line.split()[0] for line in done.stdout.splitlines() if line.endswith(" missing")}


def main(repos: list[str]) -> int:
    command = sys.stdin.buffer.read().decode("utf-8", errors="replace")
    ids = sorted({i.lower() for i in _FULL_ID.findall(command)} - {_NULL_ID})
    asked = False
    for repo in [".", *repos]:
        if not ids:
            return 0
        missing = missing_ids(ids, repo)
        if missing is None:
            if repo == ".":
                continue  # run outside a repository: the cited ones can still be asked
            return 0
        asked = True
        ids = [i for i in ids if i in missing]
    if not ids or not asked:
        return 0
    print("no commit " + ", ".join(i[:12] + "..." for i in ids) + " in the repositories checked. "
          "Insert the output of git rev-parse, never a typed id; if it is real, git fetch first.",
          file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
