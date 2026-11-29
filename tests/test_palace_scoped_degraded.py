"""Scoped recall must remain honest and isolated when Chroma's index diverges."""
import sqlite3
from pathlib import Path

from harness import palace


def _store(path):
    path.mkdir()
    db = sqlite3.connect(path / 'chroma.sqlite3')
    db.executescript('''
      CREATE TABLE collections (id TEXT, name TEXT);
      CREATE TABLE segments (id TEXT, collection TEXT);
      CREATE TABLE embeddings (id INTEGER PRIMARY KEY, segment_id TEXT);
      CREATE TABLE embedding_metadata (id INTEGER, key TEXT, string_value TEXT);
      CREATE VIRTUAL TABLE embedding_fulltext_search USING fts5(string_value, tokenize='trigram');
      INSERT INTO collections VALUES ('c', 'mempalace_drawers');
      INSERT INTO segments VALUES ('s', 'c');
      INSERT INTO embeddings VALUES (1,'s'), (2,'s'), (3,'s');
      INSERT INTO embedding_fulltext_search(rowid,string_value) VALUES (1,'inspector alpha evidence'), (2,'inspector beta evidence'), (3,'inspector retired evidence');
      INSERT INTO embedding_metadata VALUES (1,'corridor','prompt_evidence'), (1,'hall','proof'), (1,'wing','agent'), (1,'lifecycle_status','active'), (2,'corridor','other'), (2,'hall','proof'), (2,'wing','agent'), (3,'corridor','prompt_evidence'), (3,'hall','proof'), (3,'wing','agent'), (3,'lifecycle_status','historical');
    ''')
    db.commit(); db.close()


def test_divergent_scoped_search_uses_filtered_sqlite_without_vector(tmp_path, monkeypatch):
    store = tmp_path / 'palace'; _store(store)
    monkeypatch.setattr(palace, '_palace_path', lambda: str(store))
    monkeypatch.setattr(palace, '_journal_fallback', lambda *a, **kw: '')
    from mempalace.backends import chroma
    monkeypatch.setattr(chroma, 'hnsw_capacity_status', lambda *a, **kw: {'status': 'diverged', 'diverged': True})
    monkeypatch.setattr(chroma, 'ChromaBackend', lambda: (_ for _ in ()).throw(AssertionError('vector accessed')))
    out = palace.search('inspector evidence', corridor='prompt-evidence', hall='proof', wing='agent')
    assert 'inspector alpha evidence' in out
    assert 'inspector beta evidence' not in out
    assert 'inspector retired evidence' not in out
    assert 'lexical' in out.lower() and 'semantic' in out.lower()
    assert 'inspector retired evidence' in palace.search('inspector evidence', corridor='prompt-evidence', include_stale=True)


def test_fallback_does_not_expose_unmatched_terms_or_scope(tmp_path, monkeypatch):
    store = tmp_path / 'palace'; _store(store)
    monkeypatch.setattr(palace, '_palace_path', lambda: str(store))
    monkeypatch.setattr(palace, '_journal_fallback', lambda *a, **kw: '')
    from mempalace.backends import chroma
    monkeypatch.setattr(chroma, 'hnsw_capacity_status', lambda *a, **kw: {'status': 'diverged', 'diverged': True})
    out = palace.search('unfindablephrase', corridor='prompt-evidence')
    assert 'No drawers matched' in out
    assert 'lexical' in out.lower() and 'semantic' in out.lower()
    assert 'inspector alpha evidence' not in out


def test_short_query_does_not_falsely_claim_no_match(tmp_path, monkeypatch):
    store = tmp_path / 'palace'; _store(store)
    db = sqlite3.connect(store / 'chroma.sqlite3')
    db.execute("UPDATE embedding_fulltext_search SET string_value='AI evidence' WHERE rowid=1")
    db.commit(); db.close()
    monkeypatch.setattr(palace, '_palace_path', lambda: str(store))
    monkeypatch.setattr(palace, '_journal_fallback', lambda *a, **kw: '')
    from mempalace.backends import chroma
    monkeypatch.setattr(chroma, 'hnsw_capacity_status', lambda *a, **kw: {'status': 'diverged', 'diverged': True})
    out = palace.search('AI', corridor='prompt-evidence')
    assert 'AI evidence' in out or 'cannot search' in out.lower()
    assert 'No drawers matched' not in out


def test_unknown_health_status_never_uses_vector_search(tmp_path, monkeypatch):
    store = tmp_path / 'palace'; _store(store)
    monkeypatch.setattr(palace, '_palace_path', lambda: str(store))
    from mempalace.backends import chroma
    monkeypatch.setattr(chroma, 'hnsw_capacity_status', lambda *a, **kw: {
        'status': 'unknown', 'diverged': False, 'message': 'palace state unreadable'})
    out = palace.search('inspector evidence', corridor='prompt-evidence')
    assert '[palace error]' in out.lower()
    assert 'health' in out.lower() or 'cannot search' in out.lower()


def test_missing_health_verdict_never_uses_vector_search(tmp_path, monkeypatch):
    store = tmp_path / 'palace'; _store(store)
    monkeypatch.setattr(palace, '_palace_path', lambda: str(store))
    from mempalace.backends import chroma
    monkeypatch.setattr(chroma, 'hnsw_capacity_status', lambda *a, **kw: {})
    out = palace.search('inspector evidence', corridor='prompt-evidence')
    assert '[palace error]' in out.lower()
    assert 'health' in out.lower() or 'cannot search' in out.lower()
