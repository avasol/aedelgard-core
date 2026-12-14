"""Upgrade test: open a COPY of a palace with a newer upstream mempalace.

The maintainer's "Upgrade test" option in Tower (harness/upstream_watch.py)
points here. It never touches the real palace and never changes this body:

  1. copies the palace (and the knowledge graph beside it) twice into a
     scratch folder,
  2. opens copy A with the mempalace this interpreter has, and counts drawers
     and runs one search,
  3. makes a fresh venv with ``mempalace==<version>`` and does the same on
     copy B (which the newer library may upgrade in place),
  4. prints both results and PASS/FAIL: FAIL if the newer library cannot open
     the copy, finds fewer drawers, or the search returns nothing it used to.

    python scripts/mempalace_upgrade_test.py --version 3.12.0 --palace <data root>/palace

Scratch is kept with --keep (to inspect it), otherwise deleted.
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
import venv
from pathlib import Path

PROBE = r"""
import json, sys
import mempalace
from mempalace.palace import get_collection
from mempalace.searcher import search_memories
palace, query = sys.argv[1], sys.argv[2]
out = {"library": mempalace.__version__}
try:
    out["drawers"] = get_collection(palace, create=False).count()
    hits = search_memories(query, palace, n_results=5)
    out["hits"] = len(hits.get("results") or [])
except Exception as e:
    out["error"] = f"{type(e).__name__}: {e}"
print(json.dumps(out))
"""


def _copy(palace: Path, dest: Path) -> Path:
    shutil.copytree(palace, dest / "palace", symlinks=False)
    kg = palace.parent / "knowledge_graph.sqlite3"
    if kg.is_file():
        shutil.copy2(kg, dest / kg.name)
    return dest / "palace"


def _probe(python: str, palace: Path, query: str, timeout: int) -> dict:
    r = subprocess.run([python, "-c", PROBE, str(palace), query],
                       capture_output=True, text=True, timeout=timeout)
    try:
        return json.loads(r.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError):
        return {"error": (r.stderr or r.stdout).strip()[-800:]}


def verdict(old: dict, new: dict) -> tuple[bool, str]:
    if "error" in new:
        return False, f"newer library could not open the copy: {new['error']}"
    if "error" in old:
        return True, "current library could not open its copy; newer one did (check by hand)"
    if new["drawers"] < old["drawers"]:
        return False, f"drawers dropped {old['drawers']} -> {new['drawers']}"
    if old.get("hits") and not new.get("hits"):
        return False, "search found nothing that the current library found"
    return True, f"drawers {old['drawers']} -> {new['drawers']}, hits {old.get('hits')} -> {new.get('hits')}"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--version", required=True, help="upstream mempalace version to test, e.g. 3.12.0")
    ap.add_argument("--palace", required=True, type=Path, help="the palace folder (it is only copied)")
    ap.add_argument("--query", default="name", help="one search to compare")
    ap.add_argument("--keep", action="store_true", help="keep the scratch folder")
    ap.add_argument("--timeout", type=int, default=3600)
    a = ap.parse_args(argv)
    if not (a.palace / "chroma.sqlite3").is_file():
        print(f"no palace at {a.palace}", file=sys.stderr)
        return 2
    scratch = Path(tempfile.mkdtemp(prefix="mempalace-upgrade-test-"))
    try:
        a_dir, b_dir, env_dir = scratch / "a", scratch / "b", scratch / "venv"
        a_dir.mkdir()
        b_dir.mkdir()
        old = _probe(sys.executable, _copy(a.palace, a_dir), a.query, a.timeout)
        new_palace = _copy(a.palace, b_dir)
        venv.create(env_dir, with_pip=True)
        py = str(env_dir / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python"))
        subprocess.run([py, "-m", "pip", "install", "-q", f"mempalace=={a.version}"],
                       check=True, timeout=a.timeout)
        new = _probe(py, new_palace, a.query, a.timeout)
        ok, why = verdict(old, new)
        print(json.dumps({"current": old, "upstream": new, "pass": ok, "why": why}, indent=1))
        print(("PASS: " if ok else "FAIL: ") + why)
        return 0 if ok else 1
    finally:
        if a.keep:
            print(f"scratch kept at {scratch}")
        else:
            shutil.rmtree(scratch, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
