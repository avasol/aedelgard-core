"""Acceptance tests (planner-written, protected): the founder's heading profiles
are scrubbed from the palaces of bodies that were seeded with them.

Earlier Minds shipped three heading profiles in config/visions/. On first run,
seed_palace mined config/ into the palace (agent "first-run"), so each profile
became one drawer plus one closet, and chroma's write-ahead queue
(embeddings_queue) kept a copy of the drawer text. Prompt-trace system blobs and
the wake-up cache may quote them too. scrub_withdrawn_traces removes all of it
once, outright (no superseded/historical record), and identifies everything by
hash: no heading name appears in the launcher.

The palace here is built with chromadb directly and explicit embeddings (the
drone sandbox has no network, so no ONNX model). Historic file contents come
from git history, so this test file names nothing either.
"""
import hashlib
import json
import os
import random
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "packaging" / "common"))
import body_launch as bl  # noqa: E402

# (commit-ish, path) of each withdrawn heading profile's last shipped version.
_HISTORIC = [
    ("ba91eba^", "config/visions/{}.json"),
    ("903b7e0^", "config/visions/{}.json"),
    ("903b7e0^", "config/visions/{}.json"),
]


def _git(*args) -> str:
    return subprocess.run(["git", *args], cwd=REPO, capture_output=True, text=True,
                          check=True).stdout


def _historic_files() -> list[tuple[str, str]]:
    """[(basename, content)] for the three withdrawn profiles, from git."""
    out = []
    for rev in ("ba91eba^", "903b7e0^"):
        names = _git("ls-tree", "--name-only", f"{rev}:config/visions").split()
        for n in names:
            if not n.endswith(".json"):
                continue
            body = _git("show", f"{rev}:config/visions/{n}")
            if hashlib.sha256(body.strip().encode()).hexdigest() in bl._WITHDRAWN_DRAWER_SHA256:
                out.append((n, body))
    uniq = {n: b for n, b in out}
    return sorted(uniq.items())


def _client_token() -> str:
    # The confidential profile is the one only ba91eba removed.
    body = _git("show", "ba91eba^:config/visions/" +
                [n for n in _git("show", "--name-only", "--format=", "ba91eba").split()
                 if n.startswith("config/visions/")][0].split("/")[-1])
    return json.loads(body)["scope"]


def _emb(text: str) -> list[float]:
    rnd = random.Random(hashlib.sha256(text.encode()).digest())
    return [rnd.uniform(-1, 1) for _ in range(16)]


def _build_palace(data_dir: Path, edited: dict | None = None) -> dict:
    """A mempalace-shaped palace: 3 seeded heading drawers + closets, plus
    ordinary drawers. Returns {'heading_ids', 'other_ids', 'texts'}."""
    import chromadb
    edited = edited or {}
    palace = data_dir / "palace"
    palace.mkdir(parents=True, exist_ok=True)
    cfg = data_dir / "config"
    client = chromadb.PersistentClient(path=str(palace))
    drawers = client.get_or_create_collection("mempalace_drawers", embedding_function=None)
    closets = client.get_or_create_collection("mempalace_closets", embedding_function=None)
    heading_ids, other_ids, texts = [], [], []
    files = _historic_files()
    assert len(files) == 3, files
    for i, (name, body) in enumerate(files):
        body = edited.get(name, body)
        doc = body.strip()
        sf = str(cfg / "visions" / name)
        did = f"drawer_agent_general_{i:024d}"
        drawers.add(ids=[did], documents=[doc], embeddings=[_emb(doc)], metadatas=[{
            "wing": "agent", "room": "general", "source_file": sf, "chunk_index": 0,
            "added_by": "first-run", "chunk_total": 1}])
        cid = f"closet_agent_general_{i:024d}_01"
        cdoc = f"general|{i}|→{did}"
        closets.add(ids=[cid], documents=[cdoc], embeddings=[_emb(cdoc)], metadatas=[{
            "wing": "agent", "room": "general", "source_file": sf, "drawer_count": 1}])
        heading_ids += [did, cid]
        texts.append(doc)
    for j, name in enumerate(["SOUL.md", "MEMORY.md", "TOOLS.md", "notes/2026-08-01.md"]):
        doc = f"# {name}\nOrdinary seeded memory number {j}, kept by the scrub."
        did = f"drawer_agent_general_ord{j:021d}"
        drawers.add(ids=[did], documents=[doc], embeddings=[_emb(doc)], metadatas=[{
            "wing": "agent", "room": "general", "source_file": str(cfg / name),
            "chunk_index": 0, "added_by": "first-run", "chunk_total": 1}])
        other_ids.append(did)
    del drawers, closets
    client.clear_system_cache()
    return {"heading_ids": heading_ids, "other_ids": other_ids, "texts": texts}


_SCAN = r"""
import sqlite3, sys, json
c = sqlite3.connect(sys.argv[1])
needles = [n.lower().encode() for n in json.loads(sys.argv[2])]
hits = []
for (t,) in c.execute("select name from sqlite_master where type='table'"):
    try:
        for row in c.execute(f"select * from '{t}'"):
            for x in row:
                b = x if isinstance(x, bytes) else str(x).encode()
                if any(n in b.lower() for n in needles):
                    hits.append(t); break
    except Exception:
        pass
print(json.dumps(hits))
"""


def _live_hits(palace: Path, needles: list[str]) -> list[str]:
    """Tables whose LIVE rows contain any needle (separate process: never open
    sqlite3 on a chroma db inside a process that will use chroma again)."""
    out = subprocess.run([sys.executable, "-c", _SCAN, str(palace / "chroma.sqlite3"),
                          json.dumps(needles)], capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


_QUERY = r"""
import sys, json, chromadb, hashlib, random
def emb(t):
    r = random.Random(hashlib.sha256(t.encode()).digest()); return [r.uniform(-1,1) for _ in range(16)]
c = chromadb.PersistentClient(path=sys.argv[1])
d = c.get_collection("mempalace_drawers")
q = d.query(query_embeddings=[emb(sys.argv[2])], n_results=3)
print(json.dumps({"count": d.count(), "closets": c.get_collection("mempalace_closets").count(),
                  "top": q["ids"][0]}))
"""


def _fresh_query(palace: Path, text: str) -> dict:
    out = subprocess.run([sys.executable, "-c", _QUERY, str(palace), text],
                         capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


@pytest.fixture
def body(tmp_path, monkeypatch):
    data = tmp_path / "data"
    (data / "memory").mkdir(parents=True)
    monkeypatch.setenv("PALACE_WAKE_UP_FILE", str(tmp_path / "wake_up.md"))
    return data


def _distinct_needles(texts):
    # The 'bearing' line of each profile is unique to it.
    return [json.loads(t)["bearing"] for t in texts]


def test_constants_are_hashes_only():
    assert len(bl._WITHDRAWN_DRAWER_SHA256) == 3
    assert all(len(h) == 64 and int(h, 16) >= 0 for h in bl._WITHDRAWN_DRAWER_SHA256)
    assert len(bl._WITHDRAWN_TOKEN_SHA256) >= 1
    assert hashlib.sha256(_client_token().lower().encode()).hexdigest() in bl._WITHDRAWN_TOKEN_SHA256


def test_launcher_names_no_client():
    src = (REPO / "packaging" / "common" / "body_launch.py").read_text(encoding="utf-8").lower()
    assert _client_token().lower() not in src


def test_scrub_removes_drawers_closets_and_queue_copies(body):
    built = _build_palace(body)
    needles = _distinct_needles(built["texts"]) + [_client_token()]
    assert _live_hits(body / "palace", needles), "fixture should contain the traces"
    removed = bl.scrub_withdrawn_traces(body)
    assert removed == 6  # 3 drawers + 3 closets
    assert _live_hits(body / "palace", needles) == []


def test_ordinary_memories_survive_and_vector_search_still_works(body):
    built = _build_palace(body)
    bl.scrub_withdrawn_traces(body)
    res = _fresh_query(body / "palace", "# SOUL.md\nOrdinary seeded memory number 0, kept by the scrub.")
    assert res["count"] == len(built["other_ids"])
    assert res["closets"] == 0
    assert res["top"][0] == built["other_ids"][0]


def test_user_edited_profile_is_kept(body):
    name = _historic_files()[0][0]
    original = dict(_historic_files())[name]
    edited = original.replace('"model": null', '"model": "mine"')
    assert edited != original
    built = _build_palace(body, edited={name: edited})
    assert bl.scrub_withdrawn_traces(body) == 4  # the two untouched profiles only
    res = _fresh_query(body / "palace", edited.strip())
    assert res["count"] == len(built["other_ids"]) + 1
    assert res["closets"] == 1


def test_runs_once_marker_names_nothing(body):
    _build_palace(body)
    assert bl.scrub_withdrawn_traces(body) == 6
    assert bl.scrub_withdrawn_traces(body) == 0
    markers = [p for p in (body / "palace").iterdir() if p.name.startswith(".scrub")]
    assert len(markers) == 1
    blob = (markers[0].name + markers[0].read_text(encoding="utf-8")).lower()
    for n, _ in _historic_files():
        assert n.split(".")[0] not in blob


def test_no_palace_is_harmless(body):
    assert bl.scrub_withdrawn_traces(body) == 0  # no chroma.sqlite3: nothing to do, no raise


def test_never_raises_on_a_broken_palace(body):
    p = body / "palace"
    p.mkdir(parents=True)
    (p / "chroma.sqlite3").write_bytes(b"not a database" * 100)
    assert bl.scrub_withdrawn_traces(body) == 0
    assert not [x for x in p.iterdir() if x.name.startswith(".scrub")], \
        "a failed scrub must retry next launch (no marker)"


def test_wake_up_cache_and_prompt_trace_blobs(body, tmp_path):
    _build_palace(body)
    token = _client_token()
    wake = tmp_path / "wake_up.md"
    wake.write_text(f'## L1\n  - {{ "skills": ["@{token}", "@all"] }}  (x.json)\n', encoding="utf-8")
    blobs = body / "memory" / "prompt_trace" / "blobs"
    blobs.mkdir(parents=True)
    bad = blobs / "system_aaaaaaaaaaaa.txt"
    bad.write_text(f"soul...\nscope: {token.upper()}\n", encoding="utf-8")
    good = blobs / "system_bbbbbbbbbbbb.txt"
    good.write_text("soul... nothing withdrawn here, vingt-et-un.\n", encoding="utf-8")
    bl.scrub_withdrawn_traces(body)
    assert not wake.exists()
    assert not bad.exists()
    assert good.exists()


def test_wal_rule():
    f = bl._wal_seq_ids_to_drop
    # never persisted to the vector segment: drop ADD and DELETE (net no-op on replay)
    assert sorted(f([(5, "a"), (9, "a")], vec_max=-1, meta_max=9)) == [5, 9]
    # ADD persisted, DELETE not yet: drop only the persisted ADD
    assert f([(5, "a"), (9, "a")], vec_max=7, meta_max=9) == [5]
    # both persisted
    assert sorted(f([(5, "a"), (9, "a")], vec_max=9, meta_max=9)) == [5, 9]
    # rows the metadata segment has not applied are never dropped
    assert f([(5, "a"), (12, "a")], vec_max=-1, meta_max=9) == [5]
    # ids are judged independently
    assert sorted(f([(1, "a"), (2, "b"), (8, "b")], vec_max=3, meta_max=9)) == [1, 2]


def test_called_after_seed_palace_in_prepare_environment():
    import inspect
    src = inspect.getsource(bl.prepare_environment)
    assert "scrub_withdrawn_traces(data_dir)" in src
    assert src.index("seed_palace(data_dir)") < src.index("scrub_withdrawn_traces(data_dir)")
