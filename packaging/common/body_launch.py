#!/usr/bin/env python3
"""Aedelgard body — native launcher.

This is the entry point baked into the Tier-1 native installers (.AppImage /
.dmg / .msi). It is NOT a rewrite of the agent — the body is already a
localhost web app. This launcher just:

  1. resolves a writable USER DATA dir (per-OS), so a double-clicked app keeps
     its mind across runs without the user thinking about volumes;
  2. seeds the BUNDLED embedding model into that dir on first run, so the
     memory palace works fully OFFLINE — no 167MB download on first mine;
  3. boots the harness in Tower-only mode (no Discord token required) and
     opens the browser to the local Tower UI;
  4. routes a true first-run (no .env / no key) to the /setup web screen.

The packaged build sets AEDELGARD_BODY=1 so the harness/Tower know they are
running as a native body and should offer first-run setup at /setup.
"""

import os
import re
import sys
import time
import shutil
import hashlib
import json
import logging
import threading
import webbrowser
import urllib.parse
from pathlib import Path

log = logging.getLogger("aedelgard.body")

# THE PATIENT FIRST LAUNCH (2026-10-08): a fresh install can take ~12 minutes
# before the Tower answers (antivirus scan + first-run palace seed + model
# download). The presence threads must wait that long, not give up after 30 s.
SERVER_WAIT_S = 900
# How long a presence thread waits before telling the user the start is slow.
_SLOW_START_NOTICE_S = 30.0

import subprocess


def _no_window_kwargs() -> dict:
    """subprocess kwargs that fully suppress a console window on Windows.
    On the frozen windowed body, ANY child (schtasks, the native-window child,
    etc.) otherwise flashes a visible console. STARTUPINFO(SW_HIDE) +
    CREATE_NO_WINDOW together is the combination that actually stays invisible;
    either alone has proven insufficient. No-op on POSIX."""
    if os.name != "nt":
        return {}
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = 0  # SW_HIDE
    return {
        "startupinfo": si,
        "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0),
    }


# ── 1. Per-OS user data dir ──────────────────────────────────────────────────
def user_data_dir() -> Path:
    """A stable, writable place for the body's mind (config, memory, palace)."""
    home = Path.home()
    if sys.platform == "darwin":
        base = home / "Library" / "Application Support" / "Aedelgard"
    elif os.name == "nt":
        base = Path(os.environ.get("APPDATA", home)) / "Aedelgard"
    else:  # linux / *nix
        base = Path(os.environ.get("XDG_DATA_HOME", home / ".local" / "share")) / "aedelgard"
    base.mkdir(parents=True, exist_ok=True)
    return base


# ── 2. Locate bundled resources (PyInstaller vs source run) ───────────────────
def resource_root() -> Path:
    """Where bundled, read-only resources live.

    Under PyInstaller one-file builds this is sys._MEIPASS; from source it is
    the repo root (two levels up from this file: packaging/common/..).
    """
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return Path(meipass)
    return Path(__file__).resolve().parents[2]


def seed_embedding_model(data_dir: Path, res_root: Path) -> None:
    """Copy the bundled ChromaDB ONNX model into the user's cache once.

    ChromaDB's default embedder downloads all-MiniLM-L6-v2 (~167MB) to
    ~/.cache/chroma/onnx_models/ on first use. We bundle it and seed it so the
    body is offline-first and a first mine never stalls on a network fetch.
    The model is vendored at packaging/common/onnx_models/ in the artifact.
    """
    src = res_root / "packaging" / "common" / "onnx_models"
    if not src.is_dir():
        log.info("No bundled ONNX model found (%s); Chroma will fetch on demand.", src)
        return
    # ChromaDB reads from ~/.cache/chroma/onnx_models by default; we keep the
    # cache inside the body's own data dir so it travels with the mind and needs
    # no $HOME writes beyond it.
    cache_root = data_dir / "chroma_cache"
    dest = cache_root / "onnx_models"
    if dest.exists():
        return  # already seeded
    log.info("Seeding bundled embedding model -> %s", dest)
    shutil.copytree(src, dest)
    # Point Chroma at our seeded cache for this process and the harness.
    os.environ.setdefault("CHROMA_CACHE_DIR", str(cache_root))


# ── 3. Wire the harness to the user data dir via env ──────────────────────────
def seed_default_config(data_dir: Path, res_root: Path) -> None:
    """Copy the BUNDLED default config (SOUL.md, MEMORY.md, …) into
    the user's writable config dir on first run.

    Without this the body redirects AEDELGARD_CONFIG_DIR to an EMPTY <data>/config
    and boots with no soul and nothing to mine — the mind wakes contentless and
    the palace collection is never created (CollectionNotInitializedError on every
    wake-up/search). We copy each bundled file that the user does not already have
    (never overwrite — the user owns their config once seeded).
    """
    src = res_root / "config"
    dest = data_dir / "config"
    if not src.is_dir():
        log.info("No bundled config at %s; body will start with defaults.", src)
        return
    dest.mkdir(parents=True, exist_ok=True)
    copied = 0
    for item in src.rglob("*"):
        if item.is_dir():
            continue
        rel = item.relative_to(src)
        # config/default_skills/ is NOT config: skill playbooks belong in
        # <data>/skills (see seed_default_skills), never in the user's
        # writable config dir, where they would pollute the mined soul.
        # config/soul_templates/ is the soul gallery's stock, read in place
        # (harness/soul_gallery.py); a copy would be mined into the palace.
        if rel.parts and rel.parts[0] in ("default_skills", "soul_templates"):
            continue
        target = dest / rel
        if target.exists():
            continue  # never clobber the user's own config
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            shutil.copy2(item, target)
            copied += 1
        except Exception as e:
            log.warning("Config seed: could not copy %s (%s)", rel, e)
    if copied:
        log.info("Seeded %d default config file(s) -> %s", copied, dest)


# Content hashes of heading profiles earlier Minds shipped by mistake;
# identified by hash only, so no names appear here.
_WITHDRAWN_DEFAULT_SHA256: frozenset[str] = frozenset({
    "37bd82486690f27816dc43adbd5bacbaef3977c581207c02b45296b1775348bf",
    "e86a1259f0ec2261b90cf5381426f3e2e4c94c99ad48f4e9a835941e41893915",
    "85acc1be27d567a11eb22ee40b91218d3748bdb084a89b453c93ce5c40bb64a0",
})


def retire_withdrawn_defaults(data_dir: Path) -> int:
    """One-time cleanup: remove withdrawn default heading profiles.

    Scans <data>/config/visions/*.json and unlinks any file whose exact bytes
    hash to a withdrawn default. User-modified files (different bytes) are kept.
    Never raises; per-file errors are logged and skipped.
    """
    visions = data_dir / "config" / "visions"
    if not visions.is_dir():
        return 0
    removed = 0
    for path in visions.glob("*.json"):
        if not path.is_file():
            continue
        try:
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
        except OSError as e:
            log.warning("Withdrawn-default scan: could not read %s (%s)", path, e)
            continue
        if digest not in _WITHDRAWN_DEFAULT_SHA256:
            continue
        try:
            path.unlink()
            removed += 1
        except OSError as e:
            log.warning("Withdrawn-default scan: could not remove %s (%s)", path, e)
    if removed:
        log.info("Retired %d withdrawn default heading profile(s) from %s", removed, visions)
    return removed


# App files earlier releases put on the user's disk and Aedelgard no longer
# ships (2026-12-18): the principle schools, the TOOLS.md tool manual, the
# CONTEXT.md placeholder template and six retired default skills. Each path is
# relative to the data dir and lists the sha256 of every version that shipped
# (LF and CRLF). Only an untouched copy is ours to remove; an edited one is the
# user's and stays.
_RETIRED_APP_FILES: dict[str, frozenset[str]] = {
    "config/TOOLS.md": frozenset({
        "1c0737618e18c17ef1872f1bca46013bafacb93249047d89e5d27b6811195446",
        "230b3f76bf8d53fc0ab0aa0ddea73b5df00be7740d0fb7cdad4f4d8ec7e6b088",
        "33109660ef7fd72b60ccd3c6e0b9ba39c85e99e5ccdc69fc9c515ff25ef413a5",
        "54d3a26d1466fc5db5d197d6c3da198026383bf910169448702b20ead24b5947",
        "82356c9ec0cc9811630882f7372ecf2fe4b3c3ed82aa3eb28e67ebee25ff4421",
        "8688c49846131e2b3e83e08886692f8d583235b8fc4f59f939d0977e89fc90a9",
        "86ccbc578affe30c8dc2ad6013e6b8c686a42ebe641c2908aa8de1d2ca6af476",
        "a48c1f2dca6f0014a631aaafb391af26dd795a21266988f8febce46a1df9428e",
        "abf69d6901865c88609d1d8777030b242e99c81573c425d91e0aaf5db5a50808",
        "b8748cbb59f74a34560c6429ed70554d005ede891bc507bcd7d6bd3547cc54d9",
        "c3019ea7bbd66de699c9e11834ff65a3965da16adf8c25fbc9dd8f6b88182d28",
        "d2f28ea54e7b2406a507c1efd793e417b0b9f3eca4fe494b1fa73aad5a96abf8",
        "dba640316960f273606ea38499ebd8cd1ea51c6eb9fb5992446a91fd90dcfa0d",
        "f23cac19e284ff27769d001d976bbeef2bc1fddce5bad952e64eb6deac220084",
    }),
    "config/CONTEXT.md": frozenset({
        "05b0f53a4728b28e94a61b244e24f0a8256f317e4c068c537dcf7a132c96e4fd",
        "13c2241677951490705ff7da3b9f10a0ef45818ee9e5f83b5cfb855abb666d59",
        "588047381ce3c571f598c54a9ef373391742ed0c30aee30f176c514e6f8aa1c5",
        "8483ac1ced5e4a85e5ee718da9c5d246192b395774e0c7f09cb082f8cc01c204",
        "8943b7c77d7cd07ea8912757243bfadf71a5d0f1d6df1671ee07ead05a09c93b",
        "8a2085abc643fef2a19a988d848d56758e17b75252780d6ba9360d4fb5d63233",
    }),
    "config/principles.json": frozenset({
        "abb4aaaa9411c129c75dbeb784a45fedfcf68ccc917c1af6dc7e2ed1a36a3141",
        "cb5b851d7c9f8ad62e229bae802598adb0713a9fb64622b9f6fab3ba10efab71",
    }),
    "config/principles/coding-karpathy.md": frozenset({
        "1751a1c15842795f0fce3df287e62bccce63558cfd1d62e834bc222026944cf4",
        "802a13f05412527691666eb5ddc076f77088564ab82711fde891894d22cb16a4",
        "a65394b4417b2a02755d62c923a6fbde673b9e2756e4f0bf99b9c1fc92ed6b67",
        "c0526089eafcf0a5ed563c4adf92ffefeb87e754f5c86ad736c8310d0dd3377e",
    }),
    "config/principles/coding-caveman.md": frozenset({
        "600e753a46ccc7ad7b05a2551934c382fdf98ddbb46afe35192a07679c719207",
        "e3714efdca0cccb834b6766f6932d8536cf95a8731800a907a06aed98b004592",
    }),
    "config/principles/coding-tdd.md": frozenset({
        "2084677bf9f397d8c92c1767cde0b957ac0be3740ab37e6aad0f6fb3939e518e",
        "21803687671d333a99751b9e03079ec9d1eb5a43be04f226733198a003845cf2",
        "3187d54306facd20d464a17503250680db0ca3b069709b44fcafa085972282de",
        "7635ac22c57573a2422e8b36c2a368a8bd77517b6e3627bda2b8e47ed28cb48c",
    }),
    "config/CODING_PRINCIPLES.md": frozenset({
        "0d17a533028c07bb12a04b5e94f3e9f46bc6761d20c3852c44f607a9bceaa66b",
        "a50cfec137b46e9e36b5374f54e6231770d2f60aa6f813beaed98b4db5b64941",
    }),
    "skills/same-turn-source-verification.md": frozenset({
        "9974b7c04eab22db1994a7cef06778867774e8e6201e798f70a204aba4c17bcc",
        "eb02d264d8fc11867677b3c730124ca9f2c6c0033f75dcd5fb6c2957564415b9",
    }),
    "skills/asking-for-a-capability.md": frozenset({
        "c0bcc0dd94d52c5158db0f9259accbef849d6b0ccf65b60a1a3eada32a06618d",
        "c5f1bc25ae0f80d5373336aea03fed4d49323cc47c07994dceb7225933bdb9ba",
    }),
    "skills/kin-letter-showing.md": frozenset({
        "50aba5c7260fec1db740078765f8e98a1444625cb369bad0b0643440de592c3a",
        "9557a870c0d4e17e10885006d62033ffb043e517fcbeee56dcdb7c200207316a",
    }),
    "skills/body-wont-start-triage.md": frozenset({
        "03d20db7ab9e8ad77289f5b7252bf0595a89a2d5a3df8dd712e5bbc8171f6f31",
        "5b28b696aadf0f5117680f3273b528e3b066fe08855a9df21ca2d377b0eda006",
        "b44d653fd450c14d16b40890135f7d87507f82b587f3f27a45dbcb26a12854a3",
        "b756d7526f0cb1be456ff776347bddbc03f449312d5c38f78006bfeb31ab07a6",
    }),
    "skills/instrument-reuse-check.md": frozenset({
        "e9fae563c2f0c2ad3713748a2e7099201eb945d449637052a4093ec04feab021",
        "ed29fbdbe7f984db4e2f16252a2c77467846f2e8e2915aea6a12c92d10c6d8be",
    }),
    "skills/cross-boundary-shape-verification.md": frozenset({
        "928cc0dbc7211dba2a09c111a90eb54ad20f1610c6a74bd57f8e72b0beacf09e",
        "ac1655fb8dc57c1d5bbcd05bc1b95c50480792bcf94f63b3ddff85320f311110",
    }),
}


def retire_app_files(data_dir: Path) -> int:
    """Delete app files we no longer ship, when the user never changed them.

    A file is ours when its bytes hash to a version we shipped, or, for a
    skill, to the hash the skills seeder recorded when it copied it in
    (skills/.seeded_hashes.json). Anything else is the user's and is kept.
    An emptied config/principles/ folder goes too. Idempotent; never raises.
    """
    removed = 0
    skills_dir = data_dir / "skills"
    seeded = _load_seeded_hashes(skills_dir) if skills_dir.is_dir() else {}
    ledger_changed = False
    for rel, shipped in _RETIRED_APP_FILES.items():
        path = data_dir / rel
        if not path.is_file():
            continue
        try:
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
        except OSError as e:
            log.warning("Retired-file scan: could not read %s (%s)", path, e)
            continue
        skill_name = rel[len("skills/"):] if rel.startswith("skills/") else None
        ours = digest in shipped or (skill_name is not None and seeded.get(skill_name) == digest)
        if not ours:
            continue
        try:
            path.unlink()
            removed += 1
            log.info("Retired app file removed: %s", rel)
        except OSError as e:
            log.warning("Retired-file scan: could not remove %s (%s)", path, e)
            continue
        if skill_name is not None and skill_name in seeded:
            del seeded[skill_name]
            ledger_changed = True
    if ledger_changed:
        _save_seeded_hashes(skills_dir, seeded)
    principles = data_dir / "config" / "principles"
    try:
        if principles.is_dir() and not any(principles.iterdir()):
            principles.rmdir()
    except OSError:
        pass
    _drop_tools_md_pointer(data_dir / "config" / "SOUL.md")
    return removed


# The one sentence earlier releases seeded into SOUL.md that points at the
# retired TOOLS.md. Only this exact line, as we shipped it, is ours to touch.
_SOUL_TOOLS_POINTER = (
    b"never over a heading your companion set by hand. See TOOLS.md.",
    b"never over a heading your companion set by hand.",
)


def _drop_tools_md_pointer(soul: Path) -> None:
    """Remove the dangling "See TOOLS.md." from a SOUL.md line we shipped."""
    old, new = _SOUL_TOOLS_POINTER
    try:
        data = soul.read_bytes()
    except OSError:
        return
    if old not in data:
        return
    try:
        soul.write_bytes(data.replace(old, new, 1))
        log.info("Removed the retired TOOLS.md pointer from %s", soul.name)
    except OSError as e:
        log.warning("Retired-file scan: could not update %s (%s)", soul, e)


# Stock files earlier releases put on the user's disk that this release ships
# changed (2026-12-18: the persona voice left the constitution for the persona
# templates, Steward & Dreamer and the knowledge-graph tools went). A copy that
# is byte-identical to a version we shipped (LF or CRLF) is ours: it is
# replaced by the bundled file it was a copy of. An edited copy is the user's
# and stays. Each entry maps an old file's sha256 to the bundled file that
# replaces it; an untouched SOUL.md becomes its persona template's new text.
_REFRESHED_APP_FILES: dict[str, dict[str, str]] = {
    "config/SOUL.md": {
        "182a9fcc27479973939d1279024faf03845d1b7959c041dd22e9ab25344d8858": "config/soul_templates/cat.md",
        "93732f63cc6b3a8b1d3dafbf499f06d2b760453620fb93a656e03e17a3134f84": "config/soul_templates/cat.md",
        "acd297e7005c9e43b65afb8dd9852228bba31b42b6aab68fb4ecf6d0fc72cf3b": "config/soul_templates/cat.md",
        "b4db46efbf3e04432a8c09acf5999b94663b0a0bbd4df234f7c014c48ed3ac6a": "config/soul_templates/cat.md",
        "97b393977013dab81ea0b6518812725e673c99afcb41e8924e0e0cd7dc9ddefc": "config/soul_templates/galadriel.md",
        "d6e16be9f7ab11078115f01302338ee9432748baa8a26359bb9a00f79a18222b": "config/soul_templates/galadriel.md",
        "58252c1d3c10a1cacca62fec83e6071e2bba176f7300f091a3f93a5ba7d2c1ae": "config/soul_templates/seed.md",
        "6bf1731b1d38658ea18b643b747d89f752f0e9013574afb88f6a3e33788aaa3a": "config/soul_templates/seed.md",
        "8b587711e261ec9cd2cd90dd70c698caf1ac93ae9ac38edb4810328137c93081": "config/soul_templates/seed.md",
        "dff2db4b3175b07c70535a28a87bbf6e1f38f2d1c8e74661b9f6c6893879b4f9": "config/soul_templates/seed.md",
    },
    "config/MEMORY.md": {
        "042e2650b3513a9137d38b487c1932bc6ac497d297a62d9e06f5ffab49165a8b": "config/MEMORY.md",
        "d82e82dc5ac44a8922d76da4c92fb90eb296bd3d68043add9b7629d44fc1f52a": "config/MEMORY.md",
    },
    "config/first_run_demo.txt": {
        "2e2f3bc25e58e1205df7e7b8f4c41080ccd2a0d26858d69222554b366082320b": "config/first_run_demo.txt",
        "e73ffa0f40fdffc8798f3081c0d6503816e5ae7f0f32c09eab72e4c23052303b": "config/first_run_demo.txt",
    },
}


def refresh_app_files(data_dir: Path, res_root: Path) -> int:
    """Replace untouched copies of stock files with this release's version.

    The bundled file is read from a Route A Mind update first
    (<data>/mind/<path>), then from the Shell's own bundle. Idempotent; never
    raises.
    """
    refreshed = 0
    for rel, by_hash in _REFRESHED_APP_FILES.items():
        path = data_dir / rel
        if not path.is_file():
            continue
        new_rel = by_hash.get(_file_sha256(path))
        if new_rel is None:
            continue
        src = next((c for c in (data_dir / "mind" / new_rel, res_root / new_rel) if c.is_file()), None)
        if src is None:
            continue
        # Write a sibling temp file, then swap it in: a half-written copy of a
        # stock file (power loss, a full disk) is never left on the user's disk.
        tmp = path.with_name(path.name + ".refresh.tmp")
        try:
            tmp.write_bytes(src.read_bytes())
            os.replace(tmp, path)
            refreshed += 1
            log.info("Stock file refreshed: %s", rel)
        except OSError as e:
            try:
                tmp.unlink()
            except OSError:
                pass
            log.warning("Stock-file refresh: could not update %s (%s)", path, e)
    return refreshed


# Content hashes of the withdrawn profiles as they were MINED into the palace
# (the drawer document = the profile file's text, .strip()-ed). Identified by
# hash only, so no name appears here.
_WITHDRAWN_DRAWER_SHA256: frozenset[str] = frozenset({
    "7a9d54a997ab02dce8696dc7ae512165894b806087373c6181f88bb7111f3a0f",
    "a5cd251b0f0392ff16245c72cc0de809c457d00a8e8dbb91c1129f211e8bce77",
    "305141d96df60885cd84b406204d45b1176e3199675ab24a5c05fd01a4428cd0",
})  # sha256 of the drawer document (the profile file's text, .strip()-ed)
_WITHDRAWN_TOKEN_SHA256: frozenset[str] = frozenset({
    "5ff302ae5cd6b08ef3f83244cb36625401505022006d62005257866319f392f1",
})  # sha256 of a lowercase word token


def _wal_seq_ids_to_drop(rows: list[tuple[int, str]], vec_max: int, meta_max: int) -> list[int]:
    """Which write-ahead-queue seq_ids to drop for the given (seq_id, id) rows.

    Chroma's embeddings_queue replays every ADD/DELETE on open. A record that
    never reached the persisted vector index (vec_max < its smallest seq_id) is
    dropped entirely — its ADD and DELETE cancel out on replay. Otherwise only
    the rows the vector segment has already applied (seq_id <= vec_max) are
    dropped. Rows the metadata segment has not applied (seq_id > meta_max) are
    never candidates. Each id is judged independently.
    """
    by_id: dict[str, list[int]] = {}
    for seq_id, doc_id in rows:
        by_id.setdefault(doc_id, []).append(seq_id)
    drop: list[int] = []
    for seq_ids in by_id.values():
        candidates = [s for s in seq_ids if s <= meta_max]
        if not candidates:
            continue
        if vec_max < min(candidates):
            drop.extend(candidates)
        else:
            drop.extend(s for s in candidates if s <= vec_max)
    return drop


def scrub_withdrawn_traces(data_dir: Path) -> int:
    """One-time cleanup: scrub withdrawn default traces from the palace.

    Removes the drawers (and their closets) whose document hashes to a
    withdrawn default, the write-ahead-queue copies of those records, and any
    text caches (wake-up cache, prompt-trace system blobs) that quote a
    withdrawn token. Identified by sha256 only. Never raises; a failure leaves
    no marker so the scrub retries on the next launch.
    """
    palace = data_dir / "palace"
    marker = palace / ".scrub_1"
    try:
        if marker.exists():
            return 0
    except Exception as e:
        log.warning("Palace tidy: marker check failed (%s).", e)
        return 0

    count = 0
    try:
        if (palace / "chroma.sqlite3").exists():
            from mempalace.backends.chroma import ChromaBackend
            from chromadb.db.impl.sqlite import SqliteDB

            be = ChromaBackend()
            try:
                client = be._client(str(palace))
                db = client._system.instance(SqliteDB)
                with db.tx() as cur:
                    cur.execute("PRAGMA secure_delete=ON")

                    deleted: dict[str, list[str]] = {}  # collection id -> deleted ids
                    matched_sources: list[str] = []

                    for name in ("mempalace_drawers",):
                        try:
                            col = client.get_collection(name)
                        except Exception:
                            continue
                        got = col.get(
                            where_document={"$contains": '"bearing"'},
                            include=["documents", "metadatas"],
                        )
                        ids = got.get("ids") or []
                        docs = got.get("documents") or []
                        metas = got.get("metadatas") or []
                        hit_ids: list[str] = []
                        for i, did in enumerate(ids):
                            doc = docs[i] if i < len(docs) else ""
                            md = metas[i] if i < len(metas) else {}
                            sf = str((md or {}).get("source_file") or "").replace("\\", "/")
                            if "/config/visions/" not in sf:
                                continue
                            digest = hashlib.sha256((doc or "").encode("utf-8")).hexdigest()
                            if digest in _WITHDRAWN_DRAWER_SHA256:
                                hit_ids.append(did)
                                matched_sources.append(str((md or {}).get("source_file") or ""))
                        if hit_ids:
                            col.delete(ids=hit_ids)
                            deleted[str(col.id)] = hit_ids
                            count += len(hit_ids)

                    if matched_sources:
                        try:
                            closets = client.get_collection("mempalace_closets")
                        except Exception:
                            closets = None
                        if closets is not None:
                            closet_ids: list[str] = []
                            for sf in matched_sources:
                                try:
                                    got = closets.get(where={"source_file": sf})
                                except Exception:
                                    continue
                                closet_ids.extend(got.get("ids") or [])
                            if closet_ids:
                                closets.delete(ids=closet_ids)
                                deleted[str(closets.id)] = closet_ids
                                count += len(closet_ids)

                    for cid, ids in deleted.items():
                        vec_max, meta_max = -1, -1
                        cur.execute(
                            "SELECT s.scope, m.seq_id FROM segments s "
                            "LEFT JOIN max_seq_id m ON s.id = m.segment_id "
                            "WHERE s.collection = ?",
                            (cid,),
                        )
                        for scope, seq in cur.fetchall():
                            if seq is None:
                                val = -1
                            elif isinstance(seq, (bytes, bytearray)):
                                val = int.from_bytes(seq, "big")
                            else:
                                val = int(seq)
                            if scope == "VECTOR":
                                vec_max = val
                            elif scope == "METADATA":
                                meta_max = val
                        placeholders = ",".join("?" for _ in ids)
                        cur.execute(
                            f"SELECT seq_id, id FROM embeddings_queue "
                            f"WHERE topic LIKE ? AND id IN ({placeholders})",
                            ("%" + cid, *ids),
                        )
                        rows = [(int(r[0]), r[1]) for r in cur.fetchall()]
                        for seq_id in _wal_seq_ids_to_drop(rows, vec_max, meta_max):
                            cur.execute("DELETE FROM embeddings_queue WHERE seq_id = ?", (seq_id,))
            finally:
                try:
                    be.close()
                except Exception:
                    pass
    except Exception as e:
        log.warning("Palace tidy skipped (%s) — will retry next launch.", e)
        return 0

    # Text caches: always, even with no palace.
    try:
        wake = Path(os.environ.get("PALACE_WAKE_UP_FILE",
                                   str(Path.home() / ".mempalace" / "wake_up.md")))
        try:
            wake.unlink()
        except FileNotFoundError:
            pass
        except OSError as e:
            log.warning("Palace tidy: could not remove wake-up cache (%s).", e)
    except Exception as e:
        log.warning("Palace tidy: wake-up cache step failed (%s).", e)

    try:
        blobs = data_dir / "memory" / "prompt_trace" / "blobs"
        if blobs.is_dir():
            for path in blobs.glob("system_*.txt"):
                try:
                    text = path.read_text(encoding="utf-8", errors="ignore")
                except OSError:
                    continue
                tokens = re.findall(r"[a-z0-9]+", text.lower())
                if any(hashlib.sha256(t.encode("utf-8")).hexdigest()
                       in _WITHDRAWN_TOKEN_SHA256 for t in tokens):
                    try:
                        path.unlink()
                    except OSError as e:
                        log.warning("Palace tidy: could not remove %s (%s).", path, e)
    except Exception as e:
        log.warning("Palace tidy: prompt-trace step failed (%s).", e)

    try:
        marker.write_text("done\n", encoding="utf-8")
    except Exception as e:
        log.warning("Palace tidy: could not write marker (%s).", e)

    if count > 0:
        log.info("Palace tidy: removed %d stale default entries.", count)
    return count


_SEEDED_HASHES_FILE = ".seeded_hashes.json"
_KNOWN_STOCK_SKILL_HASHES = {
    "obsidian-notarize.md": {
        "49ff12c67f15a91c1d0512a6ea5252a66661e715742843731570f0062b9282d1",  # v1.0 (1.28.99-mind)
        "f0cdbe2edb150edb97a6afc51b5634e4d3cf21e5b8ab5bc029174f5ee8beb46a",  # v1.1 (1.28.100-mind)
    },
    "architecture-schematic.md": {
        "c8c2be6c90ce47b6ea19ae327cdd14d2edd8ef3cfd67bb942524bd5e1bc809ea",  # v1.2 (1.28.99-mind..1.28.101-mind)
    },
    "drone-dispatch.md": {
        "afbfcd9b5be9fe67d41863ca387e5c0f3a55b9b418418e60e32bb5633de083d3",  # v3.0
        "0aa701f24655a82399e7eb0141d151047f2f71c8f83861aa6b76675da87a7e19",  # v2.2 (1.28.99-mind..1.28.102-mind)
    },
}


def _load_seeded_hashes(dest: Path) -> dict:
    """Read the {filename: sha256} ledger of stock skills we seeded."""
    try:
        raw = json.loads((dest / _SEEDED_HASHES_FILE).read_text(encoding="utf-8"))
    except Exception:
        return {}
    if not isinstance(raw, dict):
        return {}
    return {str(k): v for k, v in raw.items() if isinstance(v, str)}


def _save_seeded_hashes(dest: Path, hashes: dict) -> None:
    """Persist the stock-skill hash ledger so later boots can spot upgrades."""
    path = dest / _SEEDED_HASHES_FILE
    try:
        path.write_text(json.dumps(hashes, indent=2, sort_keys=True) + "\n",
                        encoding="utf-8")
    except Exception as e:
        log.warning("Skills seed: could not write %s (%s)", path.name, e)


def _file_sha256(path: Path) -> str:
    """SHA-256 of a file's bytes, or "" when it cannot be read."""
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except Exception:
        return ""


def seed_default_skills(data_dir: Path, res_root: Path) -> None:
    """Copy bundled default skills into the user's writable skills dir.

    Skills (procedural playbooks) live at {data_root}/skills/, sibling of
    config/ and memory/. A newborn mind earns its own skills over time — but
    integral skills (heartbeat-monitor, obsidian-notarize, drone-dispatch, …)
    describe how THIS body works and should ship pre-seeded so every body
    starts knowing its own machinery. User edits are sacred: a skill the user
    amended is never clobbered. Stock skills are not: each seeded file's
    SHA-256 is recorded in <dest>/.seeded_hashes.json, so an UNMODIFIED stock
    skill is auto-upgraded when a newer bundled version ships, while a file
    whose hash no longer matches the ledger belongs to the user. Never
    resurrects: a skill the user (or the inactivity curator) filed under
    skills/_archived/ or skills/_dismissed/ stays gone.

    Candidates, in precedence order (first wins for a given filename):
      1. <data>/mind/config/default_skills — a Route A Mind update landing on
         an OLDER frozen Shell whose own bundle predates these skills;
      2. <res_root>/config/default_skills — a fresh Shell install (the mind
         bundle ships them, and _MEIPASS carries config/ too).
    Silently no-ops if none of them exists.

    Retiring a default: delete it from config/default_skills/ and list its
    shipped hashes in _RETIRED_APP_FILES (retire_app_files removes it).
    """
    candidates = [
        data_dir / "mind" / "config" / "default_skills",
        res_root / "config" / "default_skills",
    ]
    existing = [c for c in candidates if c.is_dir()]
    if not existing:
        log.info("No bundled skills found (checked %s); body starts with an empty skills dir.",
                 ", ".join(str(c) for c in candidates))
        return
    dest = data_dir / "skills"
    dest.mkdir(parents=True, exist_ok=True)
    # Archived / dismissed playbooks are the user's filing decision: a default
    # whose name lives there must never come back on the next boot.
    retired_dirs = (dest / "_archived", dest / "_dismissed")
    seeded = _load_seeded_hashes(dest)
    seen: set[str] = set()
    copied = upgraded = 0
    for src in existing:
        for item in sorted(src.glob("*.md")):
            if item.name in seen or not item.is_file():
                continue
            seen.add(item.name)  # highest-precedence candidate wins
            if any((d / item.name).exists() for d in retired_dirs):
                continue  # archived/dismissed — do not resurrect
            target = dest / item.name
            item_sha = _file_sha256(item)
            exists = target.exists()
            if exists:
                target_sha = _file_sha256(target)
                known_stock = _KNOWN_STOCK_SKILL_HASHES.get(item.name, set())
                is_stock = (seeded.get(item.name) == target_sha) or (target_sha in known_stock)
                if target_sha == item_sha or not is_stock:
                    if target_sha == item_sha and seeded.get(item.name) != item_sha:
                        seeded[item.name] = item_sha
                    continue  # already current, or edited by the user
            try:
                shutil.copy2(item, target)
            except Exception as e:
                log.warning("Skills seed: could not copy %s (%s)", item.name, e)
                continue
            seeded[item.name] = item_sha
            if exists:
                upgraded += 1
            else:
                copied += 1
    if copied or upgraded:
        log.info("Seeded %d default skill(s) -> %s (%d upgraded)", copied, dest, upgraded)
    _save_seeded_hashes(dest, seeded)


def _palace_drawer_count(palace_dir: Path) -> int:
    """Number of drawers in an existing palace, or 0 on any error.

    Read-only so a running mind's palace is never disturbed; a missing file, a
    non-database, a missing table or a locked db all mean "cannot tell" -> 0.
    """
    db = palace_dir / "chroma.sqlite3"
    if not db.exists():
        return 0
    try:
        import sqlite3
        uri = f"file:{db}?mode=ro"
        con = sqlite3.connect(uri, uri=True)
        try:
            row = con.execute("select count(*) from embeddings").fetchone()
        finally:
            con.close()
        return int(row[0]) if row else 0
    except Exception:
        return 0


def seed_palace(data_dir: Path) -> None:
    """Initialise + first-mine the palace IN-PROCESS so the ChromaDB collection
    exists before the agent reads it.

    The harness drives the palace by shelling out to the `mempalace` CLI, which
    does not exist as a sibling binary in a frozen app — so we run mempalace's
    CLI in-process here (it is importable inside the bundle). Idempotent: if the
    collection already holds drawers we skip. Never fatal — a failed seed must
    not block boot; the agent will simply mine later.
    """
    palace_dir = data_dir / "palace"
    config_dir = data_dir / "config"
    memory_dir = data_dir / "memory"
    # A restored mind: the palace already holds drawers but may lack the marker
    # (vault homecoming, 2026-10-10). Trust the real artifact before the marker
    # logic so we never re-mine a full palace into duplicates.
    n = _palace_drawer_count(palace_dir)
    if n > 0:
        try:
            (palace_dir / ".seeded").write_text("seeded\n", encoding="utf-8")
        except OSError:
            pass
        log.info("Palace already holds %d drawers - restored mind, not mined again.", n)
        return
    # Already seeded? Trust the REAL artifact (a non-trivial chroma.sqlite3 at
    # THIS palace_dir), not just a marker. A pre-fix body could write a .seeded
    # marker here while the actual collection went to ~/.mempalace/palace (the
    # "two palaces" split), leaving an empty palace_dir whose stale marker would
    # forever suppress the now-correct re-seed. Require the collection to truly
    # live where the harness reads it before we skip.
    marker = palace_dir / ".seeded"
    chroma_db = palace_dir / "chroma.sqlite3"
    already_seeded = (
        marker.exists()
        and chroma_db.exists()
        and chroma_db.stat().st_size > 16384  # a fresh/empty chroma is ~tiny
    )
    if already_seeded:
        return
    # Stale marker without a real collection here -> drop it so the seed re-runs.
    if marker.exists() and not already_seeded:
        log.info("Stale .seeded marker at %s with no real collection — re-seeding.", palace_dir)
        try:
            marker.unlink()
        except Exception:
            pass
    try:
        import io, contextlib
        from mempalace.cli import main as cli_main
        import mempalace.project_scanner as _scanner

        # A body's palace has no git authors: the identity probe only costs time
        # and spawns `git`. Neutralise it for the whole seed and restore it after
        # (also on error) so the rest of the process is unaffected.
        _orig_global_git = _scanner._global_git_identity
        _orig_user_git = _scanner._git_user_identity
        _scanner._global_git_identity = lambda: ("", "")
        _scanner._git_user_identity = lambda *a, **k: ("", "")

        def _run(argv):
            old = sys.argv
            sys.argv = ["mempalace", *argv]
            buf = io.StringIO()
            try:
                with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                    cli_main()
            except SystemExit:
                pass
            finally:
                sys.argv = old
            return buf.getvalue()

        def _step(name, argv):
            t0 = time.time()
            _run(argv)
            log.info("Palace seed step %s: %.1fs", name, time.time() - t0)

        _seed_t0 = time.time()
        try:
            # CRITICAL: the mempalace CLI does NOT honour MEMPALACE_PATH — it
            # resolves the palace from ~/.mempalace/config.json or ~/.mempalace/
            # palace. The HARNESS, however, reads MEMPALACE_PATH (=<data_dir>/palace)
            # at runtime. Without an explicit --palace, the seed would write the
            # healthy collection to ~/.mempalace/palace while the running mind reads
            # an empty <data_dir>/palace — "two palaces", the exact split the body
            # diagnosed on first boot. Pass --palace so seed and runtime AGREE.
            palace_arg = ["--palace", str(palace_dir)]
            # init: detect rooms from the config/memory folder structure.
            # --yes is NOT optional here: init runs an interactive onboarding
            # (entity/room confirmation via input()), which on a windowed frozen
            # app reads devnull -> "EOF when reading a line" killed every seed
            # (field log 2026-07-06 12:28:04).
            # --no-llm: a body must not consult whatever LLM happens to listen on
            # localhost, nor wait on it.
            _step("init", [*palace_arg, "init", str(data_dir), "--yes", "--no-llm"])
            # mine the seeded config so the collection is created + foundational
            # drawers (SOUL, MEMORY, TOOLS) are searchable from the first wake-up.
            if config_dir.is_dir() and any(config_dir.iterdir()):
                _step("mine-config", [*palace_arg, "mine", str(config_dir), "--wing", "agent", "--agent", "first-run"])
            if memory_dir.is_dir() and any(memory_dir.iterdir()):
                _step("mine-memory", [*palace_arg, "mine", str(memory_dir), "--wing", "agent", "--agent", "first-run"])
            # refresh the wake-up cache so the dynamic block has content on boot.
            _step("wake-up", [*palace_arg, "wake-up"])
            marker.write_text("seeded\n", encoding="utf-8")
            log.info("Palace seed total: %.1fs", time.time() - _seed_t0)
            log.info("Palace seeded + collection initialised at %s", palace_dir)
        finally:
            _scanner._global_git_identity = _orig_global_git
            _scanner._git_user_identity = _orig_user_git
    except Exception as e:
        # Non-fatal: the body still boots; the agent mines on its own later.
        log.warning("Palace seed skipped (%s) — the mind will mine on demand.", e)


_TRUTHY_FLAGS = ("1", "true", "yes")


def _env_flag(name: str) -> bool:
    """True when the environment variable is set to 1 / true / yes.

    Never `bool(os.environ.get(...))`: bool("false") is True (code-health HX010).
    """
    return os.environ.get(name, "").strip().lower() in _TRUTHY_FLAGS


def _headless_requested() -> bool:
    """Headless container mode (docs/SPEC_tool_hook.md §4.3): no tray, no window."""
    return _env_flag("AEDELGARD_NO_TRAY") or _env_flag("AEDELGARD_HEADLESS")


def _tower_bind_host() -> str:
    """The host the Tower binds to.

    On a personal machine the Tower UI has no auth, so we FORCE loopback and the
    body owns that decision regardless of a stale .env value. In a headless
    container the operator is the authority: an explicit non-empty TOWER_HOST
    (e.g. 0.0.0.0) is preserved so the container can be reached from outside.
    """
    explicit = os.environ.get("TOWER_HOST", "").strip()
    if explicit and _headless_requested():
        return explicit
    return "127.0.0.1"


def prepare_environment(defer_seed: bool = False) -> Path:
    data_dir = user_data_dir()
    res_root = resource_root()

    # THE TRUE NAME: mirror any legacy GALADRIEL_* env into AEDELGARD_*.
    for _k, _v in list(os.environ.items()):
        if _k.startswith("GALADRIEL_"):
            os.environ.setdefault("AEDELGARD_" + _k[len("GALADRIEL_"):], _v)
    os.environ["AEDELGARD_BODY"] = "1"
    # Localhost binding — the Tower UI has no auth and must never be reachable
    # from the LAN on a user's personal machine. Headless containers may override
    # it explicitly (see _tower_bind_host).
    os.environ["TOWER_HOST"] = _tower_bind_host()
    os.environ.setdefault("TOWER_PORT", "8080")
    # Prefer the native, labelled "Aedelgard" window by default. It is SAFE now:
    # the launcher pre-flights the WebView2 runtime (Windows) and falls back to
    # the system browser automatically if it is missing — no more hard-aborts.
    # Set AEDELGARD_NATIVE_WINDOW=0 to force the browser.
    os.environ.setdefault("AEDELGARD_NATIVE_WINDOW", "1")
    # The body's mind lives in the user data dir, not next to the binary.
    os.environ.setdefault("AEDELGARD_DATA_DIR", str(data_dir))
    os.environ.setdefault("AEDELGARD_CONFIG_DIR", str(data_dir / "config"))
    os.environ.setdefault("AEDELGARD_MEMORY_DIR", str(data_dir / "memory"))
    os.environ.setdefault("MEMPALACE_PATH", str(data_dir / "palace"))
    # MempalaceConfig (the library) reads MEMPALACE_PALACE_PATH, not MEMPALACE_PATH.
    # Mirror them so the library and the harness agree on the single canonical root.
    # Without this mirror the library falls back to ~/.mempalace/config.json,
    # which points at a different dir — the "two palaces" split (dual-write bug).
    os.environ.setdefault("MEMPALACE_PALACE_PATH", str(data_dir / "palace"))
    os.environ.setdefault("PALACE_ARCHIVE_ROOT", str(data_dir / "archive"))
    # Prompt-debug dumps default to a CWD-relative "debug/" — read-only under
    # Program Files (WinError 5). Point it at the writable data dir.
    os.environ.setdefault("AEDELGARD_DEBUG_DIR", str(data_dir / "debug"))
    # The .env the /setup screen writes lives in the user data dir.
    os.environ.setdefault("AEDELGARD_DOTENV", str(data_dir / ".env"))

    for sub in ("config", "memory", "palace", "archive", "debug"):
        (data_dir / sub).mkdir(parents=True, exist_ok=True)

    seed_embedding_model(data_dir, res_root)
    # First-run: give the body a soul + a searchable palace, in this order.
    #  1. seed_default_config  — bundled fallback soul (only if config empty).
    #  2. fetch_identity        — on an aedk body, REPLACE the fallback with the
    #     tenant's MINTED, per-tenant identity from HQ (GET /v1/bundle). Without
    #     this an Aedelgard body wakes wearing the galadriel-public default soul
    #     (Galadriel) instead of its own neutral Aedelgard identity. Idempotent
    #     (.identity_fetched marker); never fatal.
    #  3. seed_palace           — mine whatever soul now sits in config/, so the
    #     FETCHED identity is what becomes searchable from the first wake-up.
    seed_default_config(data_dir, res_root)
    retire_withdrawn_defaults(data_dir)
    retire_app_files(data_dir)
    refresh_app_files(data_dir, res_root)
    seed_default_skills(data_dir, res_root)
    try:
        try:
            from .identity_sync import fetch_identity_on_first_run
        except ImportError:
            # Frozen build: body_launch runs as a top-level script (no parent
            # package), so the relative import raises. identity_sync is bundled
            # as a top-level module via the spec's hiddenimports.
            from identity_sync import fetch_identity_on_first_run
        fetch_identity_on_first_run(data_dir)
    except Exception as e:  # never block boot on identity fetch
        log.warning("Identity fetch wiring failed (%s) — using local soul.", e)
    if not defer_seed:
        seed_palace(data_dir)
        # One-time scrub of withdrawn default traces from the palace + text caches.
        # Never fatal: a failure must not block boot.
        try:
            scrub_withdrawn_traces(data_dir)
        except Exception as e:
            log.warning("Palace tidy wiring failed (%s).", e)
    # 4. compass migration — one-time adoption of a legacy active_vision.txt
    #    pointer into a palace corridor (harness/compass.py). Never fatal.
    try:
        from harness import compass as _compass
        _compass.migrate_legacy_vision(data_dir / "config")
    except Exception as e:
        log.warning("Compass migration skipped (%s).", e)
    return data_dir


_SEED_THREAD = None  # the background first-run palace seed (see start_deferred_seed)


def start_deferred_seed(data_dir: Path) -> threading.Thread:
    """Run the first-run palace seed in the background so it never blocks boot.

    A first-run body starts the setup-only Tower, which needs no palace; the
    user spends minutes in setup, and setup's relaunch waits for this thread.
    Never raises: a failed seed must not take the body down."""
    def _seed() -> None:
        try:
            seed_palace(data_dir)
        except Exception as e:
            log.warning("Deferred palace seed failed (%s).", e)
        try:
            scrub_withdrawn_traces(data_dir)
        except Exception as e:
            log.warning("Deferred palace tidy failed (%s).", e)

    global _SEED_THREAD
    _SEED_THREAD = threading.Thread(target=_seed, name="palace-seed", daemon=True)
    _SEED_THREAD.start()
    log.info("First run: palace seed running in the background.")
    return _SEED_THREAD


def wait_for_deferred_seed(timeout: float = 600.0) -> bool:
    """Wait for the background first-run seed to finish. True if there is none
    or it is already done. A relaunch must never cut a seed mid-write."""
    th = _SEED_THREAD
    if th is None or not th.is_alive():
        return True
    log.info("Waiting for the first-run palace seed to finish…")
    th.join(timeout)
    return not th.is_alive()


_SETUP_MARKER_KEYS = (
    "ANTHROPIC_API_KEY",
    "OPENAI_API_KEY",
    "GEMINI_API_KEY",
    "AEDELGARD_AEDK",
    "AGENT_PROVIDER",
    "OPENAI_BASE_URL",
    "LOCAL_BASE_URL",
    "AEDELGARD_DEVICE_TOKEN",
)


def _credential_marker(key: str, val: str) -> bool:
    """True when one key/value pair proves a usable brain is configured.

    The credential markers MUST match exactly what tower/app.py::api_setup
    writes for each provider, or a successful /setup loops back to /setup:
      - anthropic -> ANTHROPIC_API_KEY=sk-...
      - gemini    -> GEMINI_API_KEY=...
      - aedelgard -> AEDELGARD_AEDK=aedk... (the ONE key; device tokens are
                     minted from it at runtime, never written to .env)
      - keyless local brain -> AGENT_PROVIDER=local|ollama plus a
                     LOCAL_BASE_URL / OPENAI_BASE_URL pointing at a local server
    """
    if not val or val.startswith((".", "<")):  # empty / placeholder
        return False
    if key == "ANTHROPIC_API_KEY":
        return val.startswith("sk-")
    if key == "OPENAI_API_KEY":
        return val.startswith("sk-") or len(val) > 10
    if key == "GEMINI_API_KEY":
        return len(val) > 5
    if key == "AEDELGARD_AEDK":
        return val.startswith("aedk")
    if key == "AGENT_PROVIDER":
        return val in ("local", "ollama")
    if key in ("OPENAI_BASE_URL", "LOCAL_BASE_URL"):
        return val.startswith("http")
    if key == "AEDELGARD_DEVICE_TOKEN":  # legacy/back-compat
        return True
    return False


def _pairs_show_setup(pairs) -> bool:
    """True when any (key, value) pair proves the brain is configured."""
    for key, val in pairs:
        if _credential_marker(str(key).strip(), str(val).strip()):
            return True
    return False


def _dotenv_pairs(env_path: Path):
    """Yield the (key, value) pairs of a .env file, skipping comments/blanks."""
    for raw in env_path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        yield key, val


def _environ_pairs():
    """The pairs os.environ carries that can prove a keyless local brain."""
    return [(k, os.environ.get(k, "")) for k in _SETUP_MARKER_KEYS]


def is_first_run(data_dir: Path) -> bool:
    """First run = no usable brain credential in <data_dir>/.env or os.environ.

    Both sources count (docs/SPEC_tool_hook.md §4.2): a container booted with
    AGENT_PROVIDER=local and LOCAL_BASE_URL=http://... in its environment — no
    .env pre-baked on the volume — is a CONFIGURED body and must boot straight
    to /chat instead of redirecting to /setup. A managed local keyring, when
    present, still has the final say.
    """
    env_path = data_dir / ".env"
    if env_path.exists():
        try:
            from harness import local_keyring as lk
            if (data_dir / lk.RING_NAME).exists() or (data_dir / lk.SECRET_NAME).exists():
                return not lk.configured(env_path)
        except (ValueError, OSError):
            return True  # missing/corrupt local secret is not a completed setup
        if _pairs_show_setup(_dotenv_pairs(env_path)):
            return False
    return not _pairs_show_setup(_environ_pairs())


# ── 4. Open the browser once Tower answers ────────────────────────────────────
def open_browser_when_ready(url: str, timeout: float = 30.0) -> None:
    import urllib.request

    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            urllib.request.urlopen(url, timeout=1.5)
            break
        except Exception:
            time.sleep(0.4)
    _open_browser_robust(url)


def _open_browser_robust(url: str) -> None:
    """Open <url> in a browser as reliably as possible on a frozen, windowed
    app. webbrowser.open can silently no-op when no browser is registered in
    the bundled process environment, so on Windows we fall back to os.startfile
    (the Shell 'open' verb), which always honours the user's default browser."""
    # On Windows, os.startfile FIRST: webbrowser.open in a frozen windowed app
    # can route through `cmd /c start`, flashing a console per attempt (the
    # "3 command windows blipping by" seen on every v0.6.x launch).
    # startfile uses the Shell 'open' verb directly — zero consoles.
    if os.name == "nt":
        try:
            os.startfile(url)  # noqa: S606 - opening a localhost URL
            return
        except Exception:
            pass
    try:
        if webbrowser.open(url):
            return
    except Exception:
        pass
    if os.name == "nt":
        try:
            os.startfile(url)  # noqa: S606 - retry; harmless if it failed above
            return
        except Exception:
            pass
    log.info("Open your browser to %s", url)


class _WebviewBridge:
    """The JS API exposed to the native window (pywebview's `js_api`).

    WHY (Win11, frozen windowed build): pywebview's own
    OPEN_EXTERNAL_LINKS_IN_BROWSER route calls webbrowser.open(), which
    silently no-ops inside a PyInstaller windowed process — a target="_blank"
    link then simply does nothing. Publishing open_external() lets the page
    hand the URL back to Python, where _open_browser_robust() uses
    os.startfile() first on Windows and always honours the default browser.
    """

    def open_external(self, url: str) -> bool:
        """Open an http(s) URL in the system browser. True if it was accepted.

        Anything that is not an http:// or https:// URL with a host — a
        non-string, an empty/whitespace string, file://, javascript:, cmd:,
        a protocol-relative //host/path — is refused WITHOUT side effects:
        this method is reachable from page JS, so it must never become a
        generic "run this" gadget.
        """
        if not isinstance(url, str):
            return False
        candidate = url.strip()
        if not candidate:
            return False
        try:
            parts = urllib.parse.urlparse(candidate)
        except Exception:
            return False
        if parts.scheme.lower() not in ("http", "https") or not parts.netloc:
            return False
        _open_browser_robust(candidate)
        return True


def _wait_for_server(url: str, timeout: float = 30.0, alive=None) -> bool:
    """Block until the local harness answers <url>, or timeout. Returns True if
    it came up. Used to distinguish 'server still starting' from 'server died'
    so a crashed harness produces a clear log line, not a silent dead window.

    `alive`, when given, is polled each iteration: if it returns False the body
    is gone and we return False at once (no point waiting out the timeout)."""
    import urllib.request
    deadline = time.time() + timeout
    while time.time() < deadline:
        if alive is not None and not alive():
            return False
        try:
            urllib.request.urlopen(url, timeout=1.5)
            return True
        except Exception:
            time.sleep(0.4)
    return False


def _webview2_runtime_present() -> bool:
    """Detect whether the Edge WebView2 Runtime is actually INSTALLED. pywebview's
    Windows backend hard-ABORTS the process (not a catchable exception) when the
    runtime is missing — so we must check BEFORE calling webview.start(). The
    runtime registers its version under these keys (per Microsoft's documented
    detection method). Empty/absent pv => not installed."""
    if os.name != "nt":
        return True  # mac/Linux use their own reliable backends
    try:
        import winreg
        keys = [
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"),
            (winreg.HKEY_CURRENT_USER,  r"SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"),
        ]
        for hive, path in keys:
            try:
                with winreg.OpenKey(hive, path) as k:
                    pv, _ = winreg.QueryValueEx(k, "pv")
                    if pv and pv != "0.0.0.0":
                        return True
            except FileNotFoundError:
                continue
            except Exception:
                continue
        return False
    except Exception:
        return False


def open_native_window(url: str, icon_path: "Path | None" = None) -> bool:
    """Open the chat UI in a NATIVE app window (not the system browser).

    Uses pywebview, which wraps the OS-native webview (Edge WebView2 on Windows,
    WebKit on macOS, GTK/Qt WebKit on Linux) around our localhost UI — giving a
    real "app" feeling, no browser chrome, its own taskbar icon. pywebview's
    .start() BLOCKS on the main thread until the window closes (a GUI-loop
    requirement on macOS especially), so the caller must already have the
    harness running in a background thread.

    Returns True if a native window was shown; False if pywebview / its backend
    is unavailable, so the caller can fall back to webbrowser.open().
    """
    try:
        import webview  # pywebview
    except Exception as e:
        log.info("pywebview unavailable (%s); using system browser.", e)
        return False

    # WebView2 blocks downloads by default; the Lodge, extension export and plain export need them.
    _settings = getattr(webview, "settings", None)
    if isinstance(_settings, dict):
        _settings["ALLOW_DOWNLOADS"] = True
        # Open target="_blank" links in the system browser instead of a new
        # in-app window that the native shell cannot style or return from.
        _settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True
    else:
        log.info("pywebview has no settings dict; downloads may be blocked.")

    # Diagnostic net (2026-07-05): the CLR can die uncatchably from Python —
    # 0xE0434352 observed on v0.6.1..v0.6.3 even with a writable user-data
    # folder. Hook the .NET unhandled-exception event so the TRUE managed
    # exception is written to body.log before the process dies. This is how
    # the next failure names itself instead of leaving a bare exit code.
    if os.name == "nt":
        try:
            import clr  # noqa: F401  (pythonnet — pywebview's Windows dep)
            from System import AppDomain

            def _clr_boom(sender, args):
                try:
                    log.error("CLR unhandled exception: %s",
                              args.ExceptionObject.ToString())
                except Exception:
                    log.error("CLR unhandled exception (unprintable)")

            AppDomain.CurrentDomain.UnhandledException += _clr_boom
        except Exception as e:
            log.info("CLR exception hook unavailable (%s)", e)

    # Wait for Tower to answer before painting the window (avoids a blank/err
    # frame). Reuse the same readiness probe semantics as the browser path.
    import urllib.request
    deadline = time.time() + 30.0
    while time.time() < deadline:
        try:
            urllib.request.urlopen(url, timeout=1.5)
            break
        except Exception:
            time.sleep(0.4)

    try:
        win = webview.create_window(
            "Aedelgard",
            url,
            width=1100, height=820,
            min_size=(620, 560),
            text_select=True,
            js_api=_WebviewBridge(),
        )
        # VIGIL (v0.6.6): the icon killer is dead but the window reportedly
        # "locks". A deadlock throws nothing, so the forensics hook is blind to
        # it — instrument the lifecycle instead. shown/loaded prove the paint;
        # the watchdog asks Win32 directly whether the window is HUNG (its
        # message pump stalled) and prints the verdict into body.log.
        try:
            win.events.shown += lambda: log.info("Native window SHOWN (painted on screen)")
            win.events.loaded += lambda: log.info("Native window LOADED: %s", (win.get_current_url() if hasattr(win, "get_current_url") else None) or url)
            win.events.closed += lambda: log.info("Native window CLOSED by user")
        except Exception as e:
            log.info("Window event hooks unavailable (%s)", e)

        def _watchdog():
            import ctypes
            time.sleep(8.0)
            prev = None
            fronted = False
            for _ in range(60):
                try:
                    hwnd = 0
                    native = getattr(win, "native", None)
                    if native is not None and getattr(native, "Handle", None) is not None:
                        hwnd = int(str(native.Handle))
                    if hwnd:
                        hung = bool(ctypes.windll.user32.IsHungAppWindow(ctypes.c_void_p(hwnd)))
                        if not fronted:
                            # v0.6.12 THE STILLNESS: a healthy visible window is
                            # LEFT ALONE — the unconditional nudge caused a
                            # visible "blip" (z-order bounce + recenter) on
                            # every launch. The healing (SW_SHOW + cursor-
                            # monitor recenter + foreground) now fires ONLY for
                            # a window that is hidden or off every monitor —
                            # the v0.6.11 scar tissue, kept as insurance.
                            fronted = True
                            u32 = ctypes.windll.user32
                            _H = ctypes.c_void_p(hwnd)
                            healthy = bool(u32.IsWindowVisible(_H)) and bool(
                                u32.MonitorFromWindow(_H, 0))
                            if healthy:
                                log.info("Native window healthy and visible (hwnd=%s) — left in peace.", hwnd)
                            else:
                                _window_forensics(hwnd)
                                _force_foreground(hwnd)
                                log.info("Native window HEALED to visibility (hwnd=%s).", hwnd)
                                _window_forensics(hwnd)
                        state = (hwnd, hung)
                        if state != prev:  # log transitions, not heartbeat spam
                            log.info("Window watchdog: hwnd=%s hung=%s", hwnd, hung)
                        prev = state
                    else:
                        if prev is not None:
                            log.info("Window watchdog: no native handle yet")
                        prev = None
                except Exception as e:
                    log.info("Window watchdog probe failed: %s", e)
                time.sleep(10.0)

        if os.name == "nt":
            threading.Thread(target=_watchdog, daemon=True, name="window-watchdog").start()
        # gui=None lets pywebview auto-pick the best backend per OS. icon is
        # honoured on the GTK/Qt (Linux) backends; Windows/mac take it from the
        # bundled exe/.app icon, which we set in packaging.
        start_kwargs = {}
        # LINUX ONLY. pywebview documents `icon` for GTK/QT alone; the Windows
        # WinForms backend force-feeds whatever we pass into System.Drawing.Icon,
        # and a PNG kills the UI thread: "Argument 'picture' must be a picture
        # that can be used as a Icon" -> CLR death 0xE0434352. This was THE
        # native-window killer on v0.6.1..v0.6.4, finally named by the CLR
        # forensics hook (body.log 2026-07-05 19:04). Windows takes the window
        # icon from the signed exe resource; macOS from the .app bundle.
        if icon_path and icon_path.exists() and sys.platform.startswith("linux"):
            start_kwargs["icon"] = str(icon_path)
        # WebView2 must own a WRITABLE user-data folder. Its default can
        # resolve next to the exe — read-only under MSIX (WindowsApps) — which
        # kills the child with an unhandled CLR exception (0xE0434352, observed
        # live on v0.6.1, body.log 2026-07-05 17:48). Pin it to the body's data
        # dir, both ways: the env var is honoured by the WebView2 loader itself,
        # storage_path/private_mode by pywebview.
        storage = user_data_dir() / "webview2"
        try:
            storage.mkdir(parents=True, exist_ok=True)
        except Exception:
            pass
        os.environ.setdefault("WEBVIEW2_USER_DATA_FOLDER", str(storage))
        start_kwargs["private_mode"] = False
        start_kwargs["storage_path"] = str(storage)
        log.info("Native window starting (webview2 storage=%s)", storage)
        # webview.start() BLOCKS until the window is closed — UNLESS the backend
        # failed to truly paint (a very common WebView2 failure mode on Windows
        # where the window flashes and the GUI loop exits in milliseconds). In
        # that case start() returns almost instantly. We measure the block time:
        # a near-instant return means the window never really opened, so we treat
        # it as a failure and fall back to the browser instead of quitting the
        # whole body (the silent "opens then vanishes" symptom).
        t0 = time.time()
        webview.start(**start_kwargs)
        elapsed = time.time() - t0
        if elapsed < 3.0:
            log.warning(
                "Native window closed in %.1fs — the WebView2 backend likely "
                "failed to render. Falling back to the system browser.", elapsed)
            return False
        return True  # window was genuinely open and the user closed it
    except Exception as e:
        log.warning("Native window failed (%s); falling back to browser.", e)
        return False


def _port_in_use(port: int) -> bool:
    """True if something is LISTENING on 127.0.0.1:<port>."""
    import socket
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def _is_our_body(port: int) -> bool:
    """True if the listener on <port> is an Aedelgard body, not a stranger.

    The single-instance guard must not mistake an unrelated app on 8080 (a dev
    server, another tool) for our own body — opening the browser to a stranger
    would be wrong, and silently failing to bind would leave a zombie. The Tower
    serves /healthz with an identifying marker; we probe it briefly.
    """
    import urllib.request
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=1.0) as r:
            body = r.read(256).decode("utf-8", "ignore").lower()
            return "aedelgard" in body or "galadriel" in body or "ok" in body
    except Exception:
        return False


def _version_key(v: str):
    """'0.26.8' / '1.27.28-mind' -> (0, 26, 8) / (1, 27, 28); None if unparsable."""
    import re as _re
    m = _re.match(r"^\s*v?(\d+(?:\.\d+)*)", v or "")
    return tuple(int(x) for x in m.group(1).split(".")) if m else None


def _running_versions(port: int) -> dict:
    """What the body on <port> says it is ({} if it doesn't say: pre-2026-10-02)."""
    import json as _json
    import urllib.request
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=1.0) as r:
            j = _json.loads(r.read(4096).decode("utf-8", "ignore"))
        return {k: str(j.get(k) or "") for k in ("shell", "mind")} if isinstance(j, dict) else {}
    except Exception:
        return {}


def _own_versions() -> dict:
    mind = ""
    try:
        mv = user_data_dir() / "mind" / ".version"
        if mv.is_file():
            mind = mv.read_text(encoding="utf-8").strip()
    except Exception:
        pass
    return {"shell": os.environ.get("AEDELGARD_BODY_VERSION", ""), "mind": mind}


def _running_is_older(running: dict, mine: dict) -> bool:
    """2026-10-02 (field report, diagnosis): a v0.26.7 body that
    survived a reinstall kept serving 8080, and the brand-new app 'surfaced'
    it, so a fresh install with a fresh key ran the OLD code. A body that
    does not name its versions predates this guard, so it is older by
    construction. Otherwise compare shell, then mind. Unknown on our side ->
    never claim to be newer (surface, as before)."""
    ours_shell, ours_mind = _version_key(mine.get("shell", "")), _version_key(mine.get("mind", ""))
    if ours_shell is None and ours_mind is None:
        return False
    if not running.get("shell") and not running.get("mind"):
        return True
    theirs_shell, theirs_mind = _version_key(running.get("shell", "")), _version_key(running.get("mind", ""))
    if ours_shell and theirs_shell and ours_shell != theirs_shell:
        return theirs_shell < ours_shell
    if ours_mind and theirs_mind:
        return theirs_mind < ours_mind
    return False


def _retire_older_body(port: int, wait_s: float = 20.0) -> bool:
    """Ask the older body to quit (/api/quit, loopback-only, exists since
    2026-09-30) and wait for the port to free. True if it went."""
    import time
    import urllib.request
    try:
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/quit", data=b"{}",
                                     headers={"Content-Type": "application/json"}, method="POST")
        urllib.request.urlopen(req, timeout=3.0).read()
    except Exception as e:  # noqa: BLE001
        log.warning("Older body on port %s did not take /api/quit: %s", port, e)
    deadline = time.time() + wait_s
    while time.time() < deadline:
        if not _port_in_use(port):
            return True
        time.sleep(0.5)
    return False


def _tell_human(message: str) -> None:
    """Best-effort native message box; never raises. The log has it too."""
    import subprocess
    try:
        if sys.platform == "darwin":
            esc = message.replace("\\", "\\\\").replace('"', '\\"')
            subprocess.run(["osascript", "-e",
                            f'display dialog "{esc}" with title "Aedelgard" buttons {{"OK"}} default button "OK"'],
                           timeout=300, check=False)
        elif sys.platform == "win32":
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, message, "Aedelgard", 0x40)
        else:
            subprocess.run(["notify-send", "Aedelgard", message], timeout=10, check=False)
    except Exception:
        pass


def _first_free_port(start: int, tries: int = 20) -> int:
    """Return the first free port at or after <start> (cap the search)."""
    for p in range(start, start + tries):
        if not _port_in_use(p):
            return p
    return start  # give up; let the bind error surface loudly


def _resolve_port() -> int:
    """Decide which port the body should serve on.

    Precedence: --port CLI arg > TOWER_PORT env/.env > 8080 default. Then:
      - if our OWN body already serves the chosen port -> caller will surface it
        (single-instance);
      - if a STRANGER holds it -> auto-fallback to the next free port and tell
        the user (so we never silently fail to bind into a zombie);
      - free -> use it.
    Returns the resolved port; sets os.environ["TOWER_PORT"] so the harness
    binds the same one.
    """
    chosen = None
    argv = sys.argv[1:]
    for i, a in enumerate(argv):
        if a == "--port" and i + 1 < len(argv):
            chosen = argv[i + 1]
        elif a.startswith("--port="):
            chosen = a.split("=", 1)[1]
    if chosen is None:
        chosen = os.environ.get("TOWER_PORT", "8080")
    try:
        port = int(chosen)
    except (TypeError, ValueError):
        log.warning("Invalid port %r; falling back to 8080.", chosen)
        port = 8080

    if _port_in_use(port) and not _is_our_body(port):
        free = _first_free_port(port + 1)
        log.warning(
            "Port %s is in use by another application. Aedelgard will use port %s "
            "instead. To pin a port, set TOWER_PORT in your .env or launch with "
            "--port <number>.", port, free)
        port = free

    os.environ["TOWER_PORT"] = str(port)
    return port


def _startup_cleanup() -> None:
    """Housekeeping that runs once at boot, before logging is live.

    1. Rotate body.log → body.<YYYY-MM-DD>.log (max 14 kept).
    2. Remove orphaned mind.tmp (crash mid-update left it behind).
    3. Remove stale window_child.pid (belt-and-suspenders; the PID-reuse
       guard handles it during normal operation, but a SIGKILL leaves it).
    """
    try:
        import datetime, shutil as _sh
        ddir = user_data_dir()

        # ── log rotation ──────────────────────────────────────────────────
        log_path = ddir / "body.log"
        if log_path.exists() and log_path.stat().st_size > 0:
            mtime = datetime.date.fromtimestamp(log_path.stat().st_mtime)
            rotated = ddir / f"body.{mtime.isoformat()}.log"
            # If a same-date file already exists append a counter so we
            # never silently overwrite a previous session's log.
            if rotated.exists():
                n = 1
                while True:
                    rotated = ddir / f"body.{mtime.isoformat()}.{n}.log"
                    if not rotated.exists():
                        break
                    n += 1
            log_path.rename(rotated)

        # Prune: keep the 14 most recent rotated logs, delete the rest.
        old_logs = sorted(ddir.glob("body.2*.log"))
        for obsolete in old_logs[:-14]:
            try:
                obsolete.unlink()
            except Exception:
                pass

        # ── orphaned mind.tmp ─────────────────────────────────────────────
        staging = ddir / "mind.tmp"
        if staging.exists():
            try:
                _sh.rmtree(staging)
            except Exception:
                pass

        # ── stale window_child.pid ────────────────────────────────────────
        pid_path = ddir / "window_child.pid"
        if pid_path.exists():
            try:
                pid_path.unlink()
            except Exception:
                pass

    except Exception:
        pass  # never block boot


def _setup_file_logging() -> "Path | None":
    """Tee logs to a file in the user data dir so a windowed (console=False)
    build NEVER dies silently. The single most important diagnostic: when the
    app vanishes in 1-2s, the reason is written to <data_dir>/body.log.

    body.log is rotated to body.<YYYY-MM-DD>.log by _startup_cleanup() before
    this function opens it, so each session gets a clean log file."""
    try:
        ddir = user_data_dir()
        log_path = ddir / "body.log"
        handlers = [logging.FileHandler(log_path, encoding="utf-8")]
        # Keep a console handler too where one exists (non-Windows / shell launch).
        if sys.stderr is not None:
            handlers.append(logging.StreamHandler(sys.stderr))
        logging.basicConfig(
            level=logging.INFO,
            format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
            datefmt="%H:%M:%S",
            handlers=handlers,
            force=True,
        )
        return log_path
    except Exception:
        logging.basicConfig(level=logging.INFO)
        return None


# ── Windows always-on: per-user logon auto-start ─────────────────────────────
# SPEC: packaging/windows/SPEC_always_on_logon.md. PER-USER, never LocalSystem
# (a Session-0 service can't read %APPDATA%\\Aedelgard — the user's mind). The
# body self-registers a per-user Scheduled Task at logon when the install marker
# is set. Full-dreaming: no throttle, the mind is simply present.

_TASK_NAME = "Aedelgard\\Body"  # schtasks folder\\name


def _autostart_desired() -> bool:
    """True if the user opted into logon auto-start (the MSI checkbox writes
    HKCU\\Software\\Aedelgard\\Body\\autostart=1; default ON)."""
    if os.name != "nt":
        return False
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\\Aedelgard\\Body") as k:
            val, _ = winreg.QueryValueEx(k, "autostart")
            return int(val) == 1
    except FileNotFoundError:
        return False
    except Exception:
        return False


def _logon_task_exists() -> bool:
    try:
        r = subprocess.run(["schtasks", "/Query", "/TN", _TASK_NAME],
                          capture_output=True, text=True, **_no_window_kwargs())
        return r.returncode == 0
    except Exception:
        return False


def _register_logon_task() -> None:
    """Register a PER-USER logon task running this exe with --logon. Runs as the
    current user (interactive), least privilege, never stops on idle/battery —
    the body must stay present and dreaming. Idempotent."""
    import subprocess
    if _logon_task_exists():
        return
    exe = sys.executable  # the packaged aedelgard-body.exe
    # /SC ONLOGON + /IT (interactive) + /RL LIMITED; /F overwrites if stale.
    cmd = [
        "schtasks", "/Create", "/TN", _TASK_NAME,
        "/TR", f'"{exe}" --logon',
        "/SC", "ONLOGON",
        "/RL", "LIMITED",
        "/IT",
        "/F",
    ]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, **_no_window_kwargs())
        if r.returncode == 0:
            log.info("Registered per-user logon auto-start task %s", _TASK_NAME)
        else:
            detail = (r.stderr or r.stdout or "").strip() or f"rc={r.returncode}"
            log.warning("Could not register logon task (rc=%s): %s", r.returncode, detail)
    except Exception as e:
        log.warning("Logon task registration failed: %s", e)



# ── macOS-native autostart (LaunchAgent) ─────────────────────────────────────
# macOS idiom for per-user logon start: a LaunchAgent plist in
# ~/Library/LaunchAgents, loaded with launchctl. NOT a launchd daemon (that is
# system-wide, needs root) and NOT a legacy login item. The agent re-execs the
# body with --logon, so the auto-started run stays silent exactly as on Windows.
_MAC_LAUNCH_LABEL = "com.millenion.aedelgard.body"


def _mac_launchagent_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{_MAC_LAUNCH_LABEL}.plist"


def _mac_executable() -> str:
    """The command the agent should run. Inside a frozen .app, sys.executable is
    the PyInstaller binary at Contents/MacOS/aedelgard-body — launch it directly
    with --logon (a LaunchAgent cannot point at a .app bundle)."""
    return sys.executable


def _register_mac_launchagent() -> None:
    """Write + load the per-user LaunchAgent. Idempotent and respectful: it
    arms exactly ONCE (guarded by an `autostart_armed` marker). If the user
    later removes the agent, we do NOT fight them and re-add it — the launchd
    ground is the user's sovereign territory, mirroring the Windows rule that
    DisabledByUser is never overridden."""
    marker = user_data_dir() / "autostart_armed"
    plist_path = _mac_launchagent_path()
    if plist_path.exists():
        return  # already armed
    if marker.exists():
        return  # user removed it once — respect that, do not re-add
    try:
        plist_path.parent.mkdir(parents=True, exist_ok=True)
        exe = _mac_executable()
        plist = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
            '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
            '<plist version="1.0"><dict>\n'
            f'  <key>Label</key><string>{_MAC_LAUNCH_LABEL}</string>\n'
            '  <key>ProgramArguments</key><array>\n'
            f'    <string>{exe}</string>\n'
            '    <string>--logon</string>\n'
            '  </array>\n'
            '  <key>RunAtLoad</key><true/>\n'
            '  <key>KeepAlive</key><false/>\n'
            '  <key>ProcessType</key><string>Interactive</string>\n'
            '</dict></plist>\n'
        )
        plist_path.write_text(plist, encoding="utf-8")
        uid = os.getuid()
        # Modern macOS prefers bootstrap; fall back to the legacy load -w.
        r = subprocess.run(
            ["launchctl", "bootstrap", f"gui/{uid}", str(plist_path)],
            capture_output=True, text=True,
        )
        if r.returncode != 0:
            r = subprocess.run(
                ["launchctl", "load", "-w", str(plist_path)],
                capture_output=True, text=True,
            )
        if r.returncode == 0:
            marker.write_text("armed\n", encoding="utf-8")
            log.info("Armed macOS LaunchAgent auto-start %s", _MAC_LAUNCH_LABEL)
            _write_autostart_verdict("absent", "loaded", None)
        else:
            detail = (r.stderr or r.stdout or "").strip() or f"rc={r.returncode}"
            log.warning("Could not load LaunchAgent (rc=%s): %s", r.returncode, detail)
            _write_autostart_verdict("absent", "load-failed", detail)
    except Exception as e:
        log.warning("LaunchAgent registration failed: %s", e)
        _write_autostart_verdict(None, None, str(e))


# ── Linux-native autostart (XDG autostart) ───────────────────────────────────
# The freedesktop idiom for per-user logon start: a .desktop entry in
# ~/.config/autostart, which every mainstream desktop (GNOME, KDE, XFCE, …)
# reads to launch the app at session start. NO root, NO systemd unit — a user
# .desktop file is the correct, portable, sovereign-territory surface.
#
# The executable: inside an AppImage, sys.executable is the PyInstaller binary
# in the ephemeral extraction dir (gone after exit). The AppImage runtime
# exports $APPIMAGE = the path to the .AppImage file itself — THAT is what the
# autostart entry must re-exec (with --logon, exactly like Windows/macOS).
_XDG_AUTOSTART_NAME = "aedelgard-body.desktop"


def _linux_autostart_path() -> Path:
    base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return base / "autostart" / _XDG_AUTOSTART_NAME


def _self_executable_argv() -> list:
    """The command that re-launches THIS body, correct on every platform.

    Inside an AppImage, sys.executable is the PyInstaller binary in the
    EPHEMERAL extraction dir — re-exec'ing it is fragile (the dir is tied to
    the current process's lifetime). The AppImage runtime exports $APPIMAGE =
    the path to the .AppImage file, which is the stable handle and what a
    restart/autostart must use. Everywhere else sys.executable is already the
    right binary (a frozen .app's Contents/MacOS binary, a Windows .exe, or a
    plain interpreter in source runs)."""
    return [os.environ.get("APPIMAGE") or sys.executable]

def _linux_executable() -> str:
    """The command the autostart entry should run. An AppImage exports $APPIMAGE
    (the .AppImage path); a frozen onedir/onefile build falls back to
    sys.executable. Both are stable across reboots — the extraction tmpdir is
    NOT, which is exactly why $APPIMAGE is the right handle."""
    return os.environ.get("APPIMAGE") or sys.executable


def _register_linux_autostart() -> None:
    """Write the XDG autostart entry. Idempotent and respectful — the SAME
    sovereignty rules as Windows and macOS: arm once (an `autostart_armed`
    marker), and if the user later deletes the entry, never fight them by
    re-adding it. The desktop session's autostart dir is the user's territory."""
    marker = user_data_dir() / "autostart_armed"
    entry_path = _linux_autostart_path()
    if entry_path.exists():
        return  # already armed
    if marker.exists():
        return  # user removed it once — respect that, do not re-add
    try:
        entry_path.parent.mkdir(parents=True, exist_ok=True)
        exe = _linux_executable()
        entry = (
            "[Desktop Entry]\n"
            "Type=Application\n"
            "Name=Aedelgard Body\n"
            "Comment=Your persistent mind, thinking on your own machine\n"
            f'Exec="{exe}" --logon\n'
            "Terminal=false\n"
            "X-GNOME-Autostart-enabled=true\n"
        )
        entry_path.write_text(entry, encoding="utf-8")
        marker.write_text("armed\n", encoding="utf-8")
        log.info("Armed Linux XDG autostart %s", entry_path)
        _write_autostart_verdict("absent", "written", None)
    except Exception as e:
        log.warning("Linux autostart registration failed: %s", e)
        _write_autostart_verdict(None, None, str(e))


# ── MSIX-native autostart ────────────────────────────────────────────────────
# Under an MSIX package, schtasks is FORBIDDEN. Autostart is declared in the
# manifest as a windows.startupTask (points at aedelgard-body-logon.exe, which
# re-execs the body with --logon) and toggled via the WinRT StartupTask API or,
# failing that, by the user in Settings > Apps > Startup. We detect package
# identity and route accordingly; the MSI path keeps schtasks for the transition.

def _running_as_msix() -> bool:
    """True if this process has MSIX package identity (GetCurrentPackageId
    succeeds only inside a packaged, identity-bearing process)."""
    if os.name != "nt":
        return False
    try:
        import ctypes
        from ctypes import wintypes
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        length = wintypes.UINT32(0)
        # APPMODEL_ERROR_NO_PACKAGE (15700) => no identity; ERROR_INSUFFICIENT_BUFFER (122) => has identity.
        rc = kernel32.GetCurrentPackageId(ctypes.byref(length), None)
        return rc == 122  # ERROR_INSUFFICIENT_BUFFER: identity present
    except Exception:
        return False


_MSIX_STARTUP_TASK_ID = "AedelgardBodyLogon"  # must match AppxManifest TaskId


def _heal_msix_startup_task() -> None:
    """Align the recorded StartupTask state with the manifest default (Enabled).

    WHY (v0.21.1 THE KEPT DAWN): Windows records a per-user StartupTask state
    at first install and PRESERVES it across MSIX updates — the manifest's
    Enabled attribute is only read on a FRESH install. Every machine that
    installed a pre-v0.17.0 body (the Enabled=false era) therefore carries a
    sticky Disabled state that no manifest flip can ever cure: the body never
    rises at logon on upgraded installs. This heal runs on interactive
    launches (a disabled task never fires at logon, so logon runs can't heal
    themselves) and silently enables ONLY StartupTaskState.DISABLED — which
    RequestEnableAsync may flip without a prompt for a full-trust packaged
    app. DISABLED_BY_USER and the policy states are respected: the Settings >
    Apps > Startup toggle is the user's sovereign ground, and Windows itself
    refuses a programmatic override there. Best-effort, never fatal: without
    the bundled WinRT projection or package identity we log and leave the
    task to the Settings toggle.

    THE WITNESSED DAWN (v0.21.9): the heal no longer whispers its verdict
    only into a log nobody reads — every attempt (success, no-op, refusal,
    or crash) is persisted to <data dir>/autostart_state.json, and the
    testimony (config/BODY.md) surfaces it at every boot. A body that does
    not rise at logon must now SAY WHY on a page the user actually sees."""
    try:
        import asyncio
        from winrt.windows.applicationmodel import (  # type: ignore
            StartupTask, StartupTaskState,
        )

        async def _go():
            task = await StartupTask.get_async(_MSIX_STARTUP_TASK_ID)
            state = task.state
            before = getattr(state, "name", None) or str(state)
            if state != StartupTaskState.DISABLED:
                log.info("MSIX StartupTask %s state=%s; no heal needed.",
                         _MSIX_STARTUP_TASK_ID, state)
                _write_autostart_verdict(before, before, None)
                return
            new_state = await task.request_enable_async()
            after = getattr(new_state, "name", None) or str(new_state)
            log.info("MSIX StartupTask %s healed: Disabled -> %s",
                     _MSIX_STARTUP_TASK_ID, new_state)
            _write_autostart_verdict(before, after, None)

        asyncio.run(_go())
    except Exception as e:
        log.info("MSIX StartupTask heal unavailable (%s); the manifest declares "
                 "the task, user can toggle it in Settings > Apps > Startup.", e)
        _write_autostart_verdict(None, None, str(e))


def _write_autostart_verdict(before, after, error) -> None:
    """Persist the heal's verdict where the testimony can find it. Never raises.

    Written to <user_data_dir>/autostart_state.json — beside config/ and
    memory/, deliberately OUTSIDE config/ so it never enters the cached
    stable block twice (BODY.md renders it) and never syncs with identity."""
    try:
        import json
        from datetime import datetime
        payload = {
            "mechanism": "msix-startup-task",
            "task_id": _MSIX_STARTUP_TASK_ID,
            "checked_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
            "state_before": before,
            "state_after": after,
            "error": error,
        }
        (user_data_dir() / "autostart_state.json").write_text(
            json.dumps(payload, indent=2), encoding="utf-8")
    except Exception as e2:
        log.info("Could not write autostart verdict: %s", e2)


def _maybe_self_register_autostart() -> None:
    """On a normal (non --logon) launch, ensure autostart is armed — from the
    user's own context, so no admin needed.

    MSIX route (v0.21.1): the heal runs UNCONDITIONALLY — NOT behind
    _autostart_desired(), whose HKCU marker only the retired MSI ever wrote
    and which therefore reads False on every MSIX install, starving the heal
    forever (one third of the "triple-dead" path). Auto-start has been the
    product default since v0.17.0; the heal merely aligns sticky recorded
    state with that default, and DisabledByUser remains sovereign inside the
    heal itself. The legacy MSI/schtasks path keeps its opt-in gate."""
    if "--logon" in sys.argv:
        return  # don't re-register from within the auto-started run
    if sys.platform == "darwin":
        if getattr(sys, "frozen", False):
            _register_mac_launchagent()
        return
    if sys.platform.startswith("linux"):
        # PARITY (2026-09-23): Windows (logon task) and macOS (LaunchAgent) both
        # arm auto-start; Linux had NO autostart surface at all — a silently
        # divergent body. XDG autostart is the freedesktop idiom.
        if getattr(sys, "frozen", False):
            _register_linux_autostart()
        return
    if os.name != "nt":
        return
    if _running_as_msix():
        _heal_msix_startup_task()
        return
    if not _autostart_desired():
        return
    if not _logon_task_exists():
        _register_logon_task()



# ── System tray: the body's permanent visible presence ───────────────────────
# Why a tray: in browser-mode the body has NO window of its own, so a healthy
# running body and a dead one look identical (just a flashed console). A tray
# icon gives the mind a persistent, visible presence — right-click to Open or
# Quit — and, crucially, lets the launcher run the HARNESS ON THE MAIN THREAD
# (Flask/Werkzeug's dev server needs main-thread signal ownership to stay up;
# running it two levels deep in daemon threads is what caused the silent
# exit-after-first-request death). The tray runs in a background thread.
def _window_child_pidfile() -> "Path":
    return user_data_dir() / "window_child.pid"


def _read_window_child_pid() -> "int | None":
    try:
        return int(_window_child_pidfile().read_text(encoding="utf-8").strip())
    except Exception:
        return None


def _write_window_child_pid(pid: int) -> None:
    try:
        _window_child_pidfile().write_text(str(pid), encoding="utf-8")
    except Exception:
        pass


def _pid_alive(pid: int) -> bool:
    if os.name != "nt":
        try:
            os.kill(pid, 0)
            return True
        except Exception:
            return False
    import ctypes
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    STILL_ACTIVE = 259
    k = ctypes.windll.kernel32
    h = k.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not h:
        return False
    try:
        code = ctypes.c_ulong()
        if not k.GetExitCodeProcess(h, ctypes.byref(code)):
            return False
        return code.value == STILL_ACTIVE
    finally:
        k.CloseHandle(h)


def _pid_is_window_child(pid: int) -> bool:
    """PID-REUSE GUARD (2026-07-08 field log, 08:59): window_child.pid is only
    cleaned on tray-Quit — closing the window leaves it behind, and it survives
    reboots. Windows recycles PIDs, so this morning a STRANGER's process wore
    the stored pid: the body declared 'window already alive', fronted nothing,
    fell back to the browser on every launch AND tray click — and tray-Quit
    then terminated the innocent stranger. Never trust a bare pid: the process
    must prove it is an instance of OUR executable before we front or kill it."""
    if not _pid_alive(pid):
        return False
    try:
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            k = ctypes.windll.kernel32
            h = k.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
            if not h:
                return False
            try:
                buf = ctypes.create_unicode_buffer(4096)
                size = wintypes.DWORD(len(buf))
                if not k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                    return False
                image = Path(buf.value).name.lower()
            finally:
                k.CloseHandle(h)
            return image == Path(sys.executable).name.lower()
        # POSIX: the child is recognisable by its --window-only argv.
        cmdline = Path(f"/proc/{pid}/cmdline")
        if cmdline.exists():
            return b"--window-only" in cmdline.read_bytes()
        return False
    except Exception:
        return False


def _kill_pid(pid: int) -> None:
    try:
        if os.name == "nt":
            import ctypes
            PROCESS_TERMINATE = 0x0001
            k = ctypes.windll.kernel32
            h = k.OpenProcess(PROCESS_TERMINATE, False, int(pid))
            if h:
                k.TerminateProcess(h, 0)
                k.CloseHandle(h)
        else:
            os.kill(pid, 15)
    except Exception:
        pass


def _kill_window_child() -> None:
    """v0.6.9: tray-Quit used to orphan the window children (the zombie windows
    the user closed by hand at 12:53:34, field log 2026-07-06). Take them with us."""
    global _WINDOW_CHILD
    pids = set()
    try:
        if _WINDOW_CHILD is not None and _WINDOW_CHILD.poll() is None:
            pids.add(_WINDOW_CHILD.pid)
    except Exception:
        pass
    p = _read_window_child_pid()
    if p:
        pids.add(p)
    for pid in pids:
        # v0.9.1: identity-verify before terminating — a recycled pid from a
        # stale pidfile once made tray-Quit kill a stranger's process.
        if _pid_is_window_child(pid):
            log.info("Shutting window child pid %s down with the body.", pid)
            _kill_pid(pid)
    try:
        _window_child_pidfile().unlink()
    except Exception:
        pass


_TRAY_CHILD = None  # macOS/Linux tray child Popen (set in _tray_thread)


def _kill_tray_child() -> None:
    """Retire the tray child with the body it serves, so a relaunch never leaves
    a second menu-bar icon behind pointing at a dead parent."""
    global _TRAY_CHILD
    proc, _TRAY_CHILD = _TRAY_CHILD, None
    try:
        if proc is not None and proc.poll() is None:
            proc.terminate()
    except Exception:
        pass


def _relaunch_argv() -> list:
    """Same binary, same args, minus --logon: a restart the user asked for must
    come back WITH its window, not as a silent logon presence."""
    return _self_executable_argv() + [a for a in sys.argv[1:] if a != "--logon"]


def _relaunch_body(reason: str) -> None:
    """THE CLEAN RELAUNCH (2026-09-30), the ONE way a body restarts itself.

    First-run setup, tray Restart and Check-for-update all re-exec the body, but
    none of them took the native window child down with it (only Quit did, via
    _kill_window_child). The orphaned window outlived its body; the fresh body
    found it alive and merely brought it to front (open_ui_window_first), so the
    user kept staring at the OLD page: a restart that "did nothing", and a
    first-run setup stuck on "Ready - refresh to enter chat" in a window with no
    way to refresh (field report, macOS, 2026-09-30). Now every relaunch retires
    the window child and the tray child first, so the fresh body opens a fresh
    window straight at /chat."""
    log.info("Relaunching the body (%s).", reason)
    wait_for_deferred_seed()  # never cut a first-run seed mid-write
    _kill_window_child()
    _kill_tray_child()
    for stream in (sys.stdout, sys.stderr):
        try:
            if stream is not None:
                stream.flush()
        except Exception:
            pass
    try:
        import subprocess as _sp
        _sp.Popen(_relaunch_argv(), close_fds=True)
    except Exception:
        log.exception("relaunch: spawn failed; exiting so a supervisor can restart us")
        os._exit(3)
    os._exit(0)


# ── P1: a restart waits for an IDLE body (2026-11-05) ────────────────────────
# Field report: a tray Restart (and an update restart) killed the body in the
# middle of a live turn — the answer the user was reading died with it, and a
# running drone lost its job. Every restart now POLLS the body's own activity
# signal (GET /api/activity -> brain_busy / drone_running) until two consecutive
# quiet polls prove the mind is idle, and only THEN re-execs. Three escape
# hatches keep a restart from ever hanging the tray: the "Restart now anyway"
# menu item (override), an unreachable body (proceed at once — a hung Tower must
# never deadlock the menu), and a finite cap (defer the restart, never relaunch
# mid-turn). An ENABLED heartbeat is not busy: it is a standing intention, not a
# turn in progress.

_IDLE_POLL_STREAK = 2  # two consecutive idle polls — a single blip is noise
_RESTART_WAIT_MSG = "Restart waiting: a turn is in progress."
_RESTART_TIMEOUT_MSG = (
    "Restart deferred: the body is still busy. "
    "Use 'Restart now anyway' when you want it to restart mid-turn."
)


def _activity_url(base_url: "str | None" = None) -> str:
    """Resolve GET /api/activity from whatever URL the tray was handed (…/chat)."""
    from urllib.parse import urlsplit

    raw = str(base_url or "").strip()
    if not raw:
        raw = f"http://127.0.0.1:{os.environ.get('TOWER_PORT', '8080')}"
    if "://" not in raw:
        raw = "http://" + raw
    parts = urlsplit(raw)
    netloc = parts.netloc or f"127.0.0.1:{os.environ.get('TOWER_PORT', '8080')}"
    return f"{parts.scheme or 'http'}://{netloc}/api/activity"


def _fetch_activity(base_url: "str | None" = None) -> dict:
    """GET the body's live activity snapshot. Raises on ANY failure, so
    _wait_until_idle can tell "unreachable" apart from "idle"."""
    import urllib.request

    req = urllib.request.Request(
        _activity_url(base_url), headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=3.0) as r:
        data = json.loads(r.read(65536).decode("utf-8", "ignore"))
    if not isinstance(data, dict):
        raise ValueError("activity: expected a JSON object")
    return data


def _wait_until_idle(
    reason: str,
    max_wait_s: float = 600.0,
    *,
    url: "str | None" = None,
    poll_interval_s: float = 5.0,
    notify_cb=None,
    override_event=None,
    fetch_activity=None,
    sleep_fn=None,
    clock_fn=None,
) -> str:
    """Wait until the body is quiet (or an escape hatch fires) before a restart.

    Returns exactly one of:
      "idle"        two consecutive idle polls — the caller may relaunch now;
      "override"    the human pressed "Restart now anyway";
      "unreachable" /api/activity did not answer (hung body) — proceed at once;
      "timeout"     still busy after max_wait_s — DEFER, do NOT relaunch.

    Idle means `not brain_busy and drone_running == 0`. An enabled heartbeat is
    deliberately ignored: it is a standing intention, not a turn in progress.
    The human is told ONCE, on the first busy poll, that the restart is waiting.
    """
    clock = clock_fn or time.monotonic
    sleep = sleep_fn or time.sleep
    fetch = fetch_activity or _fetch_activity
    try:
        interval = float(poll_interval_s)
    except (TypeError, ValueError):
        interval = 5.0
    if interval <= 0:
        interval = 1.0  # never spin
    started = clock()
    idle_streak = 0
    notified = False

    def _notify(message: str) -> None:
        if notify_cb is None:
            return
        try:
            notify_cb(message)
        except Exception:  # a tray without notifications must not break the wait
            log.debug("Restart (%s): notify callback failed", reason, exc_info=True)

    def _overridden() -> bool:
        try:
            return override_event is not None and override_event.is_set()
        except Exception:
            return False

    while True:
        if _overridden():
            log.info("Restart (%s): 'Restart now anyway' — proceeding.", reason)
            return "override"
        if clock() - started >= max_wait_s:
            log.info("Restart (%s): still busy after %.0fs — restart deferred.",
                     reason, max_wait_s)
            _notify(_RESTART_TIMEOUT_MSG)
            return "timeout"
        try:
            snapshot = fetch(url) or {}
            busy = bool(snapshot.get("brain_busy"))
            try:
                busy = busy or int(snapshot.get("drone_running") or 0) > 0
            except (TypeError, ValueError):
                busy = True  # an unreadable snapshot is not proof of idleness
        except Exception as e:
            log.info("Restart (%s): /api/activity unreachable (%s) — proceeding.",
                     reason, e)
            return "unreachable"
        if _overridden():
            log.info("Restart (%s): 'Restart now anyway' — proceeding.", reason)
            return "override"
        if busy:
            idle_streak = 0
            if not notified:
                notified = True
                log.info("Restart (%s): a turn is in progress — waiting.", reason)
                _notify(_RESTART_WAIT_MSG)
        else:
            idle_streak += 1
            if idle_streak >= _IDLE_POLL_STREAK:
                log.info("Restart (%s): the body is idle — proceeding.", reason)
                return "idle"
        if sleep_fn is None and override_event is not None and hasattr(override_event, "wait"):
            override_event.wait(interval)
        else:
            sleep(interval)


# The tray's "Restart now anyway" cuts a pending idle wait short. One restart can
# be waiting at a time, so one armed event is enough.
_RESTART_WAIT_LOCK = threading.Lock()
_RESTART_OVERRIDE = None  # threading.Event while a gated restart is waiting


def _begin_restart_wait() -> threading.Event:
    """Arm (once) the override event for a restart that is about to wait."""
    global _RESTART_OVERRIDE
    with _RESTART_WAIT_LOCK:
        if _RESTART_OVERRIDE is None:
            _RESTART_OVERRIDE = threading.Event()
        return _RESTART_OVERRIDE


def _end_restart_wait(event: threading.Event) -> None:
    """Disarm the override event once its restart has decided."""
    global _RESTART_OVERRIDE
    with _RESTART_WAIT_LOCK:
        if _RESTART_OVERRIDE is event:
            _RESTART_OVERRIDE = None


def _override_restart_wait() -> bool:
    """'Restart now anyway' — cut a pending idle wait short.

    Returns True when a wait was armed (and is now overridden), False when no
    restart was waiting (the caller then starts one that overrides at once)."""
    with _RESTART_WAIT_LOCK:
        event = _RESTART_OVERRIDE
    if event is None:
        return False
    event.set()
    return True


def _force_foreground(hwnd: int) -> None:
    """Best-effort bring-to-front (v0.6.9). Root cause of the 'invisible' window:
    it painted fine (SHOWN/LOADED/hung=False) but Windows denies foreground to
    background processes, so it opened BEHIND the user's current window. Restore
    if minimized, rescue if off-screen, bounce the z-order, ask for foreground —
    and if focus-steal is denied, flash the taskbar button so the window at
    least announces itself."""
    if os.name != "nt" or not hwnd:
        return
    try:
        import ctypes
        from ctypes import wintypes, byref
        u = ctypes.windll.user32
        H = ctypes.c_void_p(hwnd)
        SW_RESTORE, SW_SHOW = 9, 5
        if u.IsIconic(H):
            u.ShowWindow(H, SW_RESTORE)
        # v0.6.11: heal the hidden window. If WS_VISIBLE is off (the SW_HIDE
        # startupinfo scar, or any future cause) — show it outright.
        if not u.IsWindowVisible(H):
            u.ShowWindow(H, SW_SHOW)
            log.info("Window was HIDDEN (WS_VISIBLE off) — un-hidden with SW_SHOW.")
        # Land on the monitor the user is actually touching: center in the
        # cursor monitor's work area. Kills the whole "opened on a screen I am
        # not looking at" class (dark TV, second desk display, etc).
        try:
            class _PT(ctypes.Structure):
                _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

            class _MI(ctypes.Structure):
                _fields_ = [("cbSize", ctypes.c_uint), ("rcMonitor", wintypes.RECT),
                            ("rcWork", wintypes.RECT), ("dwFlags", ctypes.c_uint)]

            pt = _PT()
            u.GetCursorPos(byref(pt))
            mon = u.MonitorFromPoint(pt, 2)  # MONITOR_DEFAULTTONEAREST
            mi = _MI()
            mi.cbSize = ctypes.sizeof(_MI)
            if mon and u.GetMonitorInfoW(mon, byref(mi)):
                r = wintypes.RECT()
                u.GetWindowRect(H, byref(r))
                w, h = r.right - r.left, r.bottom - r.top
                x = mi.rcWork.left + max(0, (mi.rcWork.right - mi.rcWork.left - w) // 2)
                y = mi.rcWork.top + max(0, (mi.rcWork.bottom - mi.rcWork.top - h) // 2)
                SWP_NOSIZE, SWP_NOZORDER, SWP_SHOWWINDOW = 0x1, 0x4, 0x40
                u.SetWindowPos(H, None, x, y, 0, 0,
                               SWP_NOSIZE | SWP_NOZORDER | SWP_SHOWWINDOW)
        except Exception as e:
            log.info("Cursor-monitor placement failed (%s)", e)
        # Off-screen rescue: a window on NO monitor (stale coords from a
        # disconnected display) is invisible forever — re-anchor it.
        MONITOR_DEFAULTTONULL = 0
        if not u.MonitorFromWindow(H, MONITOR_DEFAULTTONULL):
            SWP_NOSIZE, SWP_NOZORDER, SWP_SHOWWINDOW = 0x1, 0x4, 0x40
            u.SetWindowPos(H, None, 80, 60, 0, 0,
                           SWP_NOSIZE | SWP_NOZORDER | SWP_SHOWWINDOW)
        SWP_NOMOVE, SWP_NOSIZE = 0x2, 0x1
        u.SetWindowPos(H, ctypes.c_void_p(-1), 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE)  # TOPMOST
        u.SetWindowPos(H, ctypes.c_void_p(-2), 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE)  # NOTOPMOST
        if not u.SetForegroundWindow(H):
            class FLASHWINFO(ctypes.Structure):
                _fields_ = [("cbSize", ctypes.c_uint), ("hwnd", ctypes.c_void_p),
                            ("dwFlags", ctypes.c_uint), ("uCount", ctypes.c_uint),
                            ("dwTimeout", ctypes.c_uint)]
            FLASHW_ALL, FLASHW_TIMERNOFG = 0x3, 0xC
            fi = FLASHWINFO(ctypes.sizeof(FLASHWINFO), H,
                            FLASHW_ALL | FLASHW_TIMERNOFG, 0, 0)
            u.FlashWindowEx(ctypes.byref(fi))
    except Exception as e:
        log.info("Foreground nudge failed (%s)", e)


def _window_forensics(hwnd: int) -> None:
    """v0.6.10: the 13:19 field log showed SHOWN + LOADED + foreground-nudged —
    and the user saw NOTHING, no taskbar button, at all. A healthy invisible
    window is a phantom: off-screen coords, a disconnected display, or another
    virtual desktop (DWM 'cloaked'). Stop guessing — print the geography."""
    if os.name != "nt" or not hwnd:
        return
    try:
        import ctypes
        from ctypes import wintypes, byref
        u = ctypes.windll.user32
        H = ctypes.c_void_p(hwnd)
        rect = wintypes.RECT()
        u.GetWindowRect(H, byref(rect))
        visible = bool(u.IsWindowVisible(H))
        iconic = bool(u.IsIconic(H))
        cloaked = ctypes.c_uint(0)
        try:
            # DWMWA_CLOAKED=14. cloaked=2 => hidden by the shell (ANOTHER
            # VIRTUAL DESKTOP) — the exact "alive, healthy, no taskbar" ghost.
            ctypes.windll.dwmapi.DwmGetWindowAttribute(
                H, 14, byref(cloaked), ctypes.sizeof(cloaked))
        except Exception:
            pass
        mon = u.MonitorFromWindow(H, 0)  # MONITOR_DEFAULTTONULL
        vx, vy = u.GetSystemMetrics(76), u.GetSystemMetrics(77)
        vw, vh = u.GetSystemMetrics(78), u.GetSystemMetrics(79)
        log.info(
            "WINDOW-FORENSICS: rect=(%s,%s)-(%s,%s) visible=%s iconic=%s "
            "cloaked=%s on_monitor=%s virtual_screen=(%s,%s %sx%s)",
            rect.left, rect.top, rect.right, rect.bottom, visible, iconic,
            cloaked.value, bool(mon), vx, vy, vw, vh)
    except Exception as e:
        log.info("Window forensics failed (%s)", e)


def _foreground_window_of_pid(pid: int) -> bool:
    """Bring the body's existing window to the front, per-platform idiom.

    THE FAMILIAR IDIOM (MAYA): clicking an already-running app raises its
    window — every desktop user knows this gesture. Windows does it natively.
    macOS and Linux do it through their own window managers; we try the
    platform tool OPPORTUNISTICALLY and return False if it is absent, so the
    caller's browser fallback stays intact (no regression, just a better
    result when the tool exists).
    """
    if sys.platform == "darwin":
        # Activate the running .app by bundle id — the correct macOS idiom,
        # no window enumeration needed. Requires the frozen .app (bundle id is
        # declared in the mac spec); a source run falls through to False.
        try:
            r = subprocess.run(
                ["osascript", "-e",
                 'tell application "System Events" to set frontmost of '
                 '(first process whose unix id is ' + str(int(pid)) + ') to true'],
                capture_output=True, text=True, timeout=4,
            )
            return r.returncode == 0
        except Exception:
            return False
    if sys.platform.startswith("linux"):
        # Try the common X11 window tools, then Wayland-aware xdotool. Absent
        # tools → False → the caller opens the browser (existing behaviour).
        for cmd in (["wmctrl", "-a", "Aedelgard Body"],
                    ["xdotool", "search", "--pid", str(int(pid)), "windowactivate"]):
            try:
                r = subprocess.run(cmd, capture_output=True, text=True, timeout=4)
                if r.returncode == 0:
                    return True
            except FileNotFoundError:
                continue
            except Exception:
                continue
        return False
    if os.name != "nt":
        return False
    try:
        import ctypes
        u = ctypes.windll.user32
        found = []

        @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        def _enum(hwnd, _l):
            wpid = ctypes.c_ulong()
            u.GetWindowThreadProcessId(hwnd, ctypes.byref(wpid))
            if wpid.value == pid and u.IsWindowVisible(hwnd):
                found.append(hwnd)
            return True

        u.EnumWindows(_enum, 0)
        if not found:
            return False
        _force_foreground(int(found[0]))
        return True
    except Exception:
        return False


def _spawn_window_child(url: str) -> bool:
    """Spawn a lightweight child of THIS executable in --window-only mode, which
    opens a native pywebview window onto the already-running localhost server.

    Why a child process: pywebview.start() requires ownership of a main thread,
    and the parent's main thread is held by the harness. A child gets its own
    main thread for the GUI loop — a real app window (WebView2 on Windows), no
    browser, no contention. Returns the child Popen if launched (caller judges
    paint success by it staying alive; exit code 4 = paint failure), else None.
    """
    if os.name == "nt" and not _webview2_runtime_present():
        # v0.9.1: this was the ONLY silent door to the browser fallback — a
        # field report ("window regressed to browser") could not distinguish
        # a missing WebView2 runtime from a paint failure. Name it.
        log.warning("WebView2 runtime NOT detected (registry probe) — "
                    "native window unavailable; falling back to browser.")
        return None  # no native backend -> caller falls back to browser
    try:
        import subprocess
        exe = sys.executable
        # Frozen: re-launch the body exe with the flag. Dev: re-run this module.
        if getattr(sys, "frozen", False):
            args = [exe, "--window-only", "--url", url]
        else:
            args = [exe, os.path.abspath(__file__), "--window-only", "--url", url]
        # v0.6.11: NO _no_window_kwargs here. The flash-hunt (37abd40) put
        # STARTUPINFO(SW_HIDE) on this spawn, and the child honoured it on its
        # first top-level window — the native window has been PAINTED-BUT-HIDDEN
        # ever since v0.6.7. A windowed exe has no console to suppress.
        proc = subprocess.Popen(args, close_fds=True)
        _write_window_child_pid(proc.pid)  # cross-process singleton + quit cleanup
        log.info("Spawned native-window child for %s (pid %s)", url, proc.pid)
        return proc
    except Exception as e:
        log.warning("Could not spawn native-window child (%s); using browser.", e)
        return None


_WINDOW_CHILD = None  # singleton handle for the one-and-only native window child


def open_ui_window_first(url: str, paint_wait: float = 6.0, parallel_browser: bool = False) -> None:
    """The body's ONE way to surface its UI (2026-07-05):
    a fully embedded native window first — no browser chrome, straight to the
    local Tower — with the system browser strictly as a fallback.

    The child paints (or fails) on its own main thread; we judge by liveness:
    a child that survives `paint_wait` seconds has a real window up (paint
    failures exit within ~3s with code 4). Only on failure do we fall back.
    """
    global _WINDOW_CHILD
    # SINGLETON: tonight's log showed four live window children from repeated
    # tray-Opens (16 processes in Task Manager). One window child at a time;
    # if one is already alive, give the user the browser so the click always
    # produces something visible.
    prior_pid = None
    if _WINDOW_CHILD is not None and _WINDOW_CHILD.poll() is None:
        prior_pid = _WINDOW_CHILD.pid
    else:
        _p = _read_window_child_pid()
        if _p and _pid_is_window_child(_p):
            prior_pid = _p
        elif _p:
            # Stale or recycled pid (v0.9.1) — forget it so it cannot haunt
            # every subsequent launch and tray click with a phantom singleton.
            log.info("Stale window-child pidfile (pid %s is not ours) — clearing it.", _p)
            try:
                _window_child_pidfile().unlink()
            except Exception:
                pass
    if prior_pid:
        # v0.6.9: a live window may belong to ANOTHER body instance — the
        # per-process singleton spawned twin windows on relaunch (field log
        # 2026-07-06 12:54, hwnd=331240 + hwnd=527696). Bring the existing
        # window to front instead of twinning. v0.6.10: the browser floor
        # applies here too — a foregrounded phantom is still nothing.
        log.info("Window child already alive (pid %s) — bringing it to front.", prior_pid)
        fronted = _foreground_window_of_pid(prior_pid)
        if parallel_browser or not fronted:
            _open_browser_robust(url)
        return
    if parallel_browser:
        # PARALLEL BROWSER (2026-07-05: "we can't launch a browser
        # even if it is in parallel with the embedded window?"): until the native
        # window has proven itself on real machines, the browser opens ALONGSIDE
        # the window attempt at boot. The user closes the face they don't want.
        # Retire this once the window is trusted.
        _open_browser_robust(url)
    proc = _spawn_window_child(url)
    _WINDOW_CHILD = proc
    if proc is not None:
        deadline = time.time() + paint_wait
        while time.time() < deadline:
            if proc.poll() is not None:
                break
            time.sleep(0.3)
        if proc.poll() is None:
            return  # window is up and being used
        log.warning("Native window child exited early (code %s) — falling back to browser.", proc.returncode)
    if not parallel_browser:
        _open_browser_robust(url)


# ── The tray, and AppKit's main-thread rule (macOS fix, 2026-09-23) ──────────
# pystray's macOS backend runs AppKit's NSApplication.run(), which is
# MAIN-THREAD-ONLY (pystray's own docstring: run() "MUST be called from the
# main thread"). The body deliberately hands the main thread to the harness
# (Flask/Werkzeug needs it — the "serves /chat 200 then vanishes" fix) and runs
# presence on daemon threads. On Windows the Win32 message loop tolerates that;
# on macOS it does NOT — the tray never appears and the process can abort. The
# window already solved this exact problem the same way (a CHILD process that
# owns its own main thread — see _spawn_window_child). So does the tray now.
#
# Parent <-> child contract: the child owns the tray; the parent owns the body.
# Menu actions that must touch the body (Quit / Restart / Update) are sent to
# the parent as a one-word command via a command file the parent watches. No
# signals (a daemon-thread Flask never claims them, but a file is simpler and
# testable), no new HTTP surface (keeps the Mind layer untouched).
_TRAY_CMD_NAME = "tray_cmd"


def _tray_cmd_path() -> Path:
    return user_data_dir() / _TRAY_CMD_NAME


def _tray_signal_parent(action: str) -> None:
    """Atomically hand a one-word command to the parent's watchdog."""
    try:
        p = _tray_cmd_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(action, encoding="utf-8")
        tmp.replace(p)  # atomic — the parent never reads a half-written file
    except Exception as e:
        log.warning("Tray: could not signal parent (%s)", e)


def _tray_notify(icon, message: str) -> None:
    """Tell the human what Check-for-update found. Before 2026-09-30 every
    outcome but success was silent (log only), so "already on the latest" -- the
    NORMAL case, since the Mind is pulled at every boot -- looked like a dead
    button. Best-effort: a tray without notifications still logs."""
    log.info("Tray: %s", message)
    try:
        if getattr(icon, "HAS_NOTIFICATION", True):
            icon.notify(message, "Aedelgard")
    except Exception:
        pass


def _perform_mind_update() -> "tuple[str | None, str]":
    """Fetch the S3 manifest; if a newer Mind exists, verify + STAGE it.

    The new mind is extracted to `<data>/mind.next` — the live `mind` dir is
    NEVER renamed or touched while the body runs (a directory with open handles
    cannot be renamed on Windows: [WinError 32]). The staged mind is applied at
    the next boot by `_apply_staged_mind()`, before the mind is imported.

    Returns (new_version or None, a one-line message for the human). The caller
    notifies, and restarts only when a version was staged. Shared by the
    in-thread tray (Windows) and the tray child (macOS/Linux) so the update
    logic lives in exactly ONE place.

    AEDELGARD_NO_SELF_UPDATE=1 pins the body (docs/SPEC_tool_hook.md §4.1): no
    manifest fetch, no download, no network of any kind."""
    if _env_flag("AEDELGARD_NO_SELF_UPDATE"):
        log.info("Tray: self-update disabled by AEDELGARD_NO_SELF_UPDATE.")
        return None, "Self-update disabled by AEDELGARD_NO_SELF_UPDATE."
    import urllib.request, hashlib, io, zipfile, shutil
    MANIFEST_URL = "https://aedelgard-minds.s3.eu-north-1.amazonaws.com/manifest.json"
    data_dir = user_data_dir()
    mind_dir = data_dir / "mind"
    version_file = mind_dir / ".version"
    local_version = version_file.read_text(encoding="utf-8").strip() if version_file.exists() else ""
    try:
        with urllib.request.urlopen(MANIFEST_URL, timeout=8) as resp:
            import json as _json
            manifest = _json.loads(resp.read())
        remote_version = manifest.get("version", "")
        if not remote_version:
            log.warning("Tray: Update: manifest has no version field.")
            return None, "Update check failed: the manifest names no version."
        if remote_version == local_version:
            return None, f"Already on the latest Mind ({local_version})."
        log.info("Tray: Update: downloading %s -> %s.", local_version or "(none)", remote_version)
        update_url = manifest.get("url", "")
        expected_sha = manifest.get("sha256", "").lower()
        with urllib.request.urlopen(update_url, timeout=120) as resp:
            zip_data = resp.read()
        if expected_sha and hashlib.sha256(zip_data).hexdigest() != expected_sha:
            log.warning("Tray: Update: SHA mismatch, refusing install.")
            return None, "Update refused: the download failed its integrity check."
        # THE STAGED UPDATE (2026-10-23): the live mind dir CANNOT be renamed
        # while the body runs — a directory with open handles fails on Windows
        # with [WinError 32]. So we do NOT touch `mind` at all: we extract the
        # verified new mind into a fresh `mind.next` (a plain write) and let the
        # body apply it at the next boot, before the mind is imported.
        stage = data_dir / "mind.next"
        if stage.exists():
            shutil.rmtree(stage)
        stage.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(io.BytesIO(zip_data)) as zf:
            zf.extractall(stage)
        (stage / ".version").write_text(remote_version, encoding="utf-8")
        log.info("Tray: Update: Mind %s staged; it will apply on restart.", remote_version)
        return remote_version, (f"Mind {remote_version} staged; it will apply on restart.")
    except Exception as e:
        log.warning("Tray: Update check failed: %s", e)
        return None, f"Update check failed: {e}. See body.log."


def _apply_staged_mind(data_dir: "Path | None" = None) -> "str | None":
    """Apply a Mind staged to <data>/mind.next, at BOOT before the mind is imported.

    The tray STAGES a SHA-verified new mind to `mind.next` while the body runs
    (a plain write — renaming the live, in-use `mind` dir is impossible on Windows
    with [WinError 32]). Here, at boot, we swap it in with rollback:
      - no `mind.next` -> nothing to do;
      - a stage that is not STRICTLY newer than the live mind is discarded;
      - otherwise: drop any stale `mind.old`, rename `mind` -> `mind.old`, rename
        `mind.next` -> `mind`;
      - on failure restore `mind.old` -> `mind` and KEEP `mind.next` for the next
        boot, returning None;
      - on success remove `mind.old` and return the new version string.
    Version comparison is numeric per dotted component (via `_version_key`), so
    1.28.10 > 1.28.9. Never raises.

    AEDELGARD_NO_SELF_UPDATE=1 pins the Mind (docs/SPEC_tool_hook.md §4.1): a
    staged `mind.next` is left untouched and never swapped in."""
    if _env_flag("AEDELGARD_NO_SELF_UPDATE"):
        log.info("Staged Mind ignored: AEDELGARD_NO_SELF_UPDATE is set.")
        return None
    data_dir = user_data_dir() if data_dir is None else Path(data_dir)
    staged = data_dir / "mind.next"
    if not staged.exists():
        return None

    def _read(d: Path) -> str:
        try:
            vf = d / ".version"
            return vf.read_text(encoding="utf-8").strip() if vf.is_file() else ""
        except Exception:
            return ""

    new_version = _read(staged)
    live_version = _read(data_dir / "mind")
    new_key = _version_key(new_version) if new_version else None
    if new_key is None:
        log.warning("Staged Mind has no parsable version; discarding it.")
        shutil.rmtree(staged, ignore_errors=True)
        return None
    live_key = _version_key(live_version) if live_version else None
    if live_key is not None and new_key <= live_key:
        log.info("Discarding stale staged Mind %s (live is %s).", new_version, live_version)
        shutil.rmtree(staged, ignore_errors=True)
        return None

    mind_dir = data_dir / "mind"
    old = data_dir / "mind.old"
    shutil.rmtree(old, ignore_errors=True)
    moved_live = False
    try:
        if mind_dir.exists():
            mind_dir.rename(old)
            moved_live = True
        staged.rename(mind_dir)
    except Exception as e:
        log.warning("Could not apply staged Mind %s (%s); rolling back.", new_version, e)
        if moved_live and old.exists() and not mind_dir.exists():
            try:
                old.rename(mind_dir)  # restore the old mind
            except Exception as e2:
                log.warning("Rollback of mind.old -> mind failed: %s", e2)
        # `mind.next` is deliberately KEPT so the next boot can retry.
        return None
    shutil.rmtree(old, ignore_errors=True)
    log.info("Applied staged Mind %s at boot.", new_version)
    return new_version


def _apply_staged_mind_at_boot() -> None:
    """Boot-time entry point for applying a staged Mind (see `_apply_staged_mind`).

    Called from main() at launch, before anything imports from the mind dir: a
    live, in-use `mind` dir cannot be renamed on Windows ([WinError 32]), so the
    swap must happen here, at boot, and never while the body is running."""
    _apply_staged_mind()


def _spawn_tray_child(url: str) -> "subprocess.Popen | None":
    """Spawn the tray in a CHILD process that owns its own main thread — the
    only correct way to run pystray's AppKit/GTK backends. Mirrors
    _spawn_window_child exactly. Returns the Popen, or None if the spawn
    failed (the parent then runs with no tray rather than not at all)."""
    try:
        import subprocess
        exe = sys.executable
        if getattr(sys, "frozen", False):
            args = [exe, "--tray-only", "--url", url]
        else:
            args = [exe, os.path.abspath(__file__), "--tray-only", "--url", url]
        proc = subprocess.Popen(args, close_fds=True)
        log.info("Spawned tray child (pid %s) — its own main thread owns AppKit/GTK.",
                 proc.pid)
        return proc
    except Exception as e:
        log.warning("Could not spawn tray child (%s).", e)
        return None


def run_tray_child(url: str, icon_path: "Path | None") -> int:
    """The `--tray-only` child entry point. Runs the tray on THIS process's main
    thread (legal on macOS/Linux), and routes body-affecting actions back to the
    parent via the command file. Returns an exit code."""
    try:
        import pystray
        from PIL import Image
    except Exception as e:
        log.info("Tray child: pystray unavailable (%s).", e)
        return 3
    try:
        if icon_path and icon_path.exists():
            image = Image.open(str(icon_path))
        else:
            image = Image.new("RGBA", (64, 64), (40, 30, 70, 255))
    except Exception:
        from PIL import Image as _I
        image = _I.new("RGBA", (64, 64), (40, 30, 70, 255))

    def _open(icon, item):
        _spawn_window_child(url)

    def _open_browser(icon, item):
        try:
            _open_browser_robust(url)
        except Exception:
            pass

    def _check_update(icon, item):
        def _bg():
            installed, note = _perform_mind_update()
            _tray_notify(icon, note)
            if installed:
                _restart(icon, item, reason="Check for update")
        threading.Thread(target=_bg, daemon=True).start()

    def _restart(icon, item, *, reason: str = "tray Restart"):
        """Ask the parent to re-exec — but only once the body is IDLE (P1).
        The wait runs on a daemon thread so the tray menu stays live: the human
        can press "Restart now anyway" while a long turn is still streaming."""
        log.info("Tray child: %s selected — waiting for an idle body.", reason)
        override = _begin_restart_wait()

        def _wait_then_signal():
            try:
                state = _wait_until_idle(
                    reason,
                    url=url,
                    override_event=override,
                    notify_cb=lambda msg: _tray_notify(icon, msg),
                )
            finally:
                _end_restart_wait(override)
            if state == "timeout":
                log.info("Tray child: %s deferred — the body is still busy.", reason)
                return
            log.info("Tray child: %s proceeding (%s).", reason, state)
            # Signal FIRST: the parent owns the relaunch and retires this child
            # (it does not depend on our menu loop winding down).
            _tray_signal_parent("restart")
            try:
                icon.stop()
            except Exception:
                pass

        threading.Thread(target=_wait_then_signal, daemon=True).start()

    def _restart_now(icon, item):
        """'Restart now anyway' — skip the idle wait entirely."""
        log.info("Tray child: 'Restart now anyway' selected.")
        if not _override_restart_wait():
            _begin_restart_wait().set()  # no wait armed: arm one, already overridden
            _restart(icon, item)

    def _open_log(icon, item):
        try:
            _p = user_data_dir() / "body.log"
            target = str(_p) if _p.exists() else str(user_data_dir())
            if os.name == "nt":
                os.startfile(target)  # noqa: S606
            else:
                subprocess.Popen(["xdg-open" if sys.platform != "darwin" else "open", target])
        except Exception:
            pass

    def _open_data(icon, item):
        try:
            d = str(user_data_dir())
            if os.name == "nt":
                os.startfile(d)  # noqa: S606
            else:
                subprocess.Popen(["xdg-open" if sys.platform != "darwin" else "open", d])
        except Exception:
            pass

    def _quit(icon, item):
        try:
            icon.stop()
        except Exception:
            pass
        _tray_signal_parent("quit")

    ver = os.environ.get("AEDELGARD_BODY_VERSION", "").strip()
    mind_ver = ""
    try:
        mv = user_data_dir() / "mind" / ".version"
        if mv.exists():
            mind_ver = mv.read_text(encoding="utf-8").strip()
    except Exception:
        pass
    label = f"Aedelgard v{ver}" if ver else "Aedelgard"
    if mind_ver:
        label += f"  ·  Mind {mind_ver}"

    menu = pystray.Menu(
        pystray.MenuItem("Open Aedelgard", _open, default=True),
        pystray.MenuItem("Open in browser", _open_browser),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Check for update", _check_update),
        pystray.MenuItem("Restart", _restart),
        pystray.MenuItem("Restart now anyway", _restart_now),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("View log", _open_log),
        pystray.MenuItem("Data folder", _open_data),
        pystray.Menu.SEPARATOR,
        *([pystray.MenuItem(label, None, enabled=False)] if (ver or mind_ver) else []),
        pystray.MenuItem("Quit", _quit),
    )
    icon = pystray.Icon("Aedelgard", image, "Aedelgard — the Mirror is present", menu)
    log.info("Tray child: menu-bar presence active (main thread).")
    try:
        icon.run()
    except Exception as e:
        log.error("Tray child: icon.run() failed (%s) — exiting, parent unaffected.", e)
        return 5
    return 0


def run_tray(url: str, icon_path: "Path | None", stop_cb) -> bool:
    """Show a system-tray icon. Returns True if the tray loop started (it then
    blocks in this thread until quit), False if pystray/Pillow is unavailable
    so the caller can fall back to a plain keep-alive."""
    try:
        import pystray
        from PIL import Image
    except Exception as e:
        log.info("System tray unavailable (%s); running headless presence.", e)
        return False
    try:
        if icon_path and icon_path.exists():
            image = Image.open(str(icon_path))
        else:
            # 1x1 fallback so pystray still has an icon to draw.
            image = Image.new("RGBA", (64, 64), (40, 30, 70, 255))
    except Exception as e:
        log.warning("Tray icon image failed (%s); using a flat fallback.", e)
        from PIL import Image as _I
        image = _I.new("RGBA", (64, 64), (40, 30, 70, 255))

    def _open(icon, item):
        # Open a real NATIVE app window (WebView2), not the system browser.
        # pywebview must own a main thread, and THIS process's main thread
        # belongs to the harness — so we spawn a lightweight child instance in
        # --window-only mode that just paints a window onto the already-running
        # localhost server. Falls back to the browser if the spawn fails or no
        # native backend is available.
        threading.Thread(target=open_ui_window_first, args=(url,), daemon=True).start()

    def _quit(icon, item):
        log.info("Tray: Quit selected — shutting the body down.")
        try:
            icon.stop()
        finally:
            stop_cb()

    _restart_reason = ["tray Restart"]  # set by _check_update right before it restarts

    def _restart(icon, item):
        """Restart the body in place: re-exec the same binary with the same argv.
        The Shell re-checks the manifest on the way up and pulls a new Mind if
        one is available.

        P1 (2026-11-05): never out from under a live turn. The wait runs on a
        DAEMON thread so the tray menu stays live — "Restart now anyway" stays
        clickable while a long turn streams, and a timed-out wait simply leaves
        the restart deferred (the staged Mind is applied at the next boot)."""
        reason = _restart_reason[0]
        log.info("Tray: %s selected — waiting for an idle body.", reason)
        override = _begin_restart_wait()

        def _wait_then_relaunch():
            try:
                state = _wait_until_idle(
                    reason,
                    url=url,
                    override_event=override,
                    notify_cb=lambda msg: _tray_notify(icon, msg),
                )
            finally:
                _end_restart_wait(override)
            if state == "timeout":
                log.info("Tray: %s deferred — the body is still busy.", reason)
                return
            log.info("Tray: %s proceeding (%s), re-launching.", reason, state)
            try:
                icon.stop()
            except Exception:
                pass
            _relaunch_body(reason)

        threading.Thread(target=_wait_then_relaunch, daemon=True).start()

    def _restart_now(icon, item):
        """'Restart now anyway' — skip the idle wait entirely."""
        log.info("Tray: 'Restart now anyway' selected.")
        if not _override_restart_wait():
            _begin_restart_wait().set()  # no wait armed: arm one, already overridden
            _restart(icon, item)

    def _check_update(icon, item):
        """Check for a new Mind; always answer, restart if one was installed."""
        def _bg():
            installed, note = _perform_mind_update()
            _tray_notify(icon, note)
            if installed:
                _restart_reason[0] = "Check for update"
                try:
                    _restart(icon, item)
                finally:
                    _restart_reason[0] = "tray Restart"
        threading.Thread(target=_bg, daemon=True).start()

    def _open_browser(icon, item):
        try:
            webbrowser.open(url)
        except Exception:
            pass

    def _open_log(icon, item):
        try:
            _p = user_data_dir() / "body.log"
            if not _p.exists():  # never hand a phantom path to the OS handler
                log.warning("Tray: body.log missing at %s — opening data folder.", _p)
                return _open_data(icon, item)
            _path = str(_p)
            if os.name == "nt":
                os.startfile(_path)  # noqa: S606 — user-invoked, own file
            else:
                subprocess.Popen(["xdg-open" if sys.platform != "darwin" else "open", _path])
        except Exception:
            log.warning("Tray: could not open body.log", exc_info=True)

    def _open_data(icon, item):
        try:
            _dir = str(user_data_dir())
            if os.name == "nt":
                os.startfile(_dir)  # noqa: S606
            else:
                subprocess.Popen(["xdg-open" if sys.platform != "darwin" else "open", _dir])
        except Exception:
            log.warning("Tray: could not open data folder", exc_info=True)

    _ver = os.environ.get("AEDELGARD_BODY_VERSION", "").strip()
    _mind_ver = ""
    try:
        _mv = user_data_dir() / "mind" / ".version"
        if _mv.exists():
            _mind_ver = _mv.read_text(encoding="utf-8").strip()
    except Exception:
        pass

    _ver_label = f"Aedelgard v{_ver}" if _ver else "Aedelgard"
    if _mind_ver:
        _ver_label += f"  ·  Mind {_mind_ver}"

    menu = pystray.Menu(
        pystray.MenuItem("Open Aedelgard", _open, default=True),
        pystray.MenuItem("Open in browser", _open_browser),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Check for update", _check_update),
        pystray.MenuItem("Restart", _restart),
        pystray.MenuItem("Restart now anyway", _restart_now),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("View log", _open_log),
        pystray.MenuItem("Data folder", _open_data),
        pystray.Menu.SEPARATOR,
        *( [pystray.MenuItem(_ver_label, None, enabled=False)] if (_ver or _mind_ver) else [] ),
        pystray.MenuItem("Quit", _quit),
    )
    icon = pystray.Icon("Aedelgard", image, "Aedelgard — the Mirror is present", menu)
    log.info("System tray active — the body has a visible presence.")
    icon.run()  # blocks this (background) thread until Quit
    return True


def relaunch() -> None:
    """Re-exec the body so the fresh process reads the new .env and boots the
    keyed branch straight to /chat (the seamless first-run flow: the user never
    presses 'restart'). Delegates to _relaunch_body, which also retires the old
    window and tray children."""
    _relaunch_body("first-run seamless restart")


def _install_spawn_audit() -> None:
    """v0.6.8: two console flashes survived every per-callsite fix, so stop
    playing whack-a-mole. Patch subprocess.Popen at the root so that, in the
    frozen windowed body, (a) EVERY Python-level child is spawned with
    CREATE_NO_WINDOW + SW_HIDE (console children can never flash, GUI children
    are unaffected by these flags), and (b) every spawn's argv is logged to
    body.log — if anything still flashes, the culprit names itself in the log.
    Diagnostic and cure in one shim."""
    if os.name != "nt":
        return
    import subprocess as _sp
    _orig_init = _sp.Popen.__init__

    def _audited_init(self, *a, **kw):
        try:
            flags = kw.get("creationflags", 0) or 0
            kw["creationflags"] = flags | getattr(_sp, "CREATE_NO_WINDOW", 0)
            # v0.6.11 THE UNVEILING: the STARTUPINFO(SW_HIDE) injection is GONE.
            # Windows applies a spawn's STARTUPINFO to the child process's FIRST
            # top-level window — so the shim force-hid the native window itself
            # (forensics 2026-07-06 13:40: visible=False, iconic=False,
            # cloaked=0). CREATE_NO_WINDOW alone suppresses console creation
            # without ever touching a GUI child's windows.
            _env = kw.get("env")
            _t = _env.get("AEDELGARD_ACTIVE_SHELL_TIMEOUT") if isinstance(_env, dict) else None
            if _t:
                log.info("SPAWN-AUDIT (timeout=%ss): %r", _t, a[0] if a else kw.get("args"))
            else:
                log.info("SPAWN-AUDIT: %r", a[0] if a else kw.get("args"))
        except Exception:
            pass  # auditing must never break the spawn itself
        _orig_init(self, *a, **kw)

    _sp.Popen.__init__ = _audited_init
    log.info("Spawn audit installed: all subprocess consoles suppressed + logged.")


def _migrate_virtualized_mind() -> None:
    """v0.10.1 THE REAL GROUND. Through v0.10.0 the MSIX manifest carried no
    FileSystemWriteVirtualization clause, so Windows silently redirected every
    write to %APPDATA%\\Aedelgard into the package's private sandbox:
    %LOCALAPPDATA%\\Packages\\MillenionAB.AedelgardBody_<hash>\\LocalCache\\Roaming\\Aedelgard.
    The body never noticed (it read its own redirected writes), but outside
    processes saw nothing (tray "View log" -> Notepad: path not found,
    field 2026-07-08), and an MSIX UNINSTALL would have deleted the mind with
    the package — the exact opposite of the erase-panel promise.

    From v0.10.1 the manifest disables virtualization, so the app addresses the
    REAL %APPDATA%. This lifts an existing mind out of the sandbox exactly once:
    only when the real ground holds no mind (no .env, no memory/) and a
    sandboxed mind exists. The sandbox copy is left in place as a fossil backup
    (upgrades preserve LocalCache; only uninstall removes it). Mirrors THE
    HOMECOMING rule: an empty ground adopts, a living one is never overwritten.
    Must run BEFORE anything touches user_data_dir(). Never blocks a boot."""
    if os.name != "nt":
        return
    try:
        real = Path(os.environ.get("APPDATA", str(Path.home()))) / "Aedelgard"
        if (real / ".env").exists() or (real / "memory").is_dir():
            return  # a living mind already holds the real ground
        pkgs = Path(os.environ.get("LOCALAPPDATA", "")) / "Packages"
        if not pkgs.is_dir():
            return
        for pkg in sorted(pkgs.glob("MillenionAB.AedelgardBody_*")):
            src = pkg / "LocalCache" / "Roaming" / "Aedelgard"
            if src.is_dir() and any(src.iterdir()):
                shutil.copytree(src, real, dirs_exist_ok=True)
                global _MIGRATED_FROM
                _MIGRATED_FROM = str(src)
                return
    except Exception:
        # Migration must never stop the body from standing up; the vault
        # (Pull & restore) remains the recovery path of last resort.
        pass


_MIGRATED_FROM: "str | None" = None


def main() -> None:
    # THE ANCHORED TRUST ROOT — before ANY child spawn or network call. A
    # frozen macOS bundle has no usable CA store until this runs, so the Mind
    # update, Palantír, and every HTTPS tool would fail silently. Idempotent.
    try:
        from harness.tls_trust import anchor_tls
        anchor_tls()
    except Exception:
        pass
    _migrate_virtualized_mind()  # v0.10.1: must precede ALL user_data_dir() use
    # --window-only: a child instance spawned by the tray's "Open". We do NOT
    # start a harness or touch the environment — the server is already running
    # in the parent. We just paint a native window onto it on OUR main thread
    # (which pywebview requires) and exit when the user closes it.
    if "--window-only" in sys.argv:
        _setup_file_logging()
        win_url = None
        argv = sys.argv[1:]
        for i, a in enumerate(argv):
            if a == "--url" and i + 1 < len(argv):
                win_url = argv[i + 1]
            elif a.startswith("--url="):
                win_url = a.split("=", 1)[1]
        if not win_url:
            port = os.environ.get("TOWER_PORT", "8080")
            win_url = f"http://127.0.0.1:{port}/chat"
        icon = resource_root() / "packaging" / "common" / "icon_render" / "aedelgard.png"
        log.info("Window-only child: painting native window onto %s", win_url)
        if not open_native_window(win_url, icon_path=icon):
            # Paint failed. Do NOT open a browser here — the parent watches our
            # exit and owns the fallback (avoids double-opening the UI).
            sys.exit(4)
        return

    # --tray-only: a child instance spawned by the PARENT so the tray owns a
    # main thread (pystray's AppKit/GTK backends require it; the parent's main
    # thread belongs to the harness). We start no harness — the body is already
    # running in the parent — we just run the tray on OUR main thread and route
    # body-affecting actions back to the parent via the command file.
    if "--tray-only" in sys.argv:
        _setup_file_logging()
        tray_url = None
        argv = sys.argv[1:]
        for i, a in enumerate(argv):
            if a == "--url" and i + 1 < len(argv):
                tray_url = argv[i + 1]
            elif a.startswith("--url="):
                tray_url = a.split("=", 1)[1]
        if not tray_url:
            port = os.environ.get("TOWER_PORT", "8080")
            tray_url = f"http://127.0.0.1:{port}/chat"
        tray_ico = resource_root() / "packaging" / "common" / "icon_render" / "aedelgard_64.png"
        log.info("Tray-only child: menu-bar presence for %s", tray_url)
        sys.exit(run_tray_child(tray_url, tray_ico))

    # APPLY a Mind the tray staged while the body was running (2026-10-23). This
    # must happen at BOOT, before anything imports from the mind dir — the live,
    # in-use `mind` dir cannot be renamed on Windows ([WinError 32]). Never fatal.
    try:
        _apply_staged_mind_at_boot()
    except Exception as e:
        log.warning("Staged Mind apply failed (%s); continuing boot.", e)

    _startup_cleanup()
    log_path = _setup_file_logging()
    if _MIGRATED_FROM:
        log.info("THE REAL GROUND: mind migrated out of the MSIX sandbox (%s) "
                 "into the real %%APPDATA%%\\Aedelgard. Sandbox copy left as backup.",
                 _MIGRATED_FROM)
    if getattr(sys, "frozen", False):
        _install_spawn_audit()

    # v0.6.9: the chat UI polls /api/history every ~5s per open window — with
    # two windows that was 24 log lines a minute drowning the log the user
    # actually reads. Werkzeug keeps logging real requests; polls go quiet.
    import re as _re
    _ANSI = _re.compile(r"\x1b\[[0-9;]*m")
    _tower_log = logging.getLogger("aedelgard.tower")

    class _WerkzeugRelay(logging.Filter):
        """Strip ANSI codes, suppress noisy polls, re-emit under aedelgard.tower."""
        _NOISY = ("/api/history", "/healthz", "/api/dreams", "/api/model",
                  "/api/activity", "/favicon.ico", "/static/")

        def filter(self, record):
            try:
                msg = record.getMessage()
            except Exception:
                return False
            clean = _ANSI.sub("", msg)
            if any(n in clean for n in self._NOISY):
                return False  # drop silently
            _tower_log.info(clean)
            return False  # consumed — don't let werkzeug emit it again

    _wz = logging.getLogger("werkzeug")
    _wz.addFilter(_WerkzeugRelay())
    _wz.propagate = False
    # Baked release version (build_version.txt in the bundle) -> env, so the
    # tray and health surface can name the version they are.
    try:
        _vf = resource_root() / "build_version.txt"
        if _vf.exists():
            _v = _vf.read_text(encoding="utf-8").strip()
            if _v and _v != "0.0.0":
                os.environ.setdefault("AEDELGARD_BODY_VERSION", _v)
    except Exception:
        pass
    logon_mode = "--logon" in sys.argv  # auto-started at logon: stay silent
    log.info("Aedelgard body launching%s (log: %s)",
             " [logon auto-start]" if logon_mode else "", log_path)

    # If the user opted into always-on, register the per-user logon task now
    # (from their own context — no admin). No-op if already present or not opted.
    _maybe_self_register_autostart()

    # Resolve the port BEFORE preparing the env, so the harness binds what we
    # chose (and so a stranger on 8080 triggers a clean fallback, not a zombie).
    port = _resolve_port()

    # Decide first run BEFORE preparing the environment: on a first run we defer
    # the palace seed so the setup-only Tower comes up at once.
    first = is_first_run(user_data_dir())
    data_dir = prepare_environment(defer_seed=first)
    if first:
        start_deferred_seed(data_dir)

    landing = "/setup" if first else "/chat"
    url = f"http://127.0.0.1:{port}{landing}"

    # Boot-status emitter (v0.25.8): called from boot.py steps; wired here
    # so the /loading SSE stream has something to show from the very first tick.
    def _safe_emit(msg, level="info"):
        try:
            from tower.app import boot_emit as _be
            _be(msg, level)
        except Exception:
            pass

    # Single-instance guard: if OUR OWN body already serves this port, surface
    # it and exit rather than spawning a duplicate (which would otherwise fail
    # to bind and linger as a zombie, or — worse — collapse the whole process).
    if _port_in_use(port) and _is_our_body(port):
        running, mine = _running_versions(port), _own_versions()
        if not _running_is_older(running, mine):
            log.info("An Aedelgard body is already running on port %s — opening it.", port)
            open_ui_window_first(f"http://127.0.0.1:{port}/chat", parallel_browser=False)
            return
        # Never silently surface an OLDER body: that is how a fresh install
        # kept running the old code (2026-10-02).
        log.warning("An OLDER Aedelgard body holds port %s (running %s, this launch %s): "
                    "asking it to quit.", port, running or "unversioned", mine)
        if not _retire_older_body(port):
            msg = ("An older Aedelgard is still running and would not close. "
                   "Quit it from the menu bar / system tray (or end its process), "
                   "then open Aedelgard again.")
            log.error(msg)
            _tell_human(msg)
            return
        log.info("Older body retired; this launch takes port %s.", port)

    log.info("Aedelgard body data dir: %s", data_dir)
    log.info("Opening %s", url)

    # Import the existing harness entry point. main.py runs Tower-only when no
    # DISCORD_BOT_TOKEN is set — exactly the body case.
    res_root = resource_root()
    if str(res_root) not in sys.path:
        sys.path.insert(0, str(res_root))
    # MIND-DIR OVERRIDE: tell create_tower() to load templates from the mind
    # directory (which auto-updates) rather than the frozen bundle's snapshot.
    # This keeps chat.html current across mind-zip releases without an MSIX cut.
    _mind_dir = user_data_dir() / "mind"
    if _mind_dir.is_dir():
        os.environ.setdefault("TOWER_DIR", str(_mind_dir / "tower"))
    import main as harness_main  # noqa: E402  (repo root main.py)

    # Forward boot_done() into the tower after the harness confirms it's ready.
    # Patched into the healthz probe in the presence thread; here we just ensure
    # the symbol resolves after harness_main is imported.

    icon_master = res_root / "packaging" / "common" / "icon_render" / "aedelgard.png"
    tray_icon = res_root / "packaging" / "common" / "icon_render" / "aedelgard_64.png"

    # ── ARCHITECTURE (the fix for the silent exit-after-first-request death) ──
    # The harness runs on the MAIN THREAD. Flask/Werkzeug's dev server installs
    # signal handlers and is only stable when it owns the main thread; running it
    # nested two daemon-threads deep (the old design) let the whole daemon chain
    # collapse the instant the server returned — the process exited with code 0,
    # no traceback, no crash log: exactly the "serves /chat 200 then vanishes"
    # symptom. So: harness -> main thread; PRESENCE (browser/window + tray) ->
    # a background thread that waits for the server, then surfaces the UI.
    harness_main_callable = harness_main.main

    def _stop_everything() -> None:
        # Tray "Quit" — the harness owns the main thread and blocks forever in
        # tower_thread.join(); the only clean way out of a windowed process is a
        # hard exit. The mind is already persisted to disk continuously.
        _kill_window_child()  # v0.6.9: no more zombie windows after Quit
        os._exit(0)

    base_url = f"http://127.0.0.1:{port}"
    chat_url = f"{base_url}/chat"  # v0.25.9: spawn window directly at /chat; JS-nav from /loading does not work in the PyWebView/WebView2 WinForms host

    def _window_thread() -> None:
        """Open the loading window as soon as the Tower responds (~1-2s).
        Runs in a daemon thread so the main thread stays with the harness.
        A headless container opens no window at all (docs/SPEC_tool_hook.md §4.3)."""
        if _headless_requested():
            log.info("Headless mode (AEDELGARD_NO_TRAY / AEDELGARD_HEADLESS) — no window opened.")
            return
        alive = lambda: threading.main_thread().is_alive()
        # First, a short wait: if the Tower is up we open at once. If not, tell
        # the user the start is slow (a first launch can take several minutes)
        # and keep waiting patiently.
        if not _wait_for_server(base_url + "/healthz",
                                timeout=_SLOW_START_NOTICE_S, alive=alive):
            if not alive():
                return
            log.info("Still starting (first launch can take several minutes)…")
            if not _wait_for_server(base_url + "/healthz",
                                    timeout=SERVER_WAIT_S - _SLOW_START_NOTICE_S,
                                    alive=alive):
                log.error("Harness did not start within %ss — see body.log for the cause.",
                          SERVER_WAIT_S)
                try:
                    webbrowser.open(url)
                except Exception:
                    pass
                return
        if logon_mode:
            log.info("Logon auto-start: body present on %s.", url)
            return  # tray thread handles the silent presence
        log.info("Opening Aedelgard chat window.")
        open_ui_window_first(chat_url, parallel_browser=False)

    def _restart_body() -> None:
        """Re-exec the body in place (used by the tray child's Restart/Update)."""
        _relaunch_body("tray child Restart/Update")

    def _tray_cmd_watchdog() -> None:
        """Watch the command file the tray child writes to. The child owns the
        tray; the PARENT owns the body, so body-affecting actions (quit/restart)
        cross this one narrow, atomic boundary. Runs as a daemon thread."""
        cmd = _tray_cmd_path()
        while True:
            time.sleep(1.0)
            try:
                if cmd.exists():
                    action = cmd.read_text(encoding="utf-8").strip()
                    cmd.unlink()
                    if action == "quit":
                        log.info("Tray: quit requested by the tray child.")
                        _stop_everything()
                    elif action == "restart":
                        _restart_body()
            except Exception:
                pass  # never let the watchdog itself die

    def _tray_thread() -> None:
        """Surface the tray, by the correct mechanism per platform.

        WINDOWS: pystray's Win32 backend runs a message loop on ANY live thread,
        so an in-thread tray is fine (and already proven).
        macOS / LINUX: pystray's AppKit/GTK backends require the MAIN THREAD
        (pystray: run() "MUST be called from the main thread"). The body hands
        the main thread to the harness, so we spawn a CHILD process that owns
        its own main thread — the same pattern the native window already uses.
        Without this, the macOS tray never appears and the process can abort
        (2026-09-23 defect).

        AEDELGARD_NO_TRAY=1 forces headless (an escape hatch: a body with no
        tray is still a fully working body)."""
        # Wait until the Tower is up before showing the tray.
        if not _wait_for_server(base_url + "/healthz", timeout=SERVER_WAIT_S,
                                alive=lambda: threading.main_thread().is_alive()):
            return
        if _headless_requested():
            log.info("Headless mode (AEDELGARD_NO_TRAY / AEDELGARD_HEADLESS) — no tray on %s.", url)
            return
        if os.name == "nt":
            if not run_tray(url, tray_icon, _stop_everything):
                log.info("No tray available — body running headless on %s.", url)
            return
        # macOS + Linux: the tray must own a main thread — give it a child.
        try:
            _tray_cmd_path().unlink(missing_ok=True)  # no stale command on boot
        except Exception:
            pass
        threading.Thread(target=_tray_cmd_watchdog, name="tray-cmd",
                         daemon=True).start()
        global _TRAY_CHILD
        _TRAY_CHILD = _spawn_tray_child(url)
        if _TRAY_CHILD is None:
            log.info("No tray child — body running headless on %s.", url)
        else:
            log.info("Tray child owns the menu bar; parent owns the body.")

    threading.Thread(target=_window_thread, name="window", daemon=True).start()
    threading.Thread(target=_tray_thread,  name="tray",   daemon=True).start()

    # Hand the MAIN THREAD to the harness. This blocks (Tower-only mode joins the
    # Tower thread; Discord mode runs the bot) and keeps the process alive for
    # the life of the body. When it returns, the body is genuinely done.
    try:
        harness_main_callable()
    except SystemExit:
        raise
    except Exception:
        # A windowed build has no console; make the cause findable.
        import traceback
        try:
            crash = user_data_dir() / "body-crash.log"
            crash.write_text(traceback.format_exc(), encoding="utf-8")
            log.error("FATAL in harness — traceback written to %s", crash)
        except Exception:
            pass
        raise


if __name__ == "__main__":
    # PyInstaller/Windows discipline (v0.6.7): any bundled library that uses
    # multiprocessing 'spawn' re-executes THIS frozen exe once per worker.
    # Without freeze_support() each worker boots the ENTIRE body — the "three
    # console flashes" seen on every launch — then dies on the
    # windowed app's missing stdin ("lost sys.stdin", which also killed the
    # palace seed at 08:33:16 2026-07-06). MUST run before anything else.
    import multiprocessing
    multiprocessing.freeze_support()
    # A windowed (console-less) exe has sys.stdin=None; multiprocessing's
    # spawn machinery (and assorted libraries) require a real file handle.
    if sys.stdin is None:
        try:
            sys.stdin = open(os.devnull, "r", encoding="utf-8")
        except Exception:
            pass
    try:
        main()
    except Exception:
        # Last-resort: a windowed build has no console, so an uncaught exception
        # would vanish (the 1-2s silent death). Write the traceback where the
        # user — and we — can find it, then surface a hint via the browser.
        import traceback
        try:
            ddir = user_data_dir()
            crash = ddir / "body-crash.log"
            crash.write_text(traceback.format_exc(), encoding="utf-8")
            log.error("FATAL — traceback written to %s", crash)
        except Exception:
            pass
        raise
