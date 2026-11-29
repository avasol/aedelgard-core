"""SPEC_aedelsten.md — the quiet rename of Palantír to Aedelsten."""
import io, re, tokenize
from pathlib import Path
import pytest

ROOT = Path(__file__).resolve().parents[1]
NAME_RE = re.compile(r"palant[iíı]r", re.I)


def test_resolver_order(monkeypatch):
    from harness import aedelsten
    monkeypatch.delenv("AEDELSTEN_URL", raising=False)
    monkeypatch.delenv("PALANTIR_URL", raising=False)
    assert aedelsten.base_url() == "https://api.aedelgard.com/v1"
    monkeypatch.setenv("PALANTIR_URL", "https://legacy.example/v1/")
    assert aedelsten.base_url() == "https://legacy.example/v1"
    monkeypatch.setenv("AEDELSTEN_URL", "https://new.example/v1")
    assert aedelsten.base_url() == "https://new.example/v1"
    monkeypatch.setenv("AEDELSTEN_URL", "")
    assert aedelsten.base_url() == "https://legacy.example/v1"
    assert aedelsten.NAME == "Aedelsten"


def test_cache_file_migrates(tmp_path):
    from harness import aedelsten
    old = tmp_path / "palantir-catalogue.json"
    old.write_text('{"x": 1}')
    p = aedelsten.catalogue_cache_path(tmp_path)
    assert p == tmp_path / "aedelsten-catalogue.json"
    assert p.read_text() == '{"x": 1}' and not old.exists()
    # second call: nothing to migrate, same path, no error
    assert aedelsten.catalogue_cache_path(tmp_path) == p


def test_cache_file_new_wins(tmp_path):
    from harness import aedelsten
    (tmp_path / "palantir-catalogue.json").write_text("old")
    (tmp_path / "aedelsten-catalogue.json").write_text("new")
    assert aedelsten.catalogue_cache_path(tmp_path).read_text() == "new"


def test_only_resolver_reads_env():
    hits = []
    for f in list((ROOT / "harness").rglob("*.py")) + list((ROOT / "tower").rglob("*.py")):
        if f.name == "aedelsten.py":
            continue
        s = f.read_text(encoding="utf-8")
        if "PALANTIR_URL" in s or "palantir-catalogue.json" in s:
            hits.append(str(f.relative_to(ROOT)))
    assert hits == []


def _client(tmp_path, monkeypatch):
    monkeypatch.setenv("AEDELGARD_DOTENV", str(tmp_path / ".env"))
    monkeypatch.setenv("AEDELSTEN_URL", "http://127.0.0.1:9/v1")  # unreachable: fallback path
    from tower.app import create_tower
    app = create_tower(agent=None, scheduler=None)
    app.config["TESTING"] = True
    return app.test_client()


def test_setup_route_and_alias(tmp_path, monkeypatch):
    c = _client(tmp_path, monkeypatch)
    new = c.get("/api/setup/aedelsten")
    old = c.get("/api/setup/palantir")
    assert new.status_code == 200 and old.status_code == 200
    a, b = new.get_json(), old.get_json()
    assert "aedelsten" in a and "palantir" in a and a["aedelsten"] == a["palantir"]
    assert a.keys() == b.keys()
    assert a["catalogue"]["source"] != "palantir"


def test_setup_page_uses_new_route():
    s = (ROOT / "tower/templates/setup.html").read_text(encoding="utf-8")
    assert "/api/setup/aedelsten" in s and "/api/setup/palantir" not in s


def test_no_old_name_in_pages():
    hits = []
    for d in ("tower/templates", "tower/static", "tower/edge_widget"):
        for f in (ROOT / d).rglob("*"):
            if f.is_file() and f.suffix in (".html", ".js", ".css", ".svg", ".json", ".md"):
                for i, line in enumerate(f.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
                    if NAME_RE.search(line) and "/api/setup/palantir" not in line:
                        hits.append(f"{f.relative_to(ROOT)}:{i}")
    assert hits == []


_TEXT_TOKENS = {tokenize.STRING, tokenize.COMMENT} | {getattr(tokenize, 'FSTRING_MIDDLE', -1)}


def test_no_old_name_in_python_strings_or_comments():
    hits = []
    for f in list((ROOT / "harness").rglob("*.py")) + list((ROOT / "tower").rglob("*.py")):
        if f.name == "aedelsten.py":
            continue
        src = f.read_text(encoding="utf-8")
        for tok in tokenize.generate_tokens(io.StringIO(src).readline):
            if tok.type in _TEXT_TOKENS and NAME_RE.search(tok.string):
                t = tok.string
                # route alias literal is allowed
                if t.strip("\"'") in ("/api/setup/palantir",):
                    continue
                if tok.type == tokenize.STRING and re.fullmatch(r"[\"']palantir[\"']", t):
                    continue  # the legacy JSON key kept by §2
                hits.append(f"{f.relative_to(ROOT)}:{tok.start[0]}")
    assert hits == [], hits[:20]


def test_supreme_help_names_aedelsten():
    s = (ROOT / "harness/commands.py").read_text(encoding="utf-8")
    assert "Aedelsten plans across every held provider" in s


# ── Phase B (§4): identifiers ───────────────────────────────────────────────

# Old function names kept for one release cycle as one-line aliases (§4).
_ALIASES = {
    "harness/agent.py": {"_query_palantir": "_query_aedelsten",
                         "_palantir_provider_scope": "_aedelsten_provider_scope"},
    "harness/council.py": {"_palantir_provider": "_aedelsten_provider"},
}


def test_no_old_name_in_python_identifiers():
    hits = []
    for f in list((ROOT / "harness").rglob("*.py")) + list((ROOT / "tower").rglob("*.py")):
        if f.name == "aedelsten.py":
            continue
        rel = f.relative_to(ROOT).as_posix()
        al = _ALIASES.get(rel, {})
        # one alias per line, or all of a module's aliases on one line
        allowed = {f"{o} = {n}" for o, n in al.items()} | {", ".join(al) + " = " + ", ".join(al.values())}
        lines = f.read_text(encoding="utf-8").splitlines()
        for tok in tokenize.generate_tokens(io.StringIO("\n".join(lines) + "\n").readline):
            if tok.type == tokenize.NAME and NAME_RE.search(tok.string):
                if lines[tok.start[0] - 1].split("#")[0].strip() in allowed:
                    continue
                hits.append(f"{rel}:{tok.start[0]} {tok.string}")
    assert hits == [], hits[:20]


def test_old_function_names_stay_as_aliases():
    from harness import agent, council
    assert agent._query_palantir is agent._query_aedelsten
    assert agent._palantir_provider_scope is agent._aedelsten_provider_scope
    assert council._palantir_provider is council._aedelsten_provider
