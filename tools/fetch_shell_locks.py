#!/usr/bin/env python3
"""Turn a release's shell-lock assets into packaging/shell_locks/<platform>.txt.

The mac and linux build lanes publish `pip freeze --all` of their build env as
release assets (shell-lock-<platform>-<arch>.txt). That env IS what the frozen
shell bundles. packaging/release.py reads the committed lock to decide whether
a requirements.txt change would make a platform's shell bundle anything
different (requirements_platforms).

A platform built for several arches gets ONE lock. A package is written only if
EVERY arch bundled it at the SAME version. Anything the arches disagree on is
left out, and an absent package is judged conservatively by the gate (any
change to it fires the lane). The lock never claims more than every shell
carries.

    python tools/fetch_shell_locks.py v0.26.8            # fetch + write
    python tools/fetch_shell_locks.py v0.26.8 --dir D    # merge local files
"""
import argparse
import re
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
LOCK_DIR = REPO_ROOT / "packaging" / "shell_locks"
ASSET = re.compile(r"^shell-lock-(?P<plat>windows|mac|linux)-(?P<arch>[\w.-]+)\.txt$")


def parse_freeze(text: str) -> dict:
    out = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "==" not in line:
            continue  # editable installs, URLs, comments: nothing a lock can vouch for
        name, ver = line.split("==", 1)
        out[re.sub(r"[-_.]+", "-", name.split("[")[0].strip()).lower()] = ver.strip()
    return out


def merge(per_arch: dict) -> tuple[dict, list]:
    """{arch: {name: ver}} -> (agreed {name: ver}, [names left out])."""
    arches = list(per_arch.values())
    if not arches:
        return {}, []
    names = set().union(*arches)
    agreed, dropped = {}, []
    for n in sorted(names):
        vers = {a.get(n) for a in arches}
        if len(vers) == 1 and None not in vers:
            agreed[n] = vers.pop()
        else:
            dropped.append(n)
    return agreed, dropped


def render(plat: str, tag: str, arches: list, agreed: dict, dropped: list) -> str:
    head = [
        f"# What the RELEASED {plat} shell bundles. Read by packaging/release.py",
        "# (requirements_platforms). Written by tools/fetch_shell_locks.py from the",
        f"# build env freeze of {tag} ({', '.join(sorted(arches))}). Do not hand-edit:",
        "# re-run the tool after the next shell release.",
    ]
    if dropped:
        head.append(f"# Left out (arches disagree or not on every arch): {', '.join(dropped)}")
    return "\n".join(head + [f"{n}=={v}" for n, v in agreed.items()]) + "\n"


def collect(src: Path) -> dict:
    found = {}
    for f in sorted(src.iterdir()):
        m = ASSET.match(f.name)
        if m:
            found.setdefault(m["plat"], {})[m["arch"]] = parse_freeze(f.read_text(encoding="utf-8"))
    return found


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("tag")
    ap.add_argument("--dir", help="merge shell-lock-*.txt already on disk instead of fetching")
    ap.add_argument("--out", default=str(LOCK_DIR))
    args = ap.parse_args(argv)
    if args.dir:
        found = collect(Path(args.dir))
    else:
        with tempfile.TemporaryDirectory() as tmp:
            r = subprocess.run(["gh", "release", "download", args.tag, "--pattern",
                                "shell-lock-*.txt", "--dir", tmp], capture_output=True, text=True)
            if r.returncode != 0:
                print(f"no shell-lock assets on {args.tag}: {r.stderr.strip()[:200]}", file=sys.stderr)
                return 1
            found = collect(Path(tmp))
    if not found:
        print(f"no shell-lock assets found for {args.tag}", file=sys.stderr)
        return 1
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    for plat, per_arch in found.items():
        agreed, dropped = merge(per_arch)
        (out / f"{plat}.txt").write_text(render(plat, args.tag, list(per_arch), agreed, dropped),
                                         encoding="utf-8")
        print(f"{plat}: {len(agreed)} packages from {sorted(per_arch)}"
              + (f", {len(dropped)} left out" if dropped else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
