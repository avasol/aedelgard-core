#!/usr/bin/env python3
"""Bundle the Aedelgard Mind into a zip for S3 upload.

The Mind contains everything that changes on feature cuts but does NOT need
code-signing: harness, tower, config defaults, body_launch.py, main.py.
The Shell (shell.py + Python runtime + native compiled deps) is what gets
signed and rarely changes.

Output: mind-<version>.zip   (all files at zip root, importable directly)
        manifest.json         (version, sha256, url)

Usage (from repo root):
    python tools/bundle_mind.py --version v0.25.4 --out dist/

The EC2 build driver (ec2_build_sign.ps1) calls this automatically after a
successful PyInstaller build, uploading the result to s3://aedelgard-minds/.
"""

import argparse
import hashlib
import json
import os
import shutil
import sys
import zipfile
from pathlib import Path

# Files / directories to include in the Mind bundle.
# Paths are relative to the repo root. Tuples are (src, dest_in_zip).
MIND_SOURCES = [
    # Harness — the agent brain
    ("harness",                         "harness"),
    ("discord_bot",                     "discord_bot"),
    # Tower — Flask UI
    ("tower",                           "tower"),
    ("extensions_builtin",              "extensions_builtin"),
    # Default config (SOUL.md, MEMORY.md, TOOLS.md, …)
    ("config",                          "config"),
    # Harness entry point
    ("main.py",                         "main.py"),
    # Launcher logic (currently in packaging/common — flattened to zip root)
    ("packaging/common/body_launch.py", "body_launch.py"),
    ("packaging/common/identity_sync.py", "identity_sync.py"),
    ("packaging/common/fetch_model.py", "fetch_model.py"),
]

# Optional: include if present
MIND_OPTIONAL = [
    ("packaging/common/whatsnew.json", "whatsnew.json"),
    ("packaging/common/whatsnew.json", "packaging/common/whatsnew.json"),
]

# Always exclude these patterns from any directory walk
EXCLUDE_PATTERNS = {
    "__pycache__", ".pyc", ".pyo", ".DS_Store",
    ".git", "*.egg-info",
}


def _should_exclude(path: Path) -> bool:
    for part in path.parts:
        if part in EXCLUDE_PATTERNS or part.startswith("."):
            return True
    for pat in EXCLUDE_PATTERNS:
        if pat.startswith("*") and path.name.endswith(pat[1:]):
            return True
    return False


def build_mind_zip(repo_root: Path, version: str, out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    zip_path = out_dir / f"mind-{version}.zip"

    added = 0
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for src_rel, dest in MIND_SOURCES + MIND_OPTIONAL:
            src = repo_root / src_rel
            if not src.exists():
                if (src_rel, dest) in MIND_OPTIONAL:
                    continue
                raise FileNotFoundError(f"Mind source not found: {src}")
            if src.is_file():
                zf.write(src, dest)
                added += 1
            elif src.is_dir():
                for f in src.rglob("*"):
                    if f.is_file() and not _should_exclude(f.relative_to(src)):
                        arc = Path(dest) / f.relative_to(src)
                        zf.write(f, str(arc))
                        added += 1

    sha256 = hashlib.sha256(zip_path.read_bytes()).hexdigest()
    size_kb = zip_path.stat().st_size // 1024
    print(f"Mind bundle: {zip_path.name}  {size_kb} KB  {added} files  sha256={sha256[:16]}…")
    return zip_path, sha256


def write_manifest(version: str, sha256: str, zip_path: Path,
                   out_dir: Path, base_url: str) -> Path:
    manifest = {
        "version": version,
        "sha256": sha256,
        "url": f"{base_url.rstrip('/')}/mind-{version}.zip",
    }
    mpath = out_dir / "manifest.json"
    mpath.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"Manifest:    {mpath}")
    return mpath


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--version", required=True, help="Version tag, e.g. v0.25.4")
    parser.add_argument("--out", default="dist", help="Output directory (default: dist/)")
    parser.add_argument("--base-url",
                        default="https://aedelgard-minds.s3.eu-north-1.amazonaws.com",
                        help="Base URL where mind zips are hosted")
    parser.add_argument("--repo", default=None,
                        help="Repo root (default: parent of tools/)")
    args = parser.parse_args()

    repo_root = Path(args.repo) if args.repo else Path(__file__).resolve().parents[1]
    out_dir = Path(args.out)

    zip_path, sha256 = build_mind_zip(repo_root, args.version, out_dir)
    write_manifest(args.version, sha256, zip_path, out_dir, args.base_url)
    print("Done.")


if __name__ == "__main__":
    main()
