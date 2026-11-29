"""ONE KEY, ONE MIND - the small fixes before the op log (2026-10-02).

The field wound: An operator put an existing mind's key into a fresh Mac body. A first
launch had already minted an index, so setup thought the body was a living
mind and skipped the homecoming in silence; the newborn then tried to back
itself up every minute over a vault it did not own.

  (a) a real conflict is never decided silently: setup returns it, the human chooses;
  (b) "empty" means never spoken to (the journal), not "no files under palace/";
  (c) backup goes off until lineage is established (conflict at setup, or refusal);
  (d) VaultOccupied speaks plainly, and Force must name the copy it replaces;
  (e) no whole-vault download to check lineage, and whole-mind seals spaced out.
"""
import io
import json
import sys
import time
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from harness import homecoming as hc  # noqa: E402
from harness import mind_sync as ms  # noqa: E402
import _tower_source

AEDK = "aedk_" + "b" * 32


def _journal(root: Path, *items):
    j = root / "memory" / "journal"
    j.mkdir(parents=True, exist_ok=True)
    (j / "2026-10-02.jsonl").write_text(
        "".join(json.dumps(i) + "\n" for i in items), encoding="utf-8")


# (b) ------------------------------------------------------------------------

def _palace(root: Path, *added_by, diary=False):
    import sqlite3
    (root / "palace").mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(root / "palace" / "chroma.sqlite3")
    con.execute("create table embedding_metadata (id integer, key text, string_value text)")
    for i, a in enumerate(added_by):
        con.execute("insert into embedding_metadata values (?, 'added_by', ?)", (i, a))
    if diary:
        con.execute("insert into embedding_metadata values (99, 'type', 'diary_entry')")
    con.commit()
    con.close()


def test_index_files_alone_do_not_make_a_living_mind(tmp_path):
    _palace(tmp_path, "first-run", "first-run")
    (tmp_path / "memory").mkdir()
    (tmp_path / "memory" / "2026-10-02.md").write_text(
        "- **09:08:** **THE CRIER - updated**\n- **09:10:** [chat:morning] User: [SYSTEM:MORNING]\n",
        encoding="utf-8")
    assert ms.never_spoken_to(tmp_path)


def test_any_one_sign_of_life_counts(tmp_path):
    # R2 (Galadriel): a pre-journal mind has daily logs and a KG, no journal.
    import sqlite3
    a = tmp_path / "a"
    (a / "memory").mkdir(parents=True)
    (a / "memory" / "2026-06-01.md").write_text("- **10:00:** [chat:tower] User: hello\n", encoding="utf-8")
    assert not ms.never_spoken_to(a)
    b = tmp_path / "b"
    b.mkdir()
    con = sqlite3.connect(b / "knowledge_graph.sqlite3")
    con.execute("create table triples (s text, p text, o text)")
    con.execute("insert into triples values ('UserA','is','here')")
    con.commit(); con.close()
    assert not ms.never_spoken_to(b)
    c = tmp_path / "c"
    _palace(c, "first-run", "agent-add")
    assert not ms.never_spoken_to(c)
    d = tmp_path / "d"
    _palace(d, "first-run", diary=True)
    assert not ms.never_spoken_to(d)
    e = tmp_path / "e"
    (e / "palace").mkdir(parents=True)
    (e / "palace" / "chroma.sqlite3").write_bytes(b"not a database")
    assert not ms.never_spoken_to(e), "an unreadable palace is not proof of emptiness"


def test_scheduler_prompts_and_replies_are_not_a_human(tmp_path):
    _journal(tmp_path,
             {"role": "user", "content": "[SYSTEM:MORNING_ROUTINE] Good morning!"},
             {"role": "assistant", "content": "Good morning."})
    assert ms.never_spoken_to(tmp_path)


def test_one_human_line_makes_a_life(tmp_path):
    _journal(tmp_path, {"role": "user", "content": "hello"})
    assert not ms.never_spoken_to(tmp_path)


# (c) lineage ------------------------------------------------------------------

def test_lineage_is_established_by_a_push_not_by_a_refusal(tmp_path):
    rec = tmp_path / "sync_receipts.jsonl"
    rec.write_text(json.dumps({"event": "push_refused"}) + "\n", encoding="utf-8")
    assert not ms.lineage_established(tmp_path)
    with rec.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"event": "push"}) + "\n")
    assert ms.lineage_established(tmp_path)


# (e) no whole-vault GET for the lineage check ---------------------------------

class _Broker(ms.MindSyncClient):
    def __init__(self, meta):
        self.aedk, self._meta, self.calls = AEDK, meta, []

    def meta(self):
        return self._meta

    def _request(self, method, path, **kw):
        self.calls.append((method, path))
        if method == "GET":
            raise AssertionError("the lineage check must not download the vault")

        class R:
            status_code = 200
            text = ""

            @staticmethod
            def json():
                return {"stored": True}
        return R()


def _mind(root: Path) -> Path:
    for a in ("config", "memory", "palace"):
        (root / a).mkdir(parents=True, exist_ok=True)
    (root / "memory" / "2026-10-02.md").write_text("- a day\n", encoding="utf-8")
    return root


def test_foreign_lineage_refused_from_meta_alone(tmp_path):
    root = _mind(tmp_path)
    b = _Broker({"exists": True, "mind_id": "someone-else", "uploaded_at": 1759400000,
                 "size": 758 << 20})
    with pytest.raises(ms.VaultOccupied) as e:
        b.push(root)
    assert b.calls == []
    words = str(e.value)
    assert "Backup paused" in words and "758 MB" in words and "vault_rescue" in words


def test_same_lineage_pushes_without_downloading(tmp_path):
    root = _mind(tmp_path)
    b = _Broker({"exists": True, "mind_id": ms.mind_identity(root)})
    out = b.push(root)
    assert out["stored"] and b.calls == [("POST", "/v1/sync/mind")]


def test_whole_mind_seals_are_spaced(tmp_path):
    now = 10_000.0
    # dirty and settled, but sealed 5 minutes ago: wait
    assert not ms.should_push(now - 200, now - 300, now)
    # dirty and settled, sealed 11 minutes ago: seal
    assert ms.should_push(now - 200, now - 660, now)
    # busy mind (never quiet): capped at 30 minutes, not 5
    assert not ms.should_push(now - 1, now - 900, now)
    assert ms.should_push(now - 1, now - 1801, now)
    # a first ever seal is not held back by the gap
    assert ms.should_push(now - 200, 0.0, now)


# (a)/(b)/(c) decide -------------------------------------------------------------

class _Meta:
    def __init__(self, meta):
        self._m = meta

    def meta(self):
        return self._m


def test_decide_fresh_same_adopt_conflict(tmp_path):
    assert hc.decide(_Meta({"exists": False}), tmp_path)["action"] == "fresh"
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "mind_id").write_text("abc\n", encoding="utf-8")
    assert hc.decide(_Meta({"exists": True, "mind_id": "abc"}), tmp_path)["action"] == "same"
    # foreign vault, nobody has spoken here yet: adopt, even with index files
    _palace(tmp_path, "first-run")
    assert hc.decide(_Meta({"exists": True, "mind_id": "zzz"}), tmp_path)["action"] == "adopt"
    # someone spoke here: the human chooses, and backup goes off
    _journal(tmp_path, {"role": "user", "content": "hello"})
    d = hc.decide(_Meta({"exists": True, "mind_id": "zzz", "size": 5}), tmp_path)
    assert d["action"] == "conflict" and d["vault"]["size"] == 5 and d["local"]["files"] >= 1
    assert ms.load_sync_state(tmp_path)["continuous"] is False


def test_unreachable_vault_never_blocks_setup(tmp_path):
    class Down:
        def meta(self):
            raise RuntimeError("offline")
    assert hc.decide(Down(), tmp_path)["action"] == "none"


# staged adoption: never overwrite open files from a live process ---------------

def _sealed(root_src: Path) -> bytes:
    return ms.seal_mind(AEDK, ms.build_mind_zip(root_src))


class _Adopt:
    def __init__(self, blob):
        self.aedk, self.blob, self.receipts, self.pulled = AEDK, blob, [], None

    def meta(self):
        return {"exists": True}

    def _download_sealed(self, progress=None):
        return self.blob

    def _write_receipt(self, root, event, detail):
        self.receipts.append(event)

    def pull_from_blob(self, root, blob, progress=None):
        self.pulled = blob
        return {"restored_files": 3}


def _wait():
    end = time.time() + 5
    while time.time() < end:
        if hc.status()["phase"] in ("done", "error", "skipped"):
            return hc.status()
        time.sleep(0.02)
    raise AssertionError(hc.status())


def test_body_with_files_gets_a_staged_restore_not_a_live_overwrite(tmp_path, monkeypatch):
    src = _mind(tmp_path / "vault_mind")
    (src / "config" / "SOUL.md").write_text("me\n", encoding="utf-8")
    body = _mind(tmp_path / "body")
    staged = {}
    from harness import pending_restore as pr
    monkeypatch.setattr(hc, "_exact_restore_plain", lambda aedk, blob: b"plain")
    monkeypatch.setattr(pr, "stage", lambda root, key, blob, plain=None: staged.update(root=root, n=len(blob), plain=plain))
    hc.reset()
    c = _Adopt(_sealed(src))
    hc.start(c, body)
    s = _wait()
    assert s["phase"] == "done" and s.get("staged") is True
    assert staged["n"] == len(c.blob) and c.receipts == ["adopt"] and c.pulled is None
    assert staged["plain"] == b"plain", "the precheck's plaintext is reused, not unsealed again"


def test_old_vault_without_manifest_falls_back_to_overlay(tmp_path, monkeypatch):
    body = _mind(tmp_path / "body")
    monkeypatch.setattr(hc, "_exact_restore_plain", lambda aedk, blob: None)
    hc.reset()
    c = _Adopt(b"AEDMIND2-old")
    hc.start(c, body)
    s = _wait()
    assert s["phase"] == "done" and c.pulled == b"AEDMIND2-old"


def test_exact_restore_precheck_is_the_apply_contract(tmp_path):
    src = _mind(tmp_path / "m")
    assert hc._exact_restore_plain(AEDK, _sealed(src)) is not None
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("memory/x.md", "x")
    assert hc._exact_restore_plain(AEDK, ms.seal_mind(AEDK, buf.getvalue())) is None


def _forged_count(files_claimed=5):
    # Galadriel's R1 proof: a complete manifest claiming 5 files, holding 1.
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("memory/only.md", "one")
        z.writestr("MANIFEST.json", json.dumps({
            "contents": list(ms._INCLUDE_AREAS) + list(ms._INCLUDE_ROOT_FILES),
            "files": files_claimed}))
    return ms.seal_mind(AEDK, buf.getvalue())


def test_forged_count_is_refused_by_the_precheck(tmp_path):
    assert hc._exact_restore_plain(AEDK, _forged_count()) is None


def test_forged_count_that_reached_the_queue_never_bricks_boot(tmp_path):
    from harness import pending_restore as pr
    body = _mind(tmp_path / "body")
    (body / "memory" / "mine.md").write_text("mine", encoding="utf-8")
    blob = _forged_count()
    pr.stage(body, AEDK, blob)  # stage alone only checks it opens
    for _ in range(2):  # boot 1 and boot 2: neither raises
        assert pr.apply_before_agent(body, AEDK) is False
    assert (body / "memory" / "mine.md").read_text(encoding="utf-8") == "mine"
    assert not (body / pr.QUEUE).exists()
    failed = pr.status(body)["failed_restores"]
    assert len(failed) == 1 and "count" in failed[0]["reason"]


def test_mid_apply_failure_boots_the_rescue_and_gives_up_after_three(tmp_path, monkeypatch):
    from harness import pending_restore as pr
    src = _mind(tmp_path / "src")
    (src / "memory" / "theirs.md").write_text("theirs", encoding="utf-8")
    body = _mind(tmp_path / "body")
    (body / "memory" / "mine.md").write_text("mine", encoding="utf-8")
    pr.stage(body, AEDK, _sealed(src))
    real = pr._atomic

    def boom(path, data):
        if path.name == "theirs.md":
            raise OSError("disk hiccup")
        real(path, data)
    monkeypatch.setattr(pr, "_atomic", boom)
    for n in (1, 2, 3):
        assert pr.apply_before_agent(body, AEDK) is False
        assert (body / "memory" / "mine.md").read_text(encoding="utf-8") == "mine"
        assert not (body / "memory" / "theirs.md").exists()
    assert not (body / pr.QUEUE).exists(), "set aside after the third failure"
    assert pr.status(body)["failed_restores"]


# (d) the surfaces --------------------------------------------------------------

ROOT = Path(__file__).resolve().parent.parent


def test_setup_page_asks_instead_of_skipping():
    html = (ROOT / "tower" / "templates" / "setup.html").read_text(encoding="utf-8")
    assert "homecoming_conflict" in html and "askHomecoming" in html
    assert "/api/setup/homecoming/adopt" in html
    src = (ROOT / "tower" / "app.py").read_text(encoding="utf-8")
    assert "_local_empty" not in src, "the files-under-palace test must be gone"
    assert src.count("_hc.decide(_msc, _root)") == 2


def test_force_must_name_the_copy_it_replaces():
    src = _tower_source.read()
    assert "needs_replace_confirm" in src and 'data.get("replaces")' in src
    chat = (ROOT / "tower" / "templates" / "chat.html").read_text(encoding="utf-8")
    assert "offerReplace" in chat and "replaces:v.updated_at" in chat


def test_shadow_loop_turns_backup_off_on_refusal():
    src = (ROOT / "harness" / "scheduler.py").read_text(encoding="utf-8")
    i = src.index("except ms.VaultOccupied")
    assert 'state["continuous"] = False' in src[i:i + 900]
